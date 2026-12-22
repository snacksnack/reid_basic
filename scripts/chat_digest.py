#!/usr/bin/env python3
"""Query last 24 hours of site activity and email a digest.

RC1-684: the digest now answers who visited and from where. Every event is
classified bot/human by its own user agent (an IP can appear on both sides of
the split), unique IPs are enriched with org and geography (cached in
ip_enrichment; looked up only here, never in the request path), human
visitors get a per-visit narrative with return-visit flags and ?src= tags,
and bots get their own section. Subject counts are humans only. A crawler-owned
org (Meta, OpenAI, ...) on a browser-looking visitor annotates the line as
suspected automation; it never hides the visitor.

RC1-846: a human-classed visitor that reads several machine files within a
minute, or comes from a cloud server's hostname, is labeled "likely automated"
with the reason, and the human view and download counts say how many are.

Caveat: narratives and return flags identify an IP, not necessarily one
person; a shared or corporate network can blend several people into one block.

Usage (local):
    python scripts/chat_digest.py [--dry-run]

--dry-run prints the digest instead of emailing it, but still performs the
external enrichment lookups and commits their cache writes.

Usage (Heroku Scheduler):
    python scripts/chat_digest.py
"""

import json
import os
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

try:
    from scripts.emailer import send_notification_email
except ModuleNotFoundError:
    from emailer import send_notification_email

try:
    import visitor_intel as vi
except ModuleNotFoundError:
    # Run as `python scripts/chat_digest.py`: the repo root is not on sys.path.
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import visitor_intel as vi

load_dotenv()

DATABASE_URL = os.environ.get("DATABASE_URL")
RULE = "-" * 40
# RC1-853: timestamps are stored in UTC and shown in Reid's time zone.
EASTERN = ZoneInfo("America/New_York")
# A metro-only match is meaningful while the application is fresh (RC1-687);
# a src-tag match is specific enough to report at any age in the 90-day window.
METRO_MATCH_MAX_DAYS = 21
MAX_CORRELATIONS_PER_VISITOR = 3


def _time(dt: datetime) -> str:
    return dt.astimezone(EASTERN).strftime("%I:%M:%S %p")


# RC1-832: AGENTS section subgroups, in order.
AGENT_GROUPS = (
    (vi.AGENT_KIND_SOURCING, "Sourcing monitors (self-reported names)"),
    (vi.AGENT_KIND_ASSISTANT, "AI assistants fetching for a person"),
    (vi.AGENT_KIND_OTHER, "Other agents"),
)

# The checks section lists at most this many lines; the rest are counted.
MAX_CHECK_LINES = 40
# RC1-852: our own /api/ask tests send this user agent, so the digest counts
# them instead of showing them as agent questions.
ASK_TEST_AGENT_PREFIX = "hihelloreid-test/"
MAX_ROLE_CHARS_SHOWN = 500


def _visitor_ips(view_rows: list[dict], download_rows: list[dict]) -> dict[str, dict]:
    """Group the night's events by IP: views, downloads, first user agent."""
    visitors: dict[str, dict] = {}
    for row in view_rows:
        v = visitors.setdefault(row["ip_address"], {"views": [], "downloads": [], "ua": ""})
        v["views"].append(row)
        v["ua"] = v["ua"] or (row.get("user_agent") or "")
    for row in download_rows:
        v = visitors.setdefault(row["ip_address"], {"views": [], "downloads": [], "ua": ""})
        v["downloads"].append(row)
        v["ua"] = v["ua"] or (row.get("user_agent") or "")
    return visitors


def _split(total: int, automated: int) -> str:
    """" (24 likely automated, 6 other)", or "" when none are (RC1-846)."""
    return f" ({automated} likely automated, {total - automated} other)" if automated else ""


def _lookup_order(
    chat_rows: list[dict], visit_rows: list[dict], check_rows: list[dict]
) -> list[str]:
    """The night's IPs, people first: lookups are capped per run, and a busy
    crawler night must not use them up before a recruiter's IP is reached."""
    rank = {vi.VISITOR_HUMAN: 0, vi.VISITOR_AGENT: 1, vi.VISITOR_CRAWLER: 2}
    best = {r["ip_address"]: 0 for r in chat_rows}
    for r in [*visit_rows, *check_rows]:
        ip, r_rank = r["ip_address"], rank[vi.classify(r.get("user_agent"))]
        best[ip] = min(best.get(ip, r_rank), r_rank)
    return sorted(best, key=lambda ip: (best[ip], ip))


def _return_flag(hist: dict | None) -> str:
    if not hist or not hist.get("prior_days"):
        return ""
    days = hist["prior_days"]
    first = hist["first_seen"].astimezone(EASTERN).strftime("%b %d")
    noun = "day" if days == 1 else "days"
    return f"returning: seen {days} prior {noun}, first {first}"


def _days_ago(as_of: date, applied_on: date) -> str:
    days = (as_of - applied_on).days
    return "today" if days == 0 else f"{days} day{'s' if days != 1 else ''} ago"


def _correlations(src_tags, info: dict | None, applications, as_of: date | None) -> list[str]:
    """Visitor-to-application correlations (RC1-687): a src-tag match, or a
    metro match on an application within METRO_MATCH_MAX_DAYS. Labeled as
    correlation because an IP's geography suggests a person, never proves one."""
    if not applications or as_of is None:
        return []
    city = vi.normalize_metro((info or {}).get("city"))
    visitor_tags = {t.lower() for t in src_tags}
    found = []
    for app in applications:
        applied_on = app.get("applied_on")
        days = (as_of - applied_on).days if applied_on else None
        src_hit = bool(app.get("src_tag")) and app["src_tag"] in visitor_tags
        metros = (app.get("metros") or "").split(",")
        metro_hit = (
            bool(city)
            and city in metros
            and days is not None
            and 0 <= days <= METRO_MATCH_MAX_DAYS
        )
        if not (src_hit or metro_hit):
            continue
        why = "src tag" if src_hit else f"visitor metro '{city}'"
        when = _days_ago(as_of, applied_on) if days is not None else "date unknown"
        found.append(
            (
                days if days is not None else 10**6,
                f"correlation (not identification): applied to {app['company']} "
                f"{when} ({why})",
            )
        )
    found.sort(key=lambda pair: pair[0])
    return [line for _, line in found[:MAX_CORRELATIONS_PER_VISITOR]]


def _ask_kind(row: dict, self_ips: frozenset[str]) -> str:
    """The summary bucket of an /api/ask request; "" for an original question."""
    agent = (row.get("user_agent") or "").lower()
    if row["ip_address"] in self_ips or agent.startswith(ASK_TEST_AGENT_PREFIX):
        return "our own tests"
    if row.get("method") == "HEAD":
        return "HEAD checks"
    if row.get("saved"):
        return "followed our example links"
    if not row.get("question") and not row.get("role_text"):
        return "blank"
    return ""


def _ask_section(
    ask_rows: list[dict], enrichment: dict[str, dict], self_ips: frozenset[str]
) -> str:
    """RC1-852: each original /api/ask question with its answer in full; every
    other request is only counted, so a real question stands out."""
    text = f"AGENT ASK API ({len(ask_rows)})\n" + RULE + "\n"
    folded: Counter[str] = Counter()
    original: list[dict] = []
    for row in ask_rows:
        kind = _ask_kind(row, self_ips)
        if kind:
            folded[kind] += 1
        else:
            original.append(row)

    text += f"  Original questions: {len(original)}\n"
    if folded:
        counts = ", ".join(f"{n} {kind}" for kind, n in folded.most_common())
        text += f"  Not shown: {counts}\n"
    text += "\n"

    for row in original:
        where = vi.location_line(enrichment.get(row["ip_address"]))
        text += f"{_time(row['created_at'])} - {row['ip_address']}"
        text += (f" - {where}" if where else "") + f" - {row['status']}\n"
        text += f"Agent: {(row.get('user_agent') or 'no user agent')[:150]}\n"
        role = row.get("role_text")
        if role:
            cut = "..." if len(role) > MAX_ROLE_CHARS_SHOWN else ""
            asked = f"Role fit ({len(role)} chars): {role[:MAX_ROLE_CHARS_SHOWN]}{cut}"
        else:
            asked = row["question"]
        if row.get("answer"):
            answer = row["answer"]
        elif row["status"] == 200:
            answer = "(answer not recorded)"
        else:
            answer = f"(no answer: status {row['status']})"
        text += f"  [USER] {asked}\n\n  [BOT] {answer}\n\n"
    return text


def build_digest(
    view_rows: list[dict],
    download_rows: list[dict],
    contact_rows: list[dict],
    chat_rows: list[dict],
    enrichment: dict[str, dict],
    history: dict[str, dict],
    today: str,
    self_ips: frozenset[str] = frozenset(),
    match_rows: list[dict] | None = None,
    applications: list[dict] | None = None,
    as_of: date | None = None,
    ask_rows: list[dict] | None = None,
    check_rows: list[dict] | None = None,
    hostnames: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Pure formatter: rows in, (subject, body) out. No IO.

    RC1-685: events from self_ips (the owner's own IPs, SELF_IPS env) are
    excluded from counts and narratives and reported as one summary line;
    chat sessions from a self IP are labeled, not hidden."""
    self_view_count = sum(1 for r in view_rows if r["ip_address"] in self_ips)
    self_download_count = sum(1 for r in download_rows if r["ip_address"] in self_ips)
    if self_ips:
        view_rows = [r for r in view_rows if r["ip_address"] not in self_ips]
        download_rows = [r for r in download_rows if r["ip_address"] not in self_ips]
    # Per-event classification: each view/download is judged by its own user
    # agent, so an IP that sends both browser and crawler traffic lands in
    # both halves instead of inheriting whichever event came first.
    # RC1-826: three classes. Agents (AI fetchers acting for a person,
    # sourcing monitors) get their own section instead of hiding in bots.
    def _of(rows: list[dict], cls: str) -> list[dict]:
        return [r for r in rows if vi.classify(r.get("user_agent")) == cls]

    human_views = _of(view_rows, vi.VISITOR_HUMAN)
    human_downloads = _of(download_rows, vi.VISITOR_HUMAN)
    agent_view_rows = _of(view_rows, vi.VISITOR_AGENT)
    agent_download_rows = _of(download_rows, vi.VISITOR_AGENT)
    bot_view_rows = _of(view_rows, vi.VISITOR_CRAWLER)
    bot_download_rows = _of(download_rows, vi.VISITOR_CRAWLER)
    bot_views = len(bot_view_rows)
    bot_downloads = len(bot_download_rows)

    humans = _visitor_ips(human_views, human_downloads)
    agents = _visitor_ips(agent_view_rows, agent_download_rows)
    bots = _visitor_ips(bot_view_rows, bot_download_rows)
    for group in (humans, agents, bots):
        for ip, v in group.items():
            info = enrichment.get(ip)
            v["info"] = info
            v["where"] = vi.location_line(info) or "location unknown"
    automated = {
        ip: reasons
        for ip, v in humans.items()
        if (reasons := vi.automation_reasons(v["views"], (hostnames or {}).get(ip)))
    }
    automated_views = sum(1 for r in human_views if r["ip_address"] in automated)
    automated_downloads = sum(1 for r in human_downloads if r["ip_address"] in automated)

    text = f"Resume Site Digest - {today}\nAll times are Eastern.\n"
    text += "=" * 60 + "\n\n"

    if human_views:
        paths: dict[str, int] = defaultdict(int)
        referrers: dict[str, int] = defaultdict(int)
        src_tags: dict[str, int] = defaultdict(int)
        for r in human_views:
            paths[r["path"] or "/"] += 1
            referrers[r["referrer"] or "Direct"] += 1
            if r.get("src"):
                src_tags[r["src"]] += 1
        viewers = {r["ip_address"] for r in human_views}
        n = len(viewers)
        suffix = "" if n == 1 else "s"
        text += f"PAGE VIEWS: {len(human_views)} views, {n} unique visitor{suffix} (humans)\n"
        text += RULE + "\n"
        if automated_views:
            text += f"  Views: {len(human_views)}{_split(len(human_views), automated_views)}\n"
            text += f"  Visitors: {n}{_split(n, len(viewers & automated.keys()))}\n"
        text += "  By page:\n"
        for path, count in sorted(paths.items(), key=lambda x: -x[1]):
            text += f"    {path} - {count}\n"
        text += "  By source:\n"
        for ref, count in sorted(referrers.items(), key=lambda x: -x[1]):
            text += f"    {ref} - {count}\n"
        if src_tags:
            text += "  By src tag:\n"
            for tag, count in sorted(src_tags.items(), key=lambda x: -x[1]):
                text += f"    {tag} - {count}\n"
        text += "\n"

    if humans:
        text += f"VISITORS ({len(humans)}, by IP)\n"
        text += RULE + "\n"
        ordered = sorted(
            humans.items(),
            key=lambda kv: min(
                [r["created_at"] for r in kv[1]["views"]]
                + [r["created_at"] for r in kv[1]["downloads"]]
            ),
        )
        for ip, v in ordered:
            headline = [ip, v["where"], vi.device_type(v["ua"])]
            if ip in automated:
                headline.append(f"likely automated ({'; '.join(automated[ip])})")
            if vi.is_crawler_org((v["info"] or {}).get("org")):
                headline.append("suspected automation (crawler org)")
            flag = _return_flag(history.get(ip))
            if flag:
                headline.append(flag)
            tags = sorted(
                {r["src"] for r in v["views"] + v["downloads"] if r.get("src")}
            )
            if tags:
                headline.append("src: " + ", ".join(tags))
            text += "* " + " - ".join(headline) + "\n"
            for line in _correlations(tags, v["info"], applications, as_of):
                text += f"    {line}\n"
            events = [(r["created_at"], r["path"] or "/") for r in v["views"]]
            events += [
                (r["created_at"], f"{r['format'].upper()} download") for r in v["downloads"]
            ]
            for when, what in sorted(events):
                text += f"    {_time(when)}  {what}\n"
            text += "\n"

    if human_downloads:
        text += f"DOWNLOADS ({len(human_downloads)})"
        text += f"{_split(len(human_downloads), automated_downloads)}\n"
        text += RULE + "\n"
        for dl in human_downloads:
            where = humans[dl["ip_address"]]["where"]
            text += (
                f"  {dl['format'].upper()} - {_time(dl['created_at'])} - "
                f"IP: {dl['ip_address']} - {where}"
                + (f" - src: {dl['src']}" if dl.get("src") else "")
                + (" - likely automated" if dl["ip_address"] in automated else "")
                + "\n"
            )
        text += "\n"

    if agents:
        agent_hits = len(agent_view_rows) + len(agent_download_rows)
        text += f"AGENTS ({len(agents)} IPs, {agent_hits} hits)\n"
        text += RULE + "\n"
        # RC1-832: grouped by kind, judged by the IP's first user agent.
        # Names are self-reported by the user agent, never verified.
        for kind, heading in AGENT_GROUPS:
            ips = sorted(ip for ip, v in agents.items() if (vi.agent_kind(v["ua"]) or vi.AGENT_KIND_OTHER) == kind)
            if not ips:
                continue
            text += f"  {heading} ({len(ips)})\n"
            for ip in ips:
                v = agents[ip]
                name = vi.agent_name(v["ua"]) or "unnamed"
                ua = (v["ua"] or "no user agent")[:90]
                text += f"* {name} - {ip} - {v['where']} - {ua}\n"
                events = [(r["created_at"], r["path"] or "/") for r in v["views"]]
                events += [
                    (r["created_at"], f"{r['format'].upper()} download") for r in v["downloads"]
                ]
                for when, what in sorted(events):
                    text += f"    {_time(when)}  {what}\n"
                text += "\n"

    check_rows = [r for r in (check_rows or []) if r["ip_address"] not in self_ips]
    if check_rows:
        # RC1-831: what a change monitor's polling looks like. HEAD = it read
        # headers only; 304 = its validator still matched, no body sent.
        text += f"MONITORING CHECKS ({len(check_rows)}: HEAD requests and 304 not-modified)\n"
        text += RULE + "\n"
        for c in check_rows[:MAX_CHECK_LINES]:
            resource = c["resource"].upper() if c["kind"] == "download" else c["resource"]
            validator = c.get("if_none_match") or c.get("if_modified_since") or ""
            where = vi.location_line(enrichment.get(c["ip_address"])) or "location unknown"
            text += (
                f"  {_time(c['created_at'])} - {c['ip_address']} - {where} - {resource} - "
                f"{c['method']} {c['status']}"
                + (f" (validator {validator[:40]})" if validator else "")
                + f" - {vi.classify(c.get('user_agent'))} - {(c.get('user_agent') or 'no user agent')[:60]}\n"
            )
        if len(check_rows) > MAX_CHECK_LINES:
            text += f"  ... {len(check_rows) - MAX_CHECK_LINES} more\n"
        text += "\n"

    match_rows = match_rows or []
    nonself_matches = sum(1 for m in match_rows if m["ip_address"] not in self_ips)
    if match_rows:
        text += f"MATCH RUNS ({len(match_rows)})\n"
        text += RULE + "\n"
        for m in match_rows:
            args = m.get("tool_args") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except ValueError:
                    args = {}
            jd = " ".join((args.get("job_description") or "").split())
            guess = vi.guess_company(jd)
            headline = [
                _time(m["created_at"]),
                m["ip_address"] + (" (self)" if m["ip_address"] in self_ips else ""),
            ]
            where = vi.location_line(enrichment.get(m["ip_address"]))
            if where:
                headline.append(where)
            headline.append(f"company guess: {guess or 'none'}")
            text += "* " + " - ".join(headline) + "\n"
            if m.get("tool_result"):
                text += f"    {m['tool_result']}\n"
            if jd:
                text += f"    JD: {jd[:500]}{'...' if len(jd) > 500 else ''}\n"
            text += "\n"

    if self_view_count or self_download_count:
        text += (
            f"SELF TRAFFIC: {self_view_count} views, "
            f"{self_download_count} downloads (excluded from counts)\n\n"
        )

    if bots:
        text += f"BOT TRAFFIC ({len(bots)} IPs: {bot_views} views, {bot_downloads} downloads)\n"
        text += RULE + "\n"
        for ip in sorted(bots):
            v = bots[ip]
            counts = []
            if v["views"]:
                counts.append(f"{len(v['views'])} views")
            if v["downloads"]:
                formats = ", ".join(r["format"].upper() for r in v["downloads"])
                counts.append(f"{len(v['downloads'])} downloads ({formats})")
            ua = (v["ua"] or "no user agent")[:70]
            text += f"  {ip} - {v['where']} - {'; '.join(counts)} - {ua}\n"
        text += "\n"

    if ask_rows:
        text += _ask_section(ask_rows, enrichment, self_ips)

    if contact_rows:
        text += f"CONTACT SUBMISSIONS ({len(contact_rows)})\n"
        text += RULE + "\n\n"
        for c in contact_rows:
            text += f"  From: {c['name']} <{c['email']}>\n"
            text += f"  IP: {c['ip_address']}\n"
            text += f"  Time: {_time(c['created_at'])}\n"
            text += f"  Message: {c['message']}\n\n"

    sessions: dict[str, dict] = {}
    for row in chat_rows:
        sid = row["session_id"]
        if sid not in sessions:
            sessions[sid] = {"ip": row["ip_address"], "messages": []}
        sessions[sid]["messages"].append(row)

    if sessions:
        text += f"CHAT CONVERSATIONS ({len(sessions)})\n"
        text += RULE + "\n\n"
        for sid, session in sessions.items():
            started = _time(session["messages"][0]["created_at"])
            where = vi.location_line(enrichment.get(session["ip"]))
            text += f"Session: {sid}\n"
            text += f"IP: {session['ip']}" + (f" - {where}" if where else "")
            text += (" (self)" if session["ip"] in self_ips else "") + "\n"
            text += f"Started: {started}\n"
            text += RULE + "\n"
            for msg in session["messages"]:
                label = "USER" if msg["role"] == "user" else "BOT"
                text += f"  [{label}] {msg['content']}\n\n"
            text += "\n"

    v_count = len(human_views)
    d_count = len(human_downloads)
    c_count = len(contact_rows)
    s_count = len(sessions)
    subject = (
        f"Resume Digest: {v_count} view{'s' if v_count != 1 else ''}"
        f"{_split(v_count, automated_views)}, "
        f"{d_count} download{'s' if d_count != 1 else ''}"
        f"{_split(d_count, automated_downloads)}, "
        f"{c_count} contact{'s' if c_count != 1 else ''}, "
        f"{s_count} chat{'s' if s_count != 1 else ''}"
    )
    if nonself_matches:
        subject += f", {nonself_matches} match{'es' if nonself_matches != 1 else ''}"
    subject += f" - {today}"
    if agents:
        subject += f" (+{len(agent_view_rows) + len(agent_download_rows)} agent hits)"
    if check_rows:
        subject += f" (+{len(check_rows)} monitor checks)"
    if bots:
        subject += f" (+{bot_views + bot_downloads} bot hits)"
    return subject, text


def run(dry_run: bool = False):
    if not DATABASE_URL:
        sys.exit("DATABASE_URL is required")

    conn = psycopg2.connect(DATABASE_URL, sslmode="require")

    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            "SELECT session_id, ip_address, role, content, created_at "
            "FROM chat_logs WHERE created_at >= NOW() - INTERVAL '24 hours' "
            "ORDER BY session_id, created_at"
        )
        chat_rows = cur.fetchall()

        cur.execute(
            "SELECT format, ip_address, user_agent, referrer, src, created_at "
            "FROM download_logs WHERE created_at >= NOW() - INTERVAL '24 hours' "
            # RC1-823: count only full downloads; 304 and HEAD checks stay in
            # the table for querying but are not downloads.
            "AND (method IS NULL OR method = 'GET') "
            "AND (status IS NULL OR status NOT IN (304, 404)) "
            "ORDER BY created_at"
        )
        download_rows = cur.fetchall()

        cur.execute(
            "SELECT ip_address, path, referrer, user_agent, src, created_at "
            "FROM page_views WHERE created_at >= NOW() - INTERVAL '24 hours' "
            # RC1-831: HEAD checks and 304s are monitoring, not views.
            "AND (method IS NULL OR method <> 'HEAD') AND (status IS NULL OR status <> 304) "
            "ORDER BY created_at"
        )
        view_rows = cur.fetchall()

        # RC1-831: change-monitor checks (HEAD, or a conditional GET answered
        # 304) on downloads and server-logged pages. Kept out of the counts
        # above, listed in their own section so a polling monitor is visible.
        cur.execute(
            "SELECT 'download' AS kind, format AS resource, ip_address, user_agent, method, "
            "status, if_none_match, if_modified_since, created_at FROM download_logs "
            "WHERE created_at >= NOW() - INTERVAL '24 hours' AND (method = 'HEAD' OR status = 304) "
            "UNION ALL "
            "SELECT 'page', path, ip_address, user_agent, method, status, if_none_match, "
            "if_modified_since, created_at FROM page_views "
            "WHERE created_at >= NOW() - INTERVAL '24 hours' AND (method = 'HEAD' OR status = 304) "
            "ORDER BY created_at"
        )
        check_rows = cur.fetchall()

        cur.execute(
            "SELECT name, email, message, ip_address, created_at "
            "FROM contact_submissions WHERE created_at >= NOW() - INTERVAL '24 hours' "
            "ORDER BY created_at"
        )
        contact_rows = cur.fetchall()

        cur.execute(
            "SELECT session_id, ip_address, tool_args, tool_result, created_at "
            "FROM tool_usage WHERE tool_name = 'render_fit_card' "
            "AND created_at >= NOW() - INTERVAL '24 hours' ORDER BY created_at"
        )
        match_rows = cur.fetchall()

        night_ips = _lookup_order(chat_rows, [*view_rows, *download_rows], check_rows)

        enrichment = {}
        try:
            enrichment = vi.enrich_ips(night_ips, cur)
            conn.commit()
        except Exception as e:
            conn.rollback()
            print(f"IP enrichment degraded ({e}); digest continues bare", file=sys.stderr)

        # RC1-846: visitors the user agent calls human, minus the owner's IPs.
        human_ips = {
            r["ip_address"]
            for r in [*view_rows, *download_rows]
            if vi.classify(r.get("user_agent")) == vi.VISITOR_HUMAN
        } - vi.self_ips()
        hostnames: dict[str, str] = {}
        try:
            hostnames = vi.resolve_hostnames(human_ips, cur)
            conn.commit()
        except Exception as e:
            conn.rollback()
            print(f"reverse DNS degraded ({e}); no hosting labels", file=sys.stderr)

        history: dict[str, dict] = {}
        if night_ips:
            cur.execute(
                "SELECT ip_address, COUNT(DISTINCT (created_at AT TIME ZONE %s)::date) AS prior_days, "
                "MIN(created_at) AS first_seen "
                "FROM page_views "
                "WHERE created_at < NOW() - INTERVAL '24 hours' AND ip_address = ANY(%s) "
                "GROUP BY ip_address",
                (EASTERN.key, night_ips),
            )
            history = {row["ip_address"]: row for row in cur.fetchall()}

        applications: list[dict] = []
        try:
            cur.execute(
                "SELECT role_id, company, role_title, metros, src_tag, applied_on "
                "FROM applications WHERE applied_on IS NULL "
                "OR applied_on >= CURRENT_DATE - INTERVAL '90 days'"
            )
            applications = cur.fetchall()
        except Exception as e:
            conn.rollback()
            print(f"applications unavailable ({e}); digest continues", file=sys.stderr)

        ask_rows: list[dict] = []
        try:
            cur.execute(
                "SELECT ip_address, user_agent, question, role_text, status, method, "
                "saved, answer, created_at "
                "FROM ask_logs WHERE created_at >= NOW() - INTERVAL '24 hours' "
                "ORDER BY created_at"
            )
            ask_rows = cur.fetchall()
        except Exception as e:
            conn.rollback()
            print(f"ask_logs unavailable ({e}); digest continues", file=sys.stderr)

    conn.close()

    if not any([chat_rows, download_rows, view_rows, contact_rows, match_rows, ask_rows, check_rows]):
        print("No activity in the last 24 hours - skipping email.")
        return

    now = datetime.now(EASTERN)
    today = now.strftime("%A, %B %d, %Y")
    subject, text = build_digest(
        view_rows, download_rows, contact_rows, chat_rows, enrichment, history, today,
        self_ips=vi.self_ips(), match_rows=match_rows,
        applications=applications, as_of=now.date(), ask_rows=ask_rows,
        check_rows=check_rows, hostnames=hostnames,
    )

    if dry_run:
        print(f"[dry-run] Subject: {subject}\n")
        print(text)
        return

    recipient = send_notification_email(
        subject=subject,
        body=text,
        from_name="Resume Chatbot",
    )
    print(f"Digest sent to {recipient} - {subject}")


if __name__ == "__main__":
    try:
        run(dry_run="--dry-run" in sys.argv[1:])
    except Exception as e:
        print(f"Digest failed: {e}", file=sys.stderr)
        sys.exit(1)
