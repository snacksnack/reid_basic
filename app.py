import hashlib
import hmac
import html
import json
import logging
import mimetypes
import os
import re
import threading
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import anthropic
import cohere
from dotenv import load_dotenv
from flask import Flask, Response, request, jsonify, send_file, send_from_directory
from flask_cors import CORS
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
# ORDER IS LOAD-BEARING: feature_flags self-initializes its provider at
# import, and that must happen BEFORE observability's import pulls in
# ddtrace.llmobs — with llmobs imported first, agentless flag delivery
# silently never starts and every flag serves its default forever
# (RC1-476). tests/test_feature_flags.py guards this order.
from feature_flags import flag_enabled
from observability import (
    annotate_llm_io,
    cohere_llm_span,
    enable_llm_obs,
    rag_prompt,
    retrieval_span,
)
from openai import OpenAI
from scripts.emailer import send_notification_email
from skill_evidence import skill_evidence, skill_evidence_for
from werkzeug.middleware.proxy_fix import ProxyFix

import visitor_intel

IS_PRODUCTION = os.environ.get("FLASK_ENV") == "production"
BASE_DIR = Path(__file__).resolve().parent

if not IS_PRODUCTION:
    load_dotenv(BASE_DIR / ".env")

app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)

if not IS_PRODUCTION:
    CORS(app)

limiter = Limiter(get_remote_address, app=app, storage_uri="memory://", default_limits=[])

# RC1-361: before the Anthropic client exists, so every gunicorn worker traces
# from its first request. No-op without DD_API_KEY.
# RC1-447: the service is the Software Catalog entity's name, which is also
# what the Heroku Release workflow reports to DORA. It used to be "web" — the
# Procfile dyno type — so the catalog entry had no telemetry to join, and the
# site dashboard's one `service:hihelloreid` filter matched nothing.
enable_llm_obs("hihelloreid-chat", service="hihelloreid")

anthropic_client = anthropic.Anthropic() if os.environ.get("ANTHROPIC_API_KEY") else None
openai_client = OpenAI() if os.environ.get("OPENAI_API_KEY") else None
# RC1-473: the Cohere SDK reads CO_API_KEY by default; the estate convention
# is <VENDOR>_API_KEY, so the key is passed explicitly.
cohere_client = (
    cohere.ClientV2(api_key=os.environ["COHERE_API_KEY"])
    if os.environ.get("COHERE_API_KEY")
    else None
)

# ---------------------------------------------------------------------------
# /ui-testbed basic auth — gates the in-progress redesign preview.
# Set TESTBED_USER and TESTBED_PASS in the environment to enable access.
# If either is unset the route stays locked (401) so it can never be
# accidentally exposed on the public domain.
# ---------------------------------------------------------------------------
TESTBED_USER = os.environ.get("TESTBED_USER")
TESTBED_PASS = os.environ.get("TESTBED_PASS")


def _testbed_auth_ok(auth) -> bool:
    if not TESTBED_USER or not TESTBED_PASS or auth is None:
        return False
    user_ok = hmac.compare_digest(auth.username or "", TESTBED_USER)
    pass_ok = hmac.compare_digest(auth.password or "", TESTBED_PASS)
    return user_ok and pass_ok


def requires_testbed_auth(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        if not _testbed_auth_ok(request.authorization):
            return Response(
                "Authentication required.",
                401,
                {"WWW-Authenticate": 'Basic realm="ui-testbed"'},
            )
        return view(*args, **kwargs)

    return wrapper

# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

_pool = None


def _get_pool():
    global _pool
    if _pool is None and os.environ.get("DATABASE_URL"):
        import psycopg2.pool

        _pool = psycopg2.pool.SimpleConnectionPool(
            1, 5, dsn=os.environ["DATABASE_URL"], sslmode="require"
        )
    return _pool


def _db_execute(query, params=None):
    """Best-effort INSERT — failures are logged, never raised."""
    pool = _get_pool()
    if not pool:
        return
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(query, params)
        conn.commit()
    except Exception as e:
        conn.rollback()
        logging.error("DB error: %s", e)
    finally:
        pool.putconn(conn)


def _recent_contact_submissions_count(ip: str) -> int:
    """Count contact rows for this IP in the rolling last hour (for rate limiting)."""
    pool = _get_pool()
    if not pool:
        return 0
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM contact_submissions "
                "WHERE ip_address = %s AND created_at > NOW() - INTERVAL '1 hour'",
                [ip],
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception as e:
        logging.error("contact rate count error: %s", e)
        return 0
    finally:
        pool.putconn(conn)


MAX_CONTACT_SUBMISSIONS_PER_HOUR = 5


def _send_contact_notification_email(
    name: str, visitor_email: str, message: str, ip: str
) -> None:
    body = (
        f"New contact form submission\n\n"
        f"Name: {name}\nEmail: {visitor_email}\nIP: {ip}\n\n{message}"
    )
    try:
        send_notification_email(
            subject=f"Contact form: {name}",
            body=body,
            from_name="Resume Site",
            reply_to=visitor_email,
        )
    except Exception as e:
        logging.error("Failed to send contact email: %s", e)


def _recent_downloads_count(ip: str) -> int:
    """Count download rows for this IP in the rolling last hour (alert dedupe)."""
    pool = _get_pool()
    if not pool:
        return 0
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM download_logs "
                "WHERE ip_address = %s AND created_at > NOW() - INTERVAL '1 hour' "
                # RC1-823: only rows that could have alerted count; a 304 or
                # HEAD check must not swallow a later full download's alert.
                "AND (method IS NULL OR method = 'GET') "
                "AND (status IS NULL OR status NOT IN (304, 404))",
                [ip],
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception as e:
        logging.error("download alert dedupe count error: %s", e)
        return 0
    finally:
        pool.putconn(conn)


def _cached_ip_location(ip: str) -> str:
    """Org/geo from the ip_enrichment cache only; '' when absent. External
    lookups belong to the digest (RC1-684); the request path never fetches."""
    pool = _get_pool()
    if not pool:
        return ""
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT org, city, region, country FROM ip_enrichment WHERE ip = %s",
                [ip],
            )
            row = cur.fetchone()
            if not row:
                return ""
            return visitor_intel.location_line(
                {"org": row[0], "city": row[1], "region": row[2], "country": row[3]}
            )
    except Exception as e:
        logging.error("ip_enrichment cache read error: %s", e)
        return ""
    finally:
        pool.putconn(conn)


def _referrer_src_tag(referrer: str) -> str:
    try:
        return parse_qs(urlparse(referrer or "").query).get("src", [""])[0]
    except Exception:
        return ""


def _send_download_alert(
    fmt: str, ip: str, user_agent: str, referrer: str, src: str = ""
) -> None:
    """RC1-685: immediate email for human resume downloads. Best-effort:
    bots and the owner's own IPs never alert, repeat downloads from one IP
    within an hour collapse into the first alert, and failures only log."""
    if visitor_intel.is_bot(user_agent) or ip in visitor_intel.self_ips():
        return
    if _recent_downloads_count(ip) > 1:  # the count includes this download's row
        return
    where = _cached_ip_location(ip)
    src = src or _referrer_src_tag(referrer)
    # RC1-826: agents (AI fetchers, sourcing monitors) alert, labeled.
    # RC1-832: label by kind: sourcing monitor, AI assistant, or agent.
    label = visitor_intel.agent_label(user_agent)
    tag = f" ({label})" if label else ""
    lines = [
        f"{fmt.upper()} resume download{tag}",
        "",
        f"IP: {ip}" + (f" - {where}" if where else ""),
    ]
    if src:
        lines.append(f"src tag: {src}")
    lines.append(f"Referrer: {referrer or 'none'}")
    lines.append(f"User agent: {user_agent or 'none'}")
    try:
        send_notification_email(
            subject=f"Resume download: {fmt.upper()}{tag}"
            + (f" - {where}" if where else ""),
            body="\n".join(lines),
            from_name="Resume Site",
        )
    except Exception as e:
        logging.error("Failed to send download alert: %s", e)


def submit_contact(name, email, message, ip: str) -> dict:
    """
    Shared path for contact form POST and the send_contact chat tool.

    Returns a dict: {"ok": True} or {"ok": False, "error": str, "message": str}.
    error is one of: validation, rate_limited.
    """
    name = (name or "").strip()
    email = (email or "").strip()
    message = (message or "").strip()

    if not name or not email or not message:
        return {
            "ok": False,
            "error": "validation",
            "message": "Name, email, and message are required.",
        }

    local = email.split("@")[-1] if "@" in email else ""
    if "@" not in email or "." not in local:
        return {
            "ok": False,
            "error": "validation",
            "message": "A valid email address is required.",
        }

    if _recent_contact_submissions_count(ip) >= MAX_CONTACT_SUBMISSIONS_PER_HOUR:
        return {
            "ok": False,
            "error": "rate_limited",
            "message": "Too many submissions — please try again later.",
        }

    _db_execute(
        "INSERT INTO contact_submissions (name, email, message, ip_address) "
        "VALUES (%s, %s, %s, %s)",
        [name, email, message, ip],
    )
    _send_contact_notification_email(name, email, message, ip)
    return {"ok": True}


def _init_db():
    pool = _get_pool()
    if not pool:
        return
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            for ddl in [
                """CREATE TABLE IF NOT EXISTS chat_logs (
                    id SERIAL PRIMARY KEY, session_id TEXT NOT NULL,
                    ip_address TEXT, role TEXT NOT NULL, content TEXT NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                """CREATE TABLE IF NOT EXISTS download_logs (
                    id SERIAL PRIMARY KEY, format TEXT NOT NULL,
                    ip_address TEXT, user_agent TEXT, referrer TEXT,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                """CREATE TABLE IF NOT EXISTS page_views (
                    id SERIAL PRIMARY KEY, path TEXT NOT NULL,
                    ip_address TEXT, user_agent TEXT, referrer TEXT,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                """CREATE TABLE IF NOT EXISTS contact_submissions (
                    id SERIAL PRIMARY KEY, name TEXT NOT NULL,
                    email TEXT NOT NULL, message TEXT NOT NULL, ip_address TEXT,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                """CREATE TABLE IF NOT EXISTS tool_usage (
                    id SERIAL PRIMARY KEY, session_id TEXT NOT NULL,
                    ip_address TEXT, tool_name TEXT NOT NULL,
                    tool_args JSONB, tool_result TEXT,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                # Migration: add raw_message column if it doesn't exist yet
                "ALTER TABLE chat_logs ADD COLUMN IF NOT EXISTS raw_message JSONB",
                # RC1-684: ?src= tag on tracked links (hihelloreid.com/?src=<company>)
                "ALTER TABLE page_views ADD COLUMN IF NOT EXISTS src TEXT",
                # RC1-827: server-side rows for clients the JS beacon never sees.
                # source: 'beacon' (frontend /api/pageview) or 'server' (logged
                # while serving); NULL = beacon rows from before this column.
                "ALTER TABLE page_views ADD COLUMN IF NOT EXISTS source TEXT, "
                "ADD COLUMN IF NOT EXISTS visitor_class TEXT",
                # RC1-832: agent kind (sourcing / assistant / other) and the
                # self-reported product token, on both event tables.
                "ALTER TABLE download_logs ADD COLUMN IF NOT EXISTS agent_kind TEXT, "
                "ADD COLUMN IF NOT EXISTS agent_name TEXT",
                "ALTER TABLE page_views ADD COLUMN IF NOT EXISTS agent_kind TEXT, "
                "ADD COLUMN IF NOT EXISTS agent_name TEXT",
                # RC1-831: how a server-logged page was fetched, so change
                # monitors polling pages are visible like download checks.
                "ALTER TABLE page_views ADD COLUMN IF NOT EXISTS method TEXT, "
                "ADD COLUMN IF NOT EXISTS status INT, "
                "ADD COLUMN IF NOT EXISTS if_none_match TEXT, "
                "ADD COLUMN IF NOT EXISTS if_modified_since TEXT",
                # RC1-688: downloads carry the visit's tag first-class
                "ALTER TABLE download_logs ADD COLUMN IF NOT EXISTS src TEXT",
                # RC1-823: how a client fetched the file. Conditional headers and
                # the response status tell a change-monitor poll (304) from a
                # full download (200); HEAD checks are logged, never alerted.
                "ALTER TABLE download_logs ADD COLUMN IF NOT EXISTS method TEXT, "
                "ADD COLUMN IF NOT EXISTS if_none_match TEXT, "
                "ADD COLUMN IF NOT EXISTS if_modified_since TEXT, "
                "ADD COLUMN IF NOT EXISTS status INT",
                # RC1-684: IP -> org/geo cache, written only by scripts/chat_digest.py
                """CREATE TABLE IF NOT EXISTS ip_enrichment (
                    ip TEXT PRIMARY KEY, org TEXT, city TEXT, region TEXT,
                    country TEXT, looked_up_at TIMESTAMPTZ DEFAULT NOW())""",
                # RC1-846: reverse DNS name; '' = has none, NULL = not looked up yet
                "ALTER TABLE ip_enrichment ADD COLUMN IF NOT EXISTS hostname TEXT",
                # RC1-687: application list for digest correlation. Data lives
                # only in this private DB (synced by scripts/sync_applications.py
                # from the Job Scout workspace), never in the repo.
                """CREATE TABLE IF NOT EXISTS applications (
                    role_id TEXT PRIMARY KEY, company TEXT NOT NULL,
                    role_title TEXT, metros TEXT, src_tag TEXT,
                    applied_on DATE, synced_at TIMESTAMPTZ DEFAULT NOW())""",
                # RC1-825: GET /api/ask agent endpoint. Every request is logged;
                # rows with a model call (200, 502) count toward the daily cap.
                """CREATE TABLE IF NOT EXISTS ask_logs (
                    id SERIAL PRIMARY KEY, ip_address TEXT, user_agent TEXT,
                    question TEXT, role_text TEXT, status INT NOT NULL,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
                # RC1-830: request method (HEAD rows never count toward the cap).
                "ALTER TABLE ask_logs ADD COLUMN IF NOT EXISTS method TEXT",
                # RC1-845: true when a saved answer was served (no model call,
                # so the row never counts toward the cap).
                "ALTER TABLE ask_logs ADD COLUMN IF NOT EXISTS saved BOOLEAN",
                # RC1-852: the answer text, shown in the nightly digest.
                "ALTER TABLE ask_logs ADD COLUMN IF NOT EXISTS answer TEXT",
                # Session summaries — written by scripts/summarize_sessions.py
                """CREATE TABLE IF NOT EXISTS chat_summaries (
                    id SERIAL PRIMARY KEY,
                    session_id TEXT NOT NULL UNIQUE,
                    ip_address TEXT,
                    summary TEXT NOT NULL,
                    user_message_count INT,
                    created_at TIMESTAMPTZ DEFAULT NOW())""",
            ]:
                cur.execute(ddl)
        conn.commit()
        print("database tables ready")
    except Exception as e:
        conn.rollback()
        logging.error("DB init error: %s", e)
    finally:
        pool.putconn(conn)


_init_db()


def _load_session_history(session_id: str) -> list:
    """Return all chat messages for a session, ordered oldest-first.

    Each row's raw_message column stores the complete Anthropic message dict
    (user/assistant with content blocks), so the full sequence can be replayed
    faithfully without relying on the client.
    """
    pool = _get_pool()
    if not pool:
        return []
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT raw_message FROM chat_logs "
                "WHERE session_id = %s AND raw_message IS NOT NULL "
                "ORDER BY created_at ASC",
                [session_id],
            )
            return [row[0] for row in cur.fetchall()]
    except Exception as e:
        logging.error("load session history error: %s", e)
        return []
    finally:
        pool.putconn(conn)


def _save_message(session_id: str, ip: str, message: dict) -> None:
    """Persist a single Anthropic message dict to chat_logs.

    Stores the raw dict in raw_message (used for history reconstruction) and
    also extracts role/content for human-readable querying.  content is stored
    as an empty string when it is a list of content blocks (tool use rounds).
    """
    role = message.get("role", "")
    content = message.get("content") or ""
    if not isinstance(content, str):
        content = ""
    _db_execute(
        "INSERT INTO chat_logs (session_id, ip_address, role, content, raw_message) "
        "VALUES (%s, %s, %s, %s, %s)",
        [session_id, ip, role, content, json.dumps(message)],
    )


# ---------------------------------------------------------------------------
# System prompt (static instructions only — resume content retrieved via RAG)
# ---------------------------------------------------------------------------

_instructions_path = BASE_DIR / "src" / "data" / "chatbot-instructions.txt"
_match_instructions_path = BASE_DIR / "src" / "data" / "match-instructions.txt"
_resume_path = BASE_DIR / "src" / "data" / "resume-prompt.txt"
# RC1-478: rendered from the project TS data files by `npm run extract:projects`;
# tests/projectsPrompt.test.ts keeps it current with the /work page sources.
_projects_path = BASE_DIR / "src" / "data" / "projects-prompt.txt"
_instructions_text = _instructions_path.read_text()
# RC1-363: the fit-card rules ride only on /match requests. Sending them on
# every conversational turn cost ~940 input tokens a turn for rules the model
# could not act on.
_match_instructions_text = _match_instructions_path.read_text()

# ---------------------------------------------------------------------------
# RAG: resume chunking, embedding, and retrieval
# ---------------------------------------------------------------------------

# text-embedding-3-small produces 1536-dim vectors; the Pinecone index is
# created with the same dimension and must match, or upserts are rejected.
EMBEDDING_MODEL = "text-embedding-3-small"
EMBEDDING_DIMENSIONS = 1536
PINECONE_INDEX_NAME = os.environ.get("PINECONE_INDEX", "reid-basic-resume")

# RC1-473: optional Cohere rerank between the Pinecone cosine query and the
# model call. Off by default and off in production; when the env flag is on,
# the first stage widens to RERANK_FIRST_STAGE_K candidates and rerank keeps
# the requested n. The env var is the sole switch until RC1-476 decides on
# Datadog Feature Flags; it stays as the kill-switch fallback either way —
# the Cohere path must never be reachable only through a healthy flag service.
COHERE_RERANK_MODEL = "rerank-v4.0-pro"
RERANK_FIRST_STAGE_K = 10
# Project questions often need an overview chunk plus a facet (RC1-479).
PROJECT_CHUNKS_PER_QUESTION = 6


def _rerank_enabled() -> bool:
    return os.environ.get("COHERE_RERANK_ENABLED", "").lower() in {"1", "true", "yes"}

_resume_index = None
_resume_namespace: str = ""
# Resume-only chunk texts: /match retrieves exactly this many chunks with a
# source=resume filter, so its full-coverage semantics are unchanged by the
# project corpus (RC1-478).
_resume_chunks_list: list[str] = []
_corpus_chunk_count: int = 0
# Hash of resume-prompt.txt + projects-prompt.txt together — a change to
# either file rebuilds the index (RC1-478 widened this from resume-only).
_resume_hash: str = ""
# The portfolio-catalog paragraph (all nine projects, one line each) rides in
# the chat system prompt every turn: enumeration questions like "what other
# projects does he have?" cannot be answered from top-k chunk retrieval, so
# the roster is always in context and RAG supplies the depth (RC1-479).
_project_catalog_text: str = ""
_CATALOG_SLUG = "portfolio"


def _embed(texts: list[str]) -> list[list[float]]:
    """Embed texts with OpenAI directly (RC1-440 dropped the wrapper that used
    to hide this call inside the vector-DB client)."""
    response = openai_client.embeddings.create(model=EMBEDDING_MODEL, input=texts)
    return [item.embedding for item in response.data]


def _chunk_resume(text: str) -> list[dict]:
    """
    Split the resume into self-contained semantic chunks for vector indexing.

    Strategy: paragraph-based splitting on double newlines, with special
    handling for employer sub-sections.  Each sub-section chunk is prefixed
    with the parent employer line so it reads correctly in isolation — a
    property called "self-containedness" that matters for retrieval quality:
    a chunk like "Program Leadership & Delivery: ..." is ambiguous without
    knowing it belongs to Marigold 2021–2026.

    Returns a list of dicts with "text" and "metadata" keys.  The metadata
    is stored in Pinecone alongside the vector and can be used for filtered
    retrieval or debugging (e.g., "show only experience chunks").
    """
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
    chunks: list[dict] = []
    current_employer: str | None = None

    # Bare section headers carry no retrievable facts on their own.
    BARE_MARKERS = {"PROFESSIONAL EXPERIENCE"}

    for para in paragraphs:
        lines = para.split("\n")
        first_line = lines[0]

        # Skip bare structural markers.
        if para in BARE_MARKERS:
            continue

        # Standalone employer header: a single line containing " — " and year
        # digits (e.g. "Marigold — Senior TPM — 2021–2026").  We track it as
        # context for the sub-sections that follow but do not index it alone
        # because it contains no searchable facts by itself.
        if (
            len(lines) == 1
            and " — " in first_line
            and any(c.isdigit() for c in first_line)
        ):
            current_employer = first_line
            continue

        # Sub-section under an employer (e.g. "Program Leadership & Delivery:").
        # Prefix with the employer line so the chunk is fully self-contained.
        if first_line.endswith(":") and current_employer:
            employer_name = current_employer.split(" — ")[0].strip()
            chunks.append(
                {
                    "text": f"{current_employer}\n\n{para}",
                    "metadata": {
                        "section": "experience",
                        "employer": employer_name,
                        "subsection": first_line.rstrip(":"),
                    },
                }
            )
            continue

        # Employer block with inline content (employer line + bullets, no
        # sub-section headers).  Example: "Cheetah Digital — TPM — 2015–2021
        # \n• Led Agile delivery..."
        if " — " in first_line and any(c.isdigit() for c in first_line) and len(lines) > 1:
            current_employer = first_line
            employer_name = first_line.split(" — ")[0].strip()
            chunks.append(
                {
                    "text": para,
                    "metadata": {"section": "experience", "employer": employer_name},
                }
            )
            continue

        # Named sections (SUMMARY, TECHNICAL SKILLS, etc.) and the contact
        # header block fall through to here.
        SECTION_LABELS = {
            "SUMMARY": "summary",
            "TECHNICAL SKILLS": "skills",
            "EDUCATION": "education",
            "CERTIFICATIONS": "certifications",
        }
        section = SECTION_LABELS.get(first_line, "contact" if not chunks else "other")

        # Merge CERTIFICATIONS into the preceding EDUCATION chunk rather than
        # indexing it alone.  Both sections are very short (1–2 lines each),
        # which gives the embedder little to work with.  A combined chunk has
        # richer signal and ensures questions about either topic retrieve it.
        if section == "certifications" and chunks and chunks[-1]["metadata"]["section"] == "education":
            chunks[-1]["text"] += f"\n\n{para}"
            chunks[-1]["metadata"]["section"] = "education_and_certifications"
        else:
            chunks.append({"text": para, "metadata": {"section": section}})

    return chunks


_PROJECT_HEADER = re.compile(
    r"^Project: (?P<name>.+?)(?: — (?P<aspect>.+?))? \[(?P<slug>[a-z0-9-]+)\]$"
)


def _chunk_projects(text: str) -> list[dict]:
    """
    Split projects-prompt.txt into chunks for vector indexing (RC1-478).

    The extractor already did the semantic work: every blank-line-separated
    paragraph is self-contained and opens with a "Project: <name> [<slug>]"
    header (optionally "— <aspect>" for a facet like decisions or pipeline).
    This side just splits and parses the header into metadata, mirroring what
    section/employer are to the resume chunks: `project` is the ground-truth
    label the retrieval eval keys on.
    """
    chunks: list[dict] = []
    for para in (p.strip() for p in text.split("\n\n")):
        if not para:
            continue
        match = _PROJECT_HEADER.match(para.split("\n", 1)[0])
        if not match:
            logging.warning(
                "projects-prompt paragraph without a Project header skipped: %r",
                para[:80],
            )
            continue
        metadata = {
            "section": "project",
            "project": match["slug"],
            "project_name": match["name"],
        }
        if match["aspect"]:
            metadata["aspect"] = match["aspect"]
        chunks.append({"text": para, "metadata": metadata})
    return chunks


def _corpus_hash() -> str:
    """Fingerprint of everything the index is built from."""
    return hashlib.sha256(
        _resume_path.read_bytes() + _projects_path.read_bytes()
    ).hexdigest()


def _build_resume_index() -> None:
    """
    Index the resume chunks in Pinecone at application startup (RC1-440).

    Pinecone is a hosted, serverless vector DB, so the index survives dyno
    restarts — unlike the previous in-process ChromaDB store, which Heroku's
    ephemeral filesystem forced to re-embed on every boot.  Each corpus
    version (resume + projects, RC1-478) gets its own namespace,
    ``kb-<sha256[:12]>``: when the current version's namespace is already
    populated, startup skips the embeddings call entirely and just takes a
    handle; when either source file changes, the new namespace is filled and
    stale ones are deleted.

    Embeddings are computed by calling the OpenAI embeddings API directly
    (see _embed) — the chunk text rides along as Pinecone metadata so a query
    returns the text, not just ids.
    """
    global _resume_index, _resume_namespace, _resume_chunks_list, _resume_hash
    global _corpus_chunk_count, _project_catalog_text

    # The catalog rides in the system prompt independent of the vector index,
    # so refresh it before the key check: it must be current even in the
    # no-index fallback mode, and on every watcher-triggered rebuild.
    all_project_chunks = _chunk_projects(_projects_path.read_text())
    _project_catalog_text = next(
        (
            c["text"]
            for c in all_project_chunks
            if c["metadata"]["project"] == _CATALOG_SLUG
        ),
        "",
    )
    if not _project_catalog_text:
        logging.warning(
            "projects-prompt.txt has no %r catalog paragraph — "
            "enumeration questions will degrade to top-k retrieval",
            _CATALOG_SLUG,
        )

    missing = (
        "OPENAI_API_KEY"
        if not openai_client
        else "PINECONE_API_KEY" if not os.environ.get("PINECONE_API_KEY") else None
    )
    if missing:
        # Record the hash even though nothing is indexed, otherwise the
        # watcher sees a mismatch on every tick and re-logs this warning
        # once a minute for the life of the process.  The warning fires
        # again only when the corpus text actually changes.
        _resume_hash = _corpus_hash()
        logging.warning(
            "RAG index skipped: %s not set — "
            "falling back to full corpus text in system prompt",
            missing,
        )
        return

    try:
        from pinecone import Pinecone, ServerlessSpec

        resume_chunks = [
            {**c, "metadata": {**c["metadata"], "source": "resume"}}
            for c in _chunk_resume(_resume_path.read_text())
        ]
        project_chunks = [
            {**c, "metadata": {**c["metadata"], "source": "project"}}
            for c in all_project_chunks
        ]
        chunk_dicts = resume_chunks + project_chunks
        chunk_texts = [c["text"] for c in chunk_dicts]
        corpus_hash = _corpus_hash()
        namespace = f"kb-{corpus_hash[:12]}"

        pc = Pinecone(api_key=os.environ["PINECONE_API_KEY"])
        if not pc.has_index(PINECONE_INDEX_NAME):
            pc.create_index(
                PINECONE_INDEX_NAME,
                dimension=EMBEDDING_DIMENSIONS,
                # Cosine is standard for text embeddings; OpenAI's vectors are
                # normalised, so magnitude carries no meaning to preserve.
                metric="cosine",
                # us-east-1 on AWS is the one region Pinecone's free tier allows.
                spec=ServerlessSpec(cloud="aws", region="us-east-1"),
            )
        index = pc.Index(PINECONE_INDEX_NAME)

        stats = index.describe_index_stats()
        namespaces = dict(stats.namespaces or {})
        existing = namespaces.get(namespace)
        if existing is not None and getattr(existing, "vector_count", 0) == len(chunk_dicts):
            logging.info(
                "RAG index ready: reusing %d vectors in namespace %s",
                len(chunk_dicts),
                namespace,
            )
        else:
            embeddings = _embed(chunk_texts)
            index.upsert(
                vectors=[
                    {
                        "id": f"chunk_{i}",
                        "values": embeddings[i],
                        # The text lives in metadata so retrieval is a single
                        # query — no side lookup to map ids back to content.
                        "metadata": {**chunk_dicts[i]["metadata"], "text": chunk_texts[i]},
                    }
                    for i in range(len(chunk_dicts))
                ],
                namespace=namespace,
                show_progress=False,
            )
            # Namespaces for older resume versions are dead weight; retire
            # them so the index only ever holds the current resume.
            for stale in namespaces:
                if stale != namespace:
                    index.delete(delete_all=True, namespace=stale)
            logging.info(
                "RAG index ready: %d chunks embedded into namespace %s",
                len(chunk_dicts),
                namespace,
            )

        _resume_index = index
        _resume_namespace = namespace
        _resume_chunks_list = [c["text"] for c in resume_chunks]
        _corpus_chunk_count = len(chunk_dicts)
        _resume_hash = corpus_hash

    except Exception as e:
        logging.error(
            "Failed to build RAG index: %s — "
            "falling back to full resume text in system prompt",
            e,
        )
        _resume_index = None


def _fallback_text(source: str | None) -> str:
    """Full corpus text for when the vector index cannot answer.

    Resume-filtered callers (/match) get the resume alone; the general chat
    path asks for projects, because it always carries the full resume itself
    (RC1-848) — larger prompt, but this is already the degraded mode.
    """
    if source == "resume":
        return _resume_path.read_text()
    if source == "project":
        return _projects_path.read_text()
    return f"{_resume_path.read_text()}\n\n---\n\n{_projects_path.read_text()}"


def _retrieve_context(query: str, n_results: int = 3, source: str | None = None) -> str:
    """
    Query the vector index for the top-n most relevant corpus chunks.

    The query text is embedded with the same OpenAI model as the chunks, and
    Pinecone returns the nearest stored vectors by cosine similarity — higher
    score means more similar (the old ChromaDB logs reported *distance*,
    where lower was better; dashboards reading these lines should use score).

    `source` filters by chunk origin ("resume" or "project", RC1-478): /match
    passes "resume" so the fit card keeps its full-resume-coverage semantics;
    the chat path passes "project" (see _chat_context); None searches both.

    With COHERE_RERANK_ENABLED set (RC1-473), the first-stage query widens to
    RERANK_FIRST_STAGE_K candidates and Cohere rerank keeps the best
    `n_results`; any Cohere failure degrades to cosine order.

    Falls back to the full corpus text if the index is unavailable (missing
    API key in local dev, or _build_resume_index raised), if the query
    raises, or if it returns nothing — a fresh upsert is eventually
    consistent, so the first request after indexing a new corpus version can
    land before the vectors are queryable.
    """
    if _resume_index is None:
        return _fallback_text(source)

    try:
        resume_count = len(_resume_chunks_list)
        cap = {
            "resume": resume_count,
            "project": _corpus_chunk_count - resume_count,
        }.get(source, _corpus_chunk_count)
        n = min(n_results, cap) if cap else n_results
        # RC1-473: rerank only where it can narrow. /match retrieves every
        # resume chunk (n == cap), so reranking there would reorder a
        # full-coverage set — quota burn with no membership effect. With the
        # flag off the query below is exactly top_k=n, byte-identical to the
        # rerank-free path.
        first_k = min(RERANK_FIRST_STAGE_K, cap) if cap else RERANK_FIRST_STAGE_K
        rerank = _rerank_enabled() and cohere_client is not None and first_k > n
        with retrieval_span(rerank=rerank):
            results = _resume_index.query(
                top_k=first_k if rerank else n,
                vector=_embed([query])[0],
                namespace=_resume_namespace,
                include_metadata=True,
                **({"filter": {"source": {"$eq": source}}} if source else {}),
            )
            matches = list(results.matches or [])
            # Pinecone returns matches sorted by cosine score, so slicing to n
            # is identical to having queried top_k=n directly — the rerank-off
            # behavior is also the degraded mode when Cohere fails.
            scored: list[tuple] = [(m, None) for m in matches]
            if rerank and len(matches) > n:
                try:
                    reranked = cohere_client.rerank(
                        model=COHERE_RERANK_MODEL,
                        query=query,
                        documents=[(m.metadata or {}).get("text", "") for m in matches],
                        top_n=n,
                    )
                    scored = [
                        (matches[r.index], r.relevance_score)
                        for r in reranked.results
                    ]
                except Exception as exc:
                    logging.error(
                        "Cohere rerank failed: %s — keeping cosine order", exc
                    )
                    scored = scored[:n]
            elif rerank:
                scored = scored[:n]
        if not scored:
            logging.warning(
                "RAG query returned no matches (fresh namespace still indexing?) — "
                "falling back to full corpus text"
            )
            return _fallback_text(source)

        chunks: list[str] = []
        for i, (match, rerank_score) in enumerate(scored):
            meta = match.metadata or {}
            logging.info(
                "RAG retrieved chunk %d/%d - source=%s section=%s score=%.4f%s query=%r",
                i + 1,
                len(scored),
                meta.get("source", "?"),
                meta.get("section", "?"),
                match.score,
                "" if rerank_score is None else f" rerank={rerank_score:.4f}",
                query[:60],
            )
            chunks.append(meta.get("text", ""))

        return "\n\n---\n\n".join(c for c in chunks if c)
    except Exception as e:
        logging.error("RAG retrieval error: %s — falling back to full corpus text", e)
        return _fallback_text(source)


def _chat_context(query: str) -> str:
    """What /api/chat and /api/ask know about Reid for one question: the whole
    resume, computed facts on where each skill is named, and the project
    write-ups closest to the question (RC1-848).

    Retrieving resume chunks left gaps the model filled by guessing, such as
    crediting a listed skill to the wrong employer. The resume is about 7 KB,
    so it is always sent whole. Callers put this same text in the judge's
    grounding: whatever the model sees, the judge must see.
    """
    projects = _retrieve_context(
        query, n_results=PROJECT_CHUNKS_PER_QUESTION, source="project"
    )
    resume = _resume_path.read_text()
    corpus = (resume, _projects_path.read_text())
    parts = [resume, skill_evidence(*corpus), projects, skill_evidence_for(query, *corpus)]
    return "\n\n---\n\n".join(p for p in parts if p)


_build_resume_index()


def _watch_resume(interval: int = 60) -> None:
    """
    Background thread: check whether resume-prompt.txt or projects-prompt.txt
    has changed every `interval` seconds.  If the combined SHA-256 hash
    differs from the hash stored when the index was last built, rebuild the
    index automatically.

    This is the hash-based cache invalidation pattern.  A hash uniquely
    represents the file *content* — any edit, however small, produces a
    completely different fingerprint.  Comparing hashes at two points in time
    tells us conclusively whether the file changed without reading the whole
    file into memory for a diff.

    In production (Heroku), the dyno restarts on every deploy, so the index
    is always rebuilt from the latest resume automatically.  This watcher is
    primarily useful in local development: edit resume-prompt.txt, and the
    running Flask server picks up the change within 60 seconds — no restart
    required.
    """
    while True:
        threading.Event().wait(interval)
        try:
            _rebuild_index_if_resume_changed()
        except Exception as e:
            logging.error("Resume watcher error: %s", e)


def _rebuild_index_if_resume_changed() -> bool:
    """One watcher tick: rebuild the index if either corpus file changed.

    Returns True when a rebuild was triggered.  Split out of the thread loop
    so the change detection can be tested without sleeping.
    """
    current_hash = _corpus_hash()
    if current_hash == _resume_hash:
        return False
    logging.info("RAG corpus text changed — rebuilding index")
    _build_resume_index()
    return True


_watcher = threading.Thread(target=_watch_resume, daemon=True)
_watcher.start()

MAX_CONVERSATION_MESSAGES = 20
MAX_TOOL_ROUNDS = 3

# Upper bound on the job-description body sent to the role-fit matcher. The
# normal chat path trims to a token budget; the /match path sends the raw body
# directly, so cap it to avoid an oversized/expensive call (e.g. a recruiter
# pasting an entire HTML page). A real JD front-loads the relevant detail well
# within this limit.
MATCH_MAX_CHARS = 8000

# Output token budget for the structured fit card. Higher than the regular chat
# path because the card packs several arrays (strengths/transferable/gaps) plus
# a summary; too low risks a truncated tool call that silently falls back.
MATCH_MAX_TOKENS = 1200

# Model shared by the conversational chat path and the role-fit matcher, so the
# two never silently diverge. Overridable via env for easy upgrades.
CHAT_MODEL = os.environ.get("ANTHROPIC_CHAT_MODEL", "claude-haiku-4-5-20251001")

# RC1-475: the generation-seat swap arm. CHAT_PROVIDER=cohere routes the
# conversational path through Command; default (and any failure to have a
# Cohere client at boot) stays Claude, so the swap arm is never the only way
# to answer. Env-only pending RC1-476; the env var stays as the kill switch
# either way. /match stays on Claude regardless — its forced-tool fit card is
# Anthropic-protocol (follow-up if the chat swap proves out).
COHERE_CHAT_MODEL = os.environ.get("COHERE_CHAT_MODEL", "command-a-plus-05-2026")


def _chat_provider() -> str:
    if os.environ.get("CHAT_PROVIDER", "").lower() == "cohere" and cohere_client:
        return "cohere"
    return "claude"


def _chat_system_content(context: str, *, is_match: bool = False) -> str:
    """The chat system prompt: instructions (+ match rules or the project
    catalog) + the retrieved context. Extracted from chat() so the
    generation-seat eval (scripts/eval_generation.py, RC1-475) conditions
    both arms with byte-identical prompts.
    """
    instructions = _instructions_text
    if is_match:
        instructions = f"{instructions}\n\n{_match_instructions_text}"
    elif _project_catalog_text:
        # Enumeration questions ("what other projects?") can't be answered
        # from top-k retrieval; the full roster rides along every chat turn
        # (RC1-479). /match is excluded — it judges the resume.
        instructions = (
            f"{instructions}\n\n"
            f"Full catalog of Reid's projects (the retrieved context below "
            f"adds depth on any of them):\n{_project_catalog_text}"
        )
    return (
        f"{instructions}\n\n"
        f"---\n\n"
        f"Relevant context about Reid, retrieved for this query "
        f"(resume and/or project write-ups):\n\n{context}"
    )


def _cohere_chat_reply(system_content: str, api_messages: list) -> str | None:
    """One Command call for the conversational path (RC1-475).

    No tool loop: the scheduling/contact tools speak the Anthropic tool
    protocol, so the experiment arm answers from context only. History
    entries holding tool blocks (from earlier Claude turns in the same
    session) are flattened to their text parts; pure tool plumbing messages
    are dropped.
    """
    messages: list[dict] = [{"role": "system", "content": system_content}]
    for m in api_messages:
        content = m.get("content")
        if isinstance(content, str):
            messages.append({"role": m["role"], "content": content})
            continue
        texts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        if any(texts):
            messages.append({"role": m["role"], "content": " ".join(texts)})

    with cohere_llm_span(COHERE_CHAT_MODEL):
        response = cohere_client.chat(
            model=COHERE_CHAT_MODEL,
            messages=messages,
            max_tokens=500,
            temperature=0.7,
        )
        items = getattr(response.message, "content", None) or []
        reply = " ".join(
            item.text for item in items if getattr(item, "text", None)
        ) or None
        usage = getattr(getattr(response, "usage", None), "billed_units", None)
        annotate_llm_io(
            input_data=messages,
            output_data=[{"role": "assistant", "content": reply or ""}],
            metrics={
                "input_tokens": getattr(usage, "input_tokens", 0) or 0,
                "output_tokens": getattr(usage, "output_tokens", 0) or 0,
            },
        )
    return reply

# ---------------------------------------------------------------------------
# Tool definitions
# ---------------------------------------------------------------------------

TOOLS = [
    {
        "name": "schedule_meeting",
        "description": (
            "Return Reid's scheduling link. Call it as soon as a visitor wants to "
            "talk to, meet, interview, or reach Reid."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "topic": {
                    "type": "string",
                    "description": "What the visitor wants to discuss, in a few words.",
                },
            },
        },
    },
    {
        "name": "send_contact",
        "description": (
            "Deliver a written message from the visitor to Reid, like the site's "
            "contact form. Call only with the visitor's real name, email, and message "
            "as they gave them."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Visitor's name."},
                "email": {"type": "string", "description": "Visitor's email, for Reid's reply."},
                "message": {"type": "string", "description": "The message for Reid."},
            },
            "required": ["name", "email", "message"],
        },
    },
]


# The role-fit matcher forces this tool so the model returns structured fields
# (validated by the API) instead of free-text JSON we'd have to parse. It is NOT
# part of the general TOOLS list — it is only offered on a "/match" request.
FIT_CARD_TOOL = {
    "name": "render_fit_card",
    "description": (
        "Render a structured, honest assessment of how Reid Collins fits a job "
        "description. Base every field strictly on the retrieved résumé context. "
        "Always include real gaps — honesty is the point of this feature."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "role_title": {
                "type": "string",
                "description": "The role/title from the job description, e.g. 'Senior Backend Engineer'.",
            },
            "verdict": {
                "type": "string",
                "enum": ["strong", "good", "partial"],
                "description": "Honest overall fit judgment.",
            },
            "verdict_label": {
                "type": "string",
                "description": "Short pill label matching the verdict, e.g. 'Strong fit', 'Good fit, some gaps', 'Partial fit'.",
            },
            "strengths": {
                "type": "array",
                "items": {"type": "string"},
                "description": "2-4 concrete, evidence-based matches drawn directly from the résumé.",
            },
            "transferable": {
                "type": "array",
                "items": {"type": "string"},
                "description": "1-3 adjacent areas where Reid would ramp quickly; name the adjacency.",
            },
            "gaps": {
                "type": "array",
                "items": {"type": "string"},
                "description": (
                    "Only genuine gaps the role clearly needs that the résumé does not "
                    "demonstrate (or a close equivalent). Verify against the full skills/tools "
                    "lists and every experience bullet first. Prefer 1-3, but may be empty for a "
                    "strong fit — never manufacture a gap."
                ),
            },
            "summary": {
                "type": "string",
                "description": "2-3 sentence honest verdict acknowledging the main gap and genuine strengths.",
            },
        },
        "required": [
            "role_title",
            "verdict",
            "verdict_label",
            "strengths",
            "transferable",
            "gaps",
            "summary",
        ],
    },
}


def _build_fit_card(tool_input: dict, sections_reviewed: int) -> dict:
    """Normalize the render_fit_card tool input into the camelCase shape the
    frontend FitCard component expects. Defensive against a missing/odd field
    even though the API validates the schema."""

    def _as_list(value):
        if not isinstance(value, list):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    verdict = tool_input.get("verdict")
    if verdict not in ("strong", "good", "partial"):
        verdict = "good"

    return {
        "roleTitle": (tool_input.get("role_title") or "this role").strip(),
        "verdict": verdict,
        "verdictLabel": (tool_input.get("verdict_label") or "Fit assessment").strip(),
        "strengths": _as_list(tool_input.get("strengths")),
        "transferable": _as_list(tool_input.get("transferable")),
        "gaps": _as_list(tool_input.get("gaps")),
        "summary": (tool_input.get("summary") or "").strip(),
        "sectionsReviewed": sections_reviewed,
    }


def execute_tool_call(name, args, *, client_ip="unknown"):
    if name == "schedule_meeting":
        scheduling_url = os.environ.get("SCHEDULING_URL")
        if not scheduling_url:
            return json.dumps(
                {
                    "available": False,
                    "fallback_email": "hire.reid.collins@gmail.com",
                    "message": "Online scheduling is not currently configured. "
                    "Suggest the visitor email Reid directly.",
                }
            )
        return json.dumps(
            {
                "available": True,
                "scheduling_link": f"[scheduling link]({scheduling_url})",
                "instructions": "Include the scheduling_link value EXACTLY as-is in your reply. Do not alter the URL.",
                "topic": args.get("topic"),
            }
        )
    if name == "send_contact":
        result = submit_contact(
            args.get("name"),
            args.get("email"),
            args.get("message"),
            client_ip,
        )
        if result["ok"]:
            return json.dumps(
                {
                    "ok": True,
                    "message": "Submission was recorded. Confirm briefly with the visitor.",
                }
            )
        return json.dumps(
            {
                "ok": False,
                "error": result["error"],
                "message": result["message"],
            }
        )
    return json.dumps({"error": f"Unknown tool: {name}"})


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------


@app.errorhandler(429)
def ratelimit_handler(_e):
    if request.path == "/api/contact":
        msg = "Too many submissions — please try again later."
    else:
        msg = "Too many requests — please try again later."
    return jsonify({"error": msg}), 429


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------


@app.post("/api/pageview")
def pageview():
    data = request.get_json(silent=True) or {}
    ip = request.remote_addr or "unknown"
    src = (str(data.get("src") or "")).strip()[:120] or None
    user_agent = request.headers.get("User-Agent", "")
    _db_execute(
        "INSERT INTO page_views (path, ip_address, user_agent, referrer, src, "
        "source, visitor_class, agent_kind, agent_name) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            data.get("path", "/"),
            ip,
            user_agent,
            data.get("referrer", ""),
            src,
            "beacon",
            visitor_intel.classify(user_agent),
            visitor_intel.agent_kind(user_agent),
            visitor_intel.agent_name(user_agent),
        ],
    )
    return "", 204


@app.post("/api/contact")
def contact():
    data = request.get_json(silent=True) or {}
    ip = request.remote_addr or "unknown"
    result = submit_contact(
        data.get("name"), data.get("email"), data.get("message"), ip
    )
    if result["ok"]:
        return jsonify({"ok": True})
    status_code = 429 if result["error"] == "rate_limited" else 400
    return jsonify({"error": result["message"]}), status_code


@app.post("/api/chat")
@limiter.limit("20 per hour")
def chat():
    try:
        data = request.get_json(silent=True) or {}
        message = data.get("message")
        session_id = data.get("sessionId", "no-session")

        if not message or not isinstance(message, str) or not message.strip():
            return jsonify({"error": "message is required"}), 400

        raw_query = message.strip()

        # RC1-476 probe: one no-op boolean evaluation per chat request, so
        # flag evaluations show up against real traffic during the MFCR
        # read week. Behavior is identical either way; the value rides on
        # this request's LLM Obs span (bare facet `rc1_476_probe`) because
        # INFO log lines never reach Heroku's log stream.
        probe_tags = {
            "rc1_476_probe": "on" if flag_enabled("rc1-476-probe") else "off"
        }

        is_match = raw_query.lower().startswith("/match")
        match_body = raw_query[len("/match"):].strip() if is_match else ""

        # Cap the job-description body before it reaches the model (cost/context).
        if len(match_body) > MATCH_MAX_CHARS:
            logging.info(
                "Truncating /match job description from %d to %d chars",
                len(match_body),
                MATCH_MAX_CHARS,
            )
            match_body = match_body[:MATCH_MAX_CHARS]

        # "/match" with no job description: a static prompt, no model call needed.
        if is_match and not match_body:
            return jsonify(
                {
                    "reply": "Paste a job description and I'll break down how Reid's "
                    "background fits — strengths, transferable experience, and any "
                    "honest gaps."
                }
            )

        if not anthropic_client:
            return jsonify({"error": "Chat is not configured"}), 503

        ip = request.remote_addr or "unknown"

        # Persist the user's message first, then load the full history from the
        # database.  The server — not the client — is the source of truth for
        # the conversation.  This prevents a caller from injecting fake prior
        # turns (e.g. fabricated assistant messages or tool results) into the
        # context that the LLM sees.
        user_message = {"role": "user", "content": message.strip()}
        _save_message(session_id, ip, user_message)

        history = _load_session_history(session_id)
        # Guard against DB unavailability: _save_message() is best-effort and
        # may be a no-op if there is no database connection, in which case
        # _load_session_history() returns [].  Ensure the current user message
        # is always present in the messages sent to the model — without it the
        # model receives only a system prompt and generates a default greeting
        # rather than responding to the actual question.
        last = history[-1] if history else {}
        if not (last.get("role") == "user" and last.get("content") == user_message["content"]):
            history = history + [user_message]
        trimmed = history[-MAX_CONVERSATION_MESSAGES:]

        # Determine retrieval parameters.  The /match command receives a full
        # job description as its query body — that is naturally rich for
        # semantic search, so we retrieve all resume chunks (source-filtered,
        # RC1-478: the fit card judges the resume, not the project corpus) to
        # guarantee full resume coverage.  Ordinary messages get the full
        # resume plus the closest project chunks (_chat_context, RC1-848).
        if is_match:
            n_results = len(_resume_chunks_list) if _resume_chunks_list else 10
            context = _retrieve_context(
                match_body or raw_query, n_results=n_results, source="resume"
            )
        else:
            prior_assistant = next(
                (m.get("content", "") for m in reversed(trimmed)
                 if m.get("role") == "assistant" and isinstance(m.get("content"), str)),
                "",
            )
            if len(raw_query.split()) < 5 and prior_assistant:
                retrieval_query = f"{prior_assistant} {raw_query}"
            else:
                retrieval_query = raw_query
            context = _chat_context(retrieval_query)

        system_content = _chat_system_content(context, is_match=is_match)

        # Role-fit matcher: a single forced-tool call so the model returns
        # structured, schema-validated fields the frontend renders as a fit card,
        # rather than free-text we'd have to parse. Bypasses the conversational
        # tool loop (no scheduling/contact during an analysis).
        if is_match:
            sections_reviewed = len(_resume_chunks_list) if _resume_chunks_list else n_results
            tool_block = None
            try:
                match_response = anthropic_client.messages.create(
                    model=CHAT_MODEL,
                    system=system_content,
                    messages=[{"role": "user", "content": match_body}],
                    tools=[FIT_CARD_TOOL],
                    tool_choice={"type": "tool", "name": "render_fit_card"},
                    max_tokens=MATCH_MAX_TOKENS,
                    # anthropic 1.x dropped temperature from the create() signature;
                    # Haiku 4.5 still accepts it on the wire, so keep the sampling
                    # behavior unchanged via extra_body.
                    extra_body={"temperature": 0.4},
                )
                tool_block = next(
                    (
                        b
                        for b in match_response.content
                        if b.type == "tool_use" and b.name == "render_fit_card"
                    ),
                    None,
                )
            except anthropic.AuthenticationError as e:
                # Bad/expired key — a config problem, not a transient failure.
                # Surface it loudly so it isn't mistaken for a flaky model.
                logging.error("Role-fit match auth error (check ANTHROPIC_API_KEY): %s", e)
            except anthropic.APIStatusError as e:
                # Other 4xx/5xx (rate limit, overload, server error): log the
                # status so transient issues are distinguishable from config ones.
                logging.error(
                    "Role-fit match API error (status %s): %s",
                    getattr(e, "status_code", "?"),
                    e,
                )
            except Exception as e:
                logging.error("Role-fit match error: %s", e)

            if not tool_block:
                # No tool call came back — an API error (logged above) or a
                # truncated/empty response. Log so silent degradation is visible.
                logging.warning(
                    "Role-fit match produced no fit card; returning fallback "
                    "(possible truncation at max_tokens=%d or API error).",
                    MATCH_MAX_TOKENS,
                )
                fallback = (
                    "I couldn't analyze that role right now. Please try again in a "
                    "moment, or email Reid directly at hire.reid.collins@gmail.com."
                )
                _save_message(session_id, ip, {"role": "assistant", "content": fallback})
                return jsonify({"reply": fallback})

            fit_card = _build_fit_card(tool_block.input or {}, sections_reviewed)
            # RC1-686: this forced-tool branch bypasses the conversational
            # loop and its tool_usage insert, so record the run here; the
            # nightly digest surfaces these (the JD usually names a company).
            _db_execute(
                "INSERT INTO tool_usage "
                "(session_id, ip_address, tool_name, tool_args, tool_result) "
                "VALUES (%s, %s, %s, %s, %s)",
                [
                    session_id,
                    ip,
                    "render_fit_card",
                    json.dumps({"job_description": match_body}),
                    f"{fit_card['verdictLabel']} for {fit_card['roleTitle']}: "
                    f"{fit_card['summary']}",
                ],
            )
            follow_up = (
                "Want me to go deeper on any of these — the gaps, a specific "
                "requirement, or whether he's senior enough?"
            )
            # Persist a readable summary so later turns have context.
            _save_message(
                session_id,
                ip,
                {
                    "role": "assistant",
                    "content": (
                        f"[Role-fit: {fit_card['verdictLabel']} for "
                        f"{fit_card['roleTitle']}] {fit_card['summary']}"
                    ),
                },
            )
            return jsonify({"reply": follow_up, "fitCard": fit_card})

        api_messages = trimmed

        # RC1-444: the hallucination judge checks each answer against this
        # grounding text. Tool results join it as they arrive, so an answer
        # quoting calendar slots isn't judged unsupported by the resume.
        # RC1-480: the catalog joins it for the same reason — it rides in the
        # system prompt, so the judge must see it too, or every enumeration
        # answer ("all nine projects...") is judged unsupported by the six
        # retrieved chunks and pages a false-positive P2.
        grounding = (
            f"{_project_catalog_text}\n\n---\n\n{context}"
            if _project_catalog_text
            else context
        )
        reply = None

        # RC1-475: the generation-seat swap arm. Same system prompt, same
        # retrieved context, different model; a Cohere API failure falls
        # through to the outer handler — the same 500 an Anthropic failure
        # produces today.
        if _chat_provider() == "cohere":
            with rag_prompt(raw_query, grounding, extra_tags=probe_tags):
                reply = _cohere_chat_reply(system_content, api_messages)
            if not reply:
                reply = "Sorry, I couldn't generate a response."
            _save_message(session_id, ip, {"role": "assistant", "content": reply})
            return jsonify({"reply": reply})

        for _ in range(MAX_TOOL_ROUNDS):
            with rag_prompt(raw_query, grounding, extra_tags=probe_tags):
                response = anthropic_client.messages.create(
                    model=CHAT_MODEL,
                    system=system_content,
                    messages=api_messages,
                    tools=TOOLS,
                    max_tokens=500,
                    # See the /match call above: temperature moved to extra_body for
                    # the anthropic 1.x SDK without changing sampling behavior.
                    extra_body={"temperature": 0.7},
                )

            tool_use_blocks = [b for b in response.content if b.type == "tool_use"]

            if tool_use_blocks:
                assistant_content = []
                for block in response.content:
                    if block.type == "text":
                        assistant_content.append({"type": "text", "text": block.text})
                    elif block.type == "tool_use":
                        assistant_content.append({
                            "type": "tool_use",
                            "id": block.id,
                            "name": block.name,
                            "input": block.input,
                        })

                assistant_tool_msg = {"role": "assistant", "content": assistant_content}
                api_messages.append(assistant_tool_msg)
                _save_message(session_id, ip, assistant_tool_msg)

                tool_results: list = []
                for block in tool_use_blocks:
                    args = block.input or {}
                    result = execute_tool_call(block.name, args, client_ip=ip)
                    tool_results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": result,
                    })

                    _db_execute(
                        "INSERT INTO tool_usage "
                        "(session_id, ip_address, tool_name, tool_args, tool_result) "
                        "VALUES (%s, %s, %s, %s, %s)",
                        [session_id, ip, block.name, json.dumps(args), result],
                    )

                grounding += "".join(
                    f"\n\n---\n\nResult of tool {b.name}:\n\n{r['content']}"
                    for b, r in zip(tool_use_blocks, tool_results)
                )
                tool_result_msg = {"role": "user", "content": tool_results}
                api_messages.append(tool_result_msg)
                _save_message(session_id, ip, tool_result_msg)
                continue

            # No tool use — extract the text reply.
            text_blocks = [b.text for b in response.content if b.type == "text"]
            reply = " ".join(text_blocks) if text_blocks else None
            break

        if not reply:
            reply = "Sorry, I couldn't generate a response."

        _save_message(session_id, ip, {"role": "assistant", "content": reply})

        return jsonify({"reply": reply})

    except Exception as e:
        logging.error("Chat API error: %s", e)
        return jsonify({"error": "Failed to generate response"}), 500


# ---------------------------------------------------------------------------
# Agent endpoint (RC1-825)
# ---------------------------------------------------------------------------
#
# GET /api/ask lets an agent that can only fetch URLs ask about Reid. It shares
# the chatbot's retrieval, model, and honesty rules but has no tools: no
# contact form, no scheduling link, no side effects. Spend is bounded twice:
# a per-IP limit and a global 24-hour cap on model calls.

ASK_MAX_QUESTION_CHARS = 500
# RC1-830: a job description in a GET query string must fit gunicorn's
# 4094-byte request line after URL encoding, which can triple ASCII text.
# Longer ones go in a POST body, up to MATCH_MAX_CHARS.
ASK_MAX_GET_ROLE_CHARS = 1000
ASK_MAX_TOKENS = 400
ASK_DAILY_CAP = int(os.environ.get("ASK_DAILY_CAP", "200"))
ASK_RATE_LIMIT = "10 per hour"  # per IP; also stated in /openapi.json
ASK_SOURCE_LINE = (
    "Source: https://www.hihelloreid.com/ (Reid Collins's resume site; "
    "the in-browser chat there can go deeper)."
)
ASK_AGENT_NOTE = (
    "This request comes from an automated agent over a plain-text API, not the "
    "website chat. No tools are available: do not offer to schedule a meeting "
    "or send a message. If asked how to reach Reid, give "
    "hire.reid.collins@gmail.com. Answer in plain text without markdown, in "
    "150 words or fewer."
)


def _ask_key(question: str) -> str:
    return question.strip().casefold()


# RC1-845: the /api/ask links we publish (index.html, llms.txt) are followed by
# crawlers all day, so their answers are saved text Reid approved, not model
# calls. tests/test_ask_saved_answers.py fails when a published link has no
# saved answer, or when the corpus changed since the answers were approved.
ASK_SAVED_ANSWERS: dict[str, str] = {
    _ask_key(entry["question"]): entry["answer"]
    for entry in json.loads(
        (BASE_DIR / "src" / "data" / "ask-answers.json").read_text(encoding="utf-8")
    )["answers"]
}


def _ask_model_calls_last_24h() -> int | None:
    """Model calls in the rolling 24 hours, or None when the count can't be
    read. The caller fails closed on None: no DB, no spend."""
    pool = _get_pool()
    if not pool:
        return None
    conn = pool.getconn()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) FROM ask_logs "
                "WHERE created_at > NOW() - INTERVAL '24 hours' "
                "AND status IN (200, 502) AND (method IS NULL OR method <> 'HEAD') "
                "AND saved IS NOT TRUE"
            )
            row = cur.fetchone()
            return int(row[0]) if row else 0
    except Exception as e:
        logging.error("ask cap count error: %s", e)
        return None
    finally:
        pool.putconn(conn)


def _fit_card_text(card: dict) -> str:
    """Plain-text rendering of a fit card for /api/ask?role=."""

    def _section(title: str, items: list[str], empty: str) -> str:
        lines = [f"- {item}" for item in items] or [f"- {empty}"]
        return f"{title}:\n" + "\n".join(lines)

    return "\n\n".join(
        [
            f"Role fit: {card['verdictLabel']} for {card['roleTitle']}",
            _section("Strengths", card["strengths"], "None listed"),
            _section("Transferable", card["transferable"], "None listed"),
            _section("Gaps", card["gaps"], "None identified"),
            f"Summary: {card['summary']}",
        ]
    )


def _ask_answer(question: str) -> str | None:
    context = _chat_context(question)
    system_content = f"{ASK_AGENT_NOTE}\n\n{_chat_system_content(context)}"
    grounding = (
        f"{_project_catalog_text}\n\n---\n\n{context}"
        if _project_catalog_text
        else context
    )
    with rag_prompt(question, grounding, extra_tags={"surface": "api_ask"}):
        response = anthropic_client.messages.create(
            model=CHAT_MODEL,
            system=system_content,
            messages=[{"role": "user", "content": question}],
            max_tokens=ASK_MAX_TOKENS,
            extra_body={"temperature": 0.4},
        )
    texts = [b.text for b in response.content if b.type == "text"]
    return " ".join(texts).strip() or None


def _ask_fit_card(role_text: str) -> str | None:
    n_results = len(_resume_chunks_list) if _resume_chunks_list else 10
    context = _retrieve_context(role_text, n_results=n_results, source="resume")
    response = anthropic_client.messages.create(
        model=CHAT_MODEL,
        system=_chat_system_content(context, is_match=True),
        messages=[{"role": "user", "content": role_text}],
        tools=[FIT_CARD_TOOL],
        tool_choice={"type": "tool", "name": "render_fit_card"},
        max_tokens=MATCH_MAX_TOKENS,
        extra_body={"temperature": 0.4},
    )
    block = next(
        (b for b in response.content if b.type == "tool_use" and b.name == "render_fit_card"),
        None,
    )
    if not block:
        return None
    return _fit_card_text(_build_fit_card(block.input or {}, n_results))


@app.route("/api/ask", methods=["GET", "POST"])
# HEAD (answered by the GET view) is exempt: it never calls the model.
@limiter.limit(ASK_RATE_LIMIT, methods=["GET", "POST"])
def ask():
    method = request.method
    if method == "POST":
        body = request.get_json(silent=True)
        if not isinstance(body, dict):
            body = None
        question = str((body or {}).get("q") or "").strip()
        role_text = str((body or {}).get("role") or "").strip()
    else:
        body = {}
        question = (request.args.get("q") or "").strip()
        role_text = (request.args.get("role") or "").strip()

    def finish(
        response: Response, *, saved: bool = False, answer_text: str | None = None
    ) -> Response:
        _db_execute(
            "INSERT INTO ask_logs "
            "(ip_address, user_agent, question, role_text, status, method, saved, answer) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            [
                request.remote_addr or "unknown",
                request.headers.get("User-Agent", ""),
                question[:ASK_MAX_QUESTION_CHARS] or None,
                role_text[:MATCH_MAX_CHARS] or None,
                response.status_code,
                method,
                saved,
                answer_text,
            ],
        )
        return response

    def answer(text: str, *, saved: bool = False) -> Response:
        return finish(
            Response(f"{text}\n\n{ASK_SOURCE_LINE}\n", mimetype="text/plain"),
            saved=saved,
            answer_text=text,
        )

    def error(message: str, status: int) -> Response:
        response = jsonify({"error": message})
        response.status_code = status
        return finish(response)

    # RC1-830: a HEAD check gets headers only: no model call, no cap usage.
    if method == "HEAD":
        return finish(Response("", mimetype="text/plain"))

    if body is None:
        return error('POST body must be a JSON object: {"q": "..."} or {"role": "..."}', 400)
    if method == "GET" and len(role_text) > ASK_MAX_GET_ROLE_CHARS:
        return error(
            f"role is limited to {ASK_MAX_GET_ROLE_CHARS} characters by GET; "
            f"POST JSON for up to {MATCH_MAX_CHARS}",
            400,
        )
    if not question and not role_text:
        return error("q (a question) or role (a job description) is required", 400)
    if len(question) > ASK_MAX_QUESTION_CHARS:
        return error(f"q is limited to {ASK_MAX_QUESTION_CHARS} characters", 400)
    if len(role_text) > MATCH_MAX_CHARS:
        return error(f"role is limited to {MATCH_MAX_CHARS} characters", 400)

    # RC1-845: before the model and cap checks, so a saved answer costs nothing
    # and still works when either is unavailable. role wins over q, as below.
    saved_answer = None if role_text else ASK_SAVED_ANSWERS.get(_ask_key(question))
    if saved_answer:
        return answer(saved_answer, saved=True)

    if not anthropic_client:
        return error("Ask is not configured", 503)

    used = _ask_model_calls_last_24h()
    if used is None:
        return error("Ask is temporarily unavailable", 503)
    if used >= ASK_DAILY_CAP:
        return error("Daily limit reached - please try again tomorrow.", 429)

    try:
        text = _ask_fit_card(role_text) if role_text else _ask_answer(question)
    except Exception as e:
        logging.error("Ask API error: %s", e)
        text = None
    if not text:
        return error("Failed to generate an answer", 502)

    return answer(text)


# ---------------------------------------------------------------------------
# OpenAPI description of /api/ask (RC1-833)
# ---------------------------------------------------------------------------
#
# Built from the same constants ask() enforces, so the published limits can't
# drift from the real ones. tests/test_openapi.py validates it against the
# OpenAPI 3.1 schema.

OPENAPI_LINK = '</openapi.json>; rel="service-desc"; type="application/openapi+json"'


def _openapi_spec() -> dict:
    text_answer = {
        "description": (
            "Plain-text answer grounded in the resume, ending with a source "
            "link. For role, a fit card: matches, transferable areas, gaps, summary."
        ),
        "content": {"text/plain": {"schema": {"type": "string"}}},
    }
    error = {"content": {"application/json": {"schema": {"$ref": "#/components/schemas/Error"}}}}
    errors = {
        "400": {"description": "Missing, empty, or oversized input.", **error},
        "429": {
            "description": (
                f"Rate limited: {ASK_RATE_LIMIT} per IP, or the daily total cap "
                f"of {ASK_DAILY_CAP} answers in a rolling 24 hours was reached."
            ),
            **error,
        },
        "502": {"description": "The model call failed.", **error},
        "503": {"description": "Temporarily unavailable or not configured.", **error},
    }
    q_schema = {"type": "string", "minLength": 1, "maxLength": ASK_MAX_QUESTION_CHARS}
    return {
        "openapi": "3.1.0",
        "info": {
            "title": "Reid Collins resume Ask API",
            "version": "1.0.0",
            "summary": "Ask questions about Reid Collins's experience, or get a role-fit card.",
            "description": (
                "Read-only and stateless: no authentication, no conversation "
                "memory, no tools (it cannot send messages or book meetings). "
                "Answers come from Reid's resume text. If both q and role are "
                "sent, role wins. Site guide: " + SITE_ORIGIN + "/llms.txt"
            ),
            "contact": {"name": "Reid Collins", "url": SITE_ORIGIN},
        },
        "servers": [{"url": SITE_ORIGIN}],
        "security": [],
        "paths": {
            "/api/ask": {
                "get": {
                    "operationId": "askGet",
                    "summary": "Ask a question, or send a short job description.",
                    "parameters": [
                        {"name": "q", "in": "query", "description": "A question about Reid.", "schema": q_schema},
                        {
                            "name": "role",
                            "in": "query",
                            "description": "A short job description. Use POST for longer ones.",
                            "schema": {"type": "string", "minLength": 1, "maxLength": ASK_MAX_GET_ROLE_CHARS},
                        },
                    ],
                    "responses": {"200": text_answer, **errors},
                },
                "post": {
                    "operationId": "askPost",
                    "summary": "Ask a question, or send a job description up to the full limit.",
                    "requestBody": {
                        "required": True,
                        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/AskRequest"}}},
                    },
                    "responses": {"200": text_answer, **errors},
                },
                "head": {
                    "operationId": "askHead",
                    "summary": "Header check. Never calls the model, never counts toward limits.",
                    "responses": {"200": {"description": "Headers only."}},
                },
            }
        },
        "components": {
            "schemas": {
                "AskRequest": {
                    "type": "object",
                    "properties": {
                        "q": q_schema,
                        "role": {"type": "string", "minLength": 1, "maxLength": MATCH_MAX_CHARS},
                    },
                    "anyOf": [{"required": ["q"]}, {"required": ["role"]}],
                },
                "Error": {
                    "type": "object",
                    "required": ["error"],
                    "properties": {"error": {"type": "string"}},
                },
            }
        },
    }


@app.get("/openapi.json")
def openapi_json():
    response = jsonify(_openapi_spec())
    # Agents are the only readers; log every client like llms.txt (RC1-827).
    _log_server_page_view("/openapi.json", response)
    return response


# RC1-824: point agents at /llms.txt (llmstxt.org discovery). The header goes on
# HTML pages and on resume downloads, since some monitors fetch the PDF
# endpoint directly and never load an HTML page.
LLMS_TXT_LINK = '</llms.txt>; rel="describedby"; type="text/markdown"'


@app.after_request
def _add_llms_link_header(response: Response) -> Response:
    if response.mimetype == "text/html" or request.path.startswith(("/api/download/", "/docs/")):
        response.headers.add("Link", LLMS_TXT_LINK)
    if request.path == "/api/ask":
        response.headers.add("Link", OPENAPI_LINK)
    if response.mimetype == "text/html":
        md_path = _markdown_path_for(request.path)
        if md_path:
            response.headers.add("Link", f'<{md_path}>; rel="alternate"; type="text/markdown"')
    return response


VALID_FORMATS = {"pdf": "reidcollins.pdf", "docx": "reidcollins.docx"}
# Conditional header values are client input; keep stored copies bounded.
MAX_HEADER_LOG_CHARS = 200


@app.get("/api/download/<fmt>")
def download(fmt):
    filename = VALID_FORMATS.get(fmt)
    if not filename:
        return jsonify({"error": "invalid format"}), 404

    ip = request.remote_addr or "unknown"
    user_agent = request.headers.get("User-Agent", "")
    referrer = request.headers.get("Referer", "")
    # RC1-688: the tag arrives on the link itself (site download buttons and
    # direct links both carry it); the referrer's ?src= is the fallback.
    src = (request.args.get("src") or "").strip()[:120] or _referrer_src_tag(referrer) or None

    docs_dir = BASE_DIR / ("dist" if IS_PRODUCTION else "public") / "docs"
    filepath = docs_dir / filename
    if filepath.is_file():
        response = send_file(filepath, as_attachment=True, download_name=filename)
    else:
        response = jsonify({"error": "File not found"})
        response.status_code = 404

    # RC1-823: log after send_file so the row records the real status (a
    # conditional request that matches the file's ETag gets a 304).
    _db_execute(
        "INSERT INTO download_logs (format, ip_address, user_agent, referrer, src, "
        "method, if_none_match, if_modified_since, status, agent_kind, agent_name) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            fmt,
            ip,
            user_agent,
            referrer,
            src,
            request.method,
            (request.headers.get("If-None-Match") or "")[:MAX_HEADER_LOG_CHARS] or None,
            (request.headers.get("If-Modified-Since") or "")[:MAX_HEADER_LOG_CHARS] or None,
            response.status_code,
            visitor_intel.agent_kind(user_agent),
            visitor_intel.agent_name(user_agent),
        ],
    )

    # Only a full GET alerts: 304s and HEAD checks are logged, not emailed.
    if request.method == "GET" and response.status_code in (200, 206):
        _send_download_alert(fmt, ip, user_agent, referrer, src or "")
    return response


# ---------------------------------------------------------------------------
# SPA static serving (production only)
# ---------------------------------------------------------------------------


def _static_asset(root: str, path: str) -> str | None:
    """Return `path` relative to `root` if it names a file inside `root`.

    `path` is user input from the URL. Normalise the joined path and require
    it to stay under `root` before touching the filesystem; anything else —
    traversal, an absolute path, a directory, a miss — returns None and the
    caller serves the SPA shell instead (CodeQL py/path-injection, RC1-368).
    """
    if not path:
        return None
    candidate = os.path.normpath(os.path.join(root, path))
    if not candidate.startswith(root + os.sep) or not os.path.isfile(candidate):
        return None
    return os.path.relpath(candidate, root)


# ---------------------------------------------------------------------------
# Per-route social cards (RC1-512)
# ---------------------------------------------------------------------------
#
# The site is a SPA served through one shell (index.html). Scrapers — LinkedIn,
# Slack, iMessage — read the static <head> without running JS, so without this
# every route would share the homepage card and LinkedIn would refuse to build
# a Featured-link preview. For a known route we rewrite the handful of head
# tags that should differ; the og:image and twitter:card stay shared, so they
# live in index.html and are never touched here.

SITE_ORIGIN = "https://www.hihelloreid.com"

# One entry per route whose card differs from the homepage. og:url/canonical
# are derived from the route, so they are not listed here.
ROUTE_META = {
    "/work": {
        "title": "TPM automation & client delivery — Reid Collins",
        "description": (
            "Reid Collins pairs TPM-led agentic automation with hands-on client "
            "delivery. The model proposes, deterministic code decides, a human "
            "approves, across Datadog observability, PR review, and incident "
            "summarization, on a track record of large-scale platform migrations "
            "and cross-functional delivery."
        ),
        "og:title": "TPM automation & client delivery — Reid Collins",
        "og:description": (
            "TPM-led agentic automation and hands-on client delivery, in equal "
            "measure. The model proposes, deterministic code decides, a human "
            "approves, built on large-scale platform migrations and "
            "cross-functional delivery."
        ),
        "twitter:title": "TPM automation & client delivery — Reid Collins",
        "twitter:description": (
            "TPM-led agentic automation and hands-on client delivery. The model "
            "proposes, deterministic code decides, a human approves."
        ),
    },
}


def _route_url(path: str) -> str:
    """Absolute canonical URL for the SPA path (leading/trailing slashes OK)."""
    stripped = path.strip("/")
    return SITE_ORIGIN + ("/" + stripped if stripped else "/")


def _set_tag_content(shell: str, selector: str, attr_val: str, content: str) -> str:
    """Replace the content="..." of the one <meta {selector}="{attr_val}" ...> tag.

    Matches the managed single-line form in index.html (attribute then
    content). Only the inner text is swapped, so the tag's structure survives.
    No match (tag absent or multi-line) leaves the shell unchanged.
    """
    pattern = re.compile(
        r'(<meta ' + selector + r'="' + re.escape(attr_val) + r'" content=")[^"]*(")'
    )
    return pattern.sub(
        lambda m: m.group(1) + html.escape(content, quote=True) + m.group(2),
        shell,
        count=1,
    )


# RC1-828: markdown copies of the pages (/work.md, ...), written into dist/ by
# scripts/build_markdown.ts with a route map beside them. Missing in dev and
# tests (no build), which just means no alternate links.
mimetypes.add_type("text/markdown", ".md")
MARKDOWN_ROUTES_FILE = BASE_DIR / "dist" / "markdown-routes.json"


def _load_markdown_routes() -> dict[str, str]:
    try:
        return json.loads(MARKDOWN_ROUTES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


MARKDOWN_ROUTES = _load_markdown_routes()


def _markdown_path_for(path: str) -> str | None:
    """The markdown copy of an HTML route, or None (/work/ -> /work.md)."""
    stripped = path.strip("/")
    return MARKDOWN_ROUTES.get("/" + stripped if stripped else "/")


def _inject_route_meta(shell: str, path: str) -> str:
    """Return the SPA shell with social tags rewritten for `path` (RC1-512).

    og:url and canonical always track the requested route (a no-op on "/").
    A route in ROUTE_META also gets its <title>, description, and the
    og:/twitter: title+description overridden; unknown routes keep the
    homepage card. The og:image and twitter:card are intentionally untouched.
    """
    url = _route_url(path)
    shell = _set_tag_content(shell, "property", "og:url", url)
    shell = re.sub(
        r'(<link rel="canonical" href=")[^"]*(")',
        lambda m: m.group(1) + html.escape(url, quote=True) + m.group(2),
        shell,
        count=1,
    )
    md_path = _markdown_path_for(path)
    if md_path:
        # RC1-828: point agents at this route's markdown copy.
        alternate = (
            '<link rel="alternate" type="text/markdown" href="'
            + html.escape(SITE_ORIGIN + md_path, quote=True)
            + '" />'
        )
        shell = re.sub(
            r'(<link rel="canonical" href="[^"]*" />)',
            lambda m: m.group(1) + "\n    " + alternate,
            shell,
            count=1,
        )

    meta = ROUTE_META.get("/" + path.strip("/") if path.strip("/") else "/")
    if not meta:
        return shell

    if "title" in meta:
        # [^<]* (not .*?) keeps this linear: title text never contains a raw
        # "<", so the class is unambiguous and can't backtrack across tags —
        # a lazy ".*?" here is a polynomial-ReDoS on crafted input (CodeQL
        # py/polynomial-redos).
        shell = re.sub(
            r"(<title>)[^<]*(</title>)",
            lambda m: m.group(1) + html.escape(meta["title"]) + m.group(2),
            shell,
            count=1,
        )
    if "description" in meta:
        shell = _set_tag_content(shell, "name", "description", meta["description"])
    for key in ("og:title", "og:description"):
        if key in meta:
            shell = _set_tag_content(shell, "property", key, meta[key])
    for key in ("twitter:title", "twitter:description"):
        if key in meta:
            shell = _set_tag_content(shell, "name", key, meta[key])
    return shell


# RC1-830: resume files under /docs/ are tracked like /api/download/<fmt>
# (log, alert rules, Link header). Other docs files are logged as page views.
TRACKED_DOC_FORMATS = {f"docs/{name}": fmt for fmt, name in VALID_FORMATS.items()}
# An unknown path with one of these shapes is a probe for a machine-readable
# resource; it gets a real 404, not the SPA shell with a 200.
MACHINE_SUFFIXES = (".json", ".xml", ".txt", ".md", ".yaml", ".yml", ".pdf", ".docx")


def _is_machine_path(path: str) -> bool:
    stripped = path.strip("/").lower()
    return stripped.startswith(".well-known/") or stripped.endswith(MACHINE_SUFFIXES)


# RC1-827: files only agents read. No JS beacon runs on them, so every client
# is logged server-side (RC1-823 started this for llms.txt).
# RC1-831: robots.txt and sitemap.xml too: crawlers and monitors read them.
SERVER_LOGGED_FILES = ("llms.txt", "llms-full.txt", "robots.txt", "sitemap.xml")


def _log_server_page_view(path: str, response: Response) -> None:
    """Write a page_views row while serving the request (source='server'),
    with the method, status, and conditional headers (RC1-831)."""
    user_agent = request.headers.get("User-Agent", "")
    referrer = request.headers.get("Referer", "")
    _db_execute(
        "INSERT INTO page_views (path, ip_address, user_agent, referrer, src, "
        "source, visitor_class, method, status, if_none_match, if_modified_since, "
        "agent_kind, agent_name) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        [
            path,
            request.remote_addr or "unknown",
            user_agent,
            referrer,
            (request.args.get("src") or "").strip()[:120] or _referrer_src_tag(referrer) or None,
            "server",
            visitor_intel.classify(user_agent),
            request.method,
            response.status_code,
            (request.headers.get("If-None-Match") or "")[:MAX_HEADER_LOG_CHARS] or None,
            (request.headers.get("If-Modified-Since") or "")[:MAX_HEADER_LOG_CHARS] or None,
            visitor_intel.agent_kind(user_agent),
            visitor_intel.agent_name(user_agent),
        ],
    )


def _log_spa_request(path: str, asset: str | None, response: Response) -> None:
    """RC1-827: decide whether serving `path` writes a server-side row.

    - llms.txt, llms-full.txt and .md page copies: every client (no beacon).
    - Other static assets (js, css, images): never.
    - HTML pages: only crawlers and agents. Human browsers are already
      counted by the JS beacon, so logging them here would double count.
    Best-effort: _db_execute never raises into the response.
    """
    if asset is not None:
        if asset in SERVER_LOGGED_FILES or asset.endswith(".md") or asset.startswith("docs/"):
            _log_server_page_view("/" + asset, response)
        return
    if visitor_intel.classify(request.headers.get("User-Agent", "")) != visitor_intel.VISITOR_HUMAN:
        _log_server_page_view("/" + path.strip("/"), response)


def _spa_response(path: str) -> Response:
    """The production catch-all: tracked resume files, static assets, a real
    404 for machine-readable probes (RC1-830), else the SPA shell."""
    tracked = TRACKED_DOC_FORMATS.get(path.strip("/"))
    if tracked:
        return download(tracked)
    dist = str(BASE_DIR / "dist")
    asset = _static_asset(dist, path)
    if asset:
        response = send_from_directory(dist, asset)
    elif _is_machine_path(path):
        response = Response("Not found\n", status=404, mimetype="text/plain")
    else:
        # Deep link into the SPA: serve the shell with a route-specific social
        # card so scrapers get the right preview (RC1-512).
        shell = (BASE_DIR / "dist" / "index.html").read_text(encoding="utf-8")
        response = Response(_inject_route_meta(shell, path), mimetype="text/html")
    # Logged after the response exists so the row records its status (RC1-831).
    _log_spa_request(path, asset, response)
    return response


if IS_PRODUCTION:

    @app.route("/ui-testbed")
    @requires_testbed_auth
    def ui_testbed():
        # Isolated redesign preview. Static rule wins over the catch-all below,
        # so the live site at "/" is never affected.
        return send_from_directory(str(BASE_DIR / "dist"), "ui-testbed.html")

    @app.route("/")
    @app.route("/<path:path>")
    def serve_spa(path=""):
        return _spa_response(path)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 3001))
    app.run(host="0.0.0.0", port=port, debug=not IS_PRODUCTION)
