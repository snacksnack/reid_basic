"""Visitor classification and IP enrichment for the nightly digest (RC1-684).

Pure classification helpers (bot vs. human, device type) plus a cached
IP -> org/geo lookup against ipapi.co over HTTPS. Lookups run only from the
digest script, never in the request path; failures degrade to the bare IP.

Classification is per event and user-agent based. The owning org never flips
an event to bot on its own (a recruiter on a corporate network must stay
visible); is_crawler_org() only marks a visitor as suspected automation, and
automation_reasons() (RC1-846) only labels one as likely automated.
"""

import ipaddress
import json
import logging
import os
import re
import socket
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor

# User-agent substrings that mark automated clients. Matched lowercase.
# "bot"/"crawl"/"spider" cover most named crawlers (Googlebot, bingbot,
# ClaudeBot, GPTBot, Amazonbot, Applebot, LinkedInBot, ...).
BOT_UA_SIGNATURES = (
    "bot",
    "crawl",
    "spider",
    "scrape",
    "slurp",
    "curl",
    "wget",
    "python",
    "httpx",
    "aiohttp",
    "go-http-client",
    "java/",
    "libwww",
    "okhttp",
    "scrapy",
    "phantomjs",
    "headlesschrome",
    "meta-externalagent",
    "facebookexternalhit",
    "bingpreview",
    "claude-web",
    "perplexity",
)

# RC1-826: agents. Checked BEFORE the crawler list, so "ChatGPT-User" or
# "Perplexity-User" is never filed as a crawler by the generic "bot" or
# "perplexity" match. RC1-832 splits them by kind:
# - sourcing: company-named talent/recruiting monitors (BasisLabsTalentMonitor);
# - assistant: user-triggered AI fetchers, a person just asked an assistant
#   about the site (ChatGPT-User, Claude-User, Perplexity-User, ...);
# - other: anything added through AGENT_UA_EXTRA.
# Env lists (comma-separated) add signatures without a deploy:
# SOURCING_UA_EXTRA for sourcing monitors, AGENT_UA_EXTRA for other agents.
# A name in a user agent is self-reported, never verified.
SOURCING_UA_SIGNATURES = (
    "talentmonitor",
    "talent monitor",
    "sourcing",
)
ASSISTANT_UA_SIGNATURES = (
    "chatgpt-user",
    "claude-user",
    "perplexity-user",
    "mistralai-user",
    "meta-externalfetcher",
)
AGENT_UA_SIGNATURES = SOURCING_UA_SIGNATURES + ASSISTANT_UA_SIGNATURES
# Generic "<Name>-User/<version>" product tokens used by AI fetchers.
_AGENT_UA_PATTERN = re.compile(r"\b[a-z0-9.]+-user/")
# Product tokens are parsed without a regex: a user agent is client input, and
# a findall over "name/version" shapes backtracks quadratically on long
# slash-free strings (CodeQL py/polynomial-redos). Split, then partition.
_UA_SEPARATORS = re.compile(r"[\s;()]+")
MAX_UA_PARSE_CHARS = 512


def _product_tokens(user_agent: str) -> list[str]:
    """"name/version" tokens in a user agent, in order. Linear time."""
    tokens = []
    for piece in _UA_SEPARATORS.split(user_agent[:MAX_UA_PARSE_CHARS]):
        name, sep, version = piece.partition("/")
        if sep and version and name[:1].isalpha():
            tokens.append(piece.rstrip(",;"))
    return tokens

AGENT_KIND_SOURCING = "sourcing"
AGENT_KIND_ASSISTANT = "assistant"
AGENT_KIND_OTHER = "other"
AGENT_KIND_LABELS = {
    AGENT_KIND_SOURCING: "sourcing monitor",
    AGENT_KIND_ASSISTANT: "AI assistant",
    AGENT_KIND_OTHER: "agent",
}

VISITOR_HUMAN = "human"
VISITOR_CRAWLER = "crawler"
VISITOR_AGENT = "agent"

# Owning orgs that run crawl infrastructure. A browser-looking event from one
# of these is SUSPECTED automation, never proof: these orgs are also
# employers, and a recruiter on their corporate network must not be hidden
# from human traffic (the Google/Microsoft concern applies to every org here).
CRAWLER_ORG_SIGNATURES = (
    "meta platforms",
    "facebook",
    "openai",
    "anthropic",
    "perplexity",
    "bytedance",
    "semrush",
    "ahrefs",
    "dataforseo",
    "censys",
    "shodan",
    "internet archive",
)

# ipapi.co: HTTPS without a key. The free tier allows 1,000 lookups/day; the
# cache means a normal night needs a handful. The cap is a guard against a
# backfill-sized night.
IP_API_URL = "https://ipapi.co/{ip}/json/"
LOOKUP_TIMEOUT_SECONDS = 5.0
MAX_LOOKUPS_PER_RUN = 40
# ipapi.co throttles bursts (observed HTTP 429 at ~7 back-to-back requests),
# so consecutive lookups are paced. Worst case adds under a minute to the
# nightly job.
LOOKUP_PAUSE_SECONDS = 1.5


def _env_signatures(name: str) -> tuple[str, ...]:
    return tuple(
        s.strip().lower() for s in os.environ.get(name, "").split(",") if s.strip()
    )


def _sourcing_signatures() -> tuple[str, ...]:
    return SOURCING_UA_SIGNATURES + _env_signatures("SOURCING_UA_EXTRA")


def _agent_signatures() -> tuple[str, ...]:
    return (
        _sourcing_signatures()
        + ASSISTANT_UA_SIGNATURES
        + _env_signatures("AGENT_UA_EXTRA")
    )


def classify(user_agent: str | None) -> str:
    """RC1-826: one event's visitor class from its user agent: human,
    crawler, or agent. Agent signatures win over crawler ones; an empty user
    agent is a crawler."""
    ua = (user_agent or "").strip().lower()
    if not ua:
        return VISITOR_CRAWLER
    if any(sig in ua for sig in _agent_signatures()) or _AGENT_UA_PATTERN.search(ua):
        return VISITOR_AGENT
    if any(sig in ua for sig in BOT_UA_SIGNATURES):
        return VISITOR_CRAWLER
    return VISITOR_HUMAN


def is_bot(user_agent: str | None) -> bool:
    """True when this event's user agent marks a crawler. Agents are not
    bots here: they alert and get their own digest section (RC1-826)."""
    return classify(user_agent) == VISITOR_CRAWLER


def is_agent(user_agent: str | None) -> bool:
    return classify(user_agent) == VISITOR_AGENT


def agent_kind(user_agent: str | None) -> str | None:
    """RC1-832: sourcing, assistant, or other for an agent; None otherwise.
    Sourcing wins: a talent monitor named "...-User/1.0" is still sourcing."""
    if classify(user_agent) != VISITOR_AGENT:
        return None
    ua = (user_agent or "").lower()
    if any(sig in ua for sig in _sourcing_signatures()):
        return AGENT_KIND_SOURCING
    if any(sig in ua for sig in ASSISTANT_UA_SIGNATURES) or _AGENT_UA_PATTERN.search(ua):
        return AGENT_KIND_ASSISTANT
    return AGENT_KIND_OTHER


def agent_label(user_agent: str | None) -> str | None:
    kind = agent_kind(user_agent)
    return AGENT_KIND_LABELS[kind] if kind else None


def agent_name(user_agent: str | None) -> str | None:
    """RC1-832: the agent's self-reported product token ("ChatGPT-User/1.0"):
    the token carrying an agent signature, else the first non-Mozilla one.
    None for non-agents. Self-reported: any client can send any name."""
    if classify(user_agent) != VISITOR_AGENT:
        return None
    tokens = _product_tokens(user_agent or "")
    signatures = _agent_signatures()
    for token in tokens:
        low = token.lower()
        if any(sig.replace(" ", "") in low for sig in signatures) or _AGENT_UA_PATTERN.search(low + " "):
            return token[:120]
    others = [t for t in tokens if not t.lower().startswith("mozilla/")]
    return others[0][:120] if others else None


def is_crawler_org(org: str | None) -> bool:
    """True when the owning org runs crawl infrastructure: a suspicion
    signal for annotation, never grounds to exclude a visitor."""
    return bool(org) and any(sig in org.lower() for sig in CRAWLER_ORG_SIGNATURES)


def self_ips() -> frozenset[str]:
    """The site owner's IPs (SELF_IPS env, comma-separated). Self traffic is
    excluded from digest visitor counts and never triggers alerts (RC1-685)."""
    return frozenset(
        s.strip() for s in os.environ.get("SELF_IPS", "").split(",") if s.strip()
    )


def device_type(user_agent: str | None) -> str:
    ua = (user_agent or "").lower()
    if not ua:
        return "unknown"
    if "ipad" in ua or "tablet" in ua:
        return "tablet"
    if "mobi" in ua or "iphone" in ua or "android" in ua:
        return "mobile"
    return "desktop"


def _is_lookupable(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_global
    except ValueError:
        return False


def fetch_ip_info(ip: str) -> dict | None:
    """One ipapi.co lookup over HTTPS. Returns {org, city, region, country}
    or None."""
    req = urllib.request.Request(
        IP_API_URL.format(ip=ip),
        headers={"User-Agent": "resume-site-digest/1.0"},
    )
    try:
        with urllib.request.urlopen(req, timeout=LOOKUP_TIMEOUT_SECONDS) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        logging.error("IP lookup failed for %s: %s", ip, e)
        return None
    if data.get("error"):
        logging.error("IP lookup refused for %s: %s", ip, data.get("reason"))
        return None
    return {
        "org": data.get("org") or "",
        "city": data.get("city") or "",
        "region": data.get("region") or "",
        "country": data.get("country_name") or "",
    }


def enrich_ips(ips, cur, fetch=fetch_ip_info, pause=time.sleep) -> dict:
    """Map each IP to cached {org, city, region, country}, looking up and
    caching the ones not seen before. Lookup failures are not cached (so they
    retry another night) and the IP simply has no entry in the result. IPs are
    looked up in the order given, so the caller decides who gets the capped
    lookups on a busy night."""
    wanted = [ip for ip in dict.fromkeys(ips) if ip and _is_lookupable(ip)]
    if not wanted:
        return {}

    cur.execute(
        "SELECT ip, org, city, region, country FROM ip_enrichment WHERE ip = ANY(%s)",
        (wanted,),
    )
    found = {
        row["ip"]: {k: row[k] or "" for k in ("org", "city", "region", "country")}
        for row in cur.fetchall()
    }

    lookups = 0
    for ip in wanted:
        if ip in found:
            continue
        if lookups >= MAX_LOOKUPS_PER_RUN:
            logging.error("IP lookup cap (%d) reached; rest stay bare", MAX_LOOKUPS_PER_RUN)
            break
        if lookups:
            pause(LOOKUP_PAUSE_SECONDS)
        lookups += 1
        info = fetch(ip)
        if info is None:
            continue
        found[ip] = info
        cur.execute(
            "INSERT INTO ip_enrichment (ip, org, city, region, country) "
            "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (ip) DO NOTHING",
            (ip, info["org"], info["city"], info["region"], info["country"]),
        )
    return found


# RC1-846: a crawler that claims to be Chrome classifies as human. Two signals
# label it "likely automated" in the digest: reading several files only software
# reads, and a cloud server's hostname. The IP lookup's org is not one of them:
# it says "Google LLC" for a Google Cloud server and a Google office alike.
MACHINE_FILES = frozenset(
    ("/robots.txt", "/sitemap.xml", "/llms.txt", "/llms-full.txt", "/openapi.json")
)
MACHINE_FILE_WINDOW_SECONDS = 60
CLOUD_HOST_SUFFIXES = (
    ".bc.googleusercontent.com",
    ".compute.amazonaws.com",
    ".compute-1.amazonaws.com",
    ".cloudapp.azure.com",
    ".your-server.de",  # Hetzner
    ".scw.cloud",  # Scaleway
)
# Googlebot renders pages with a phone user agent that does not name itself.
# Google's offices do not use this domain.
SEARCH_CRAWLER_HOST_SUFFIX = ".googlebot.com"
REVERSE_DNS_WORKERS = 8
# h_errno values meaning "this address has no name", as opposed to a resolver
# that did not answer: HOST_NOT_FOUND and NO_DATA.
_NO_HOSTNAME_ERRNOS = (1, 4)


def reverse_dns(ip: str) -> str | None:
    """The IP's hostname, "" when it has none, None when the lookup failed."""
    try:
        return socket.gethostbyaddr(ip)[0].lower()
    except socket.herror as e:
        return "" if e.errno in _NO_HOSTNAME_ERRNOS else None
    except OSError as e:
        logging.error("Reverse DNS failed for %s: %s", ip, e)
        return None


def resolve_hostnames(ips, cur, lookup=reverse_dns) -> dict[str, str]:
    """Map each IP to its hostname, cached on its ip_enrichment row. Digest
    job only, never while serving a request. Run after enrich_ips: an IP with
    no row there yet is looked up again the next night. A failed lookup is
    neither cached nor returned."""
    wanted = sorted({ip for ip in ips if ip and _is_lookupable(ip)})
    if not wanted:
        return {}
    cur.execute(
        "SELECT ip, hostname FROM ip_enrichment WHERE ip = ANY(%s) AND hostname IS NOT NULL",
        (wanted,),
    )
    found = {row["ip"]: row["hostname"] for row in cur.fetchall()}
    missing = [ip for ip in wanted if ip not in found]
    with ThreadPoolExecutor(REVERSE_DNS_WORKERS) as pool:
        looked_up = dict(zip(missing, pool.map(lookup, missing)))
    for ip, hostname in looked_up.items():
        if hostname is None:
            continue
        found[ip] = hostname
        cur.execute("UPDATE ip_enrichment SET hostname = %s WHERE ip = %s", (hostname, ip))
    return found


def _machine_file_burst(views: list[dict]) -> int:
    """The most distinct machine files requested within any one minute."""
    hits = sorted((v["created_at"], v["path"]) for v in views if v["path"] in MACHINE_FILES)
    return max(
        (
            len({
                path for when, path in hits[i:]
                if (when - start).total_seconds() <= MACHINE_FILE_WINDOW_SECONDS
            })
            for i, (start, _) in enumerate(hits)
        ),
        default=0,
    )


def automation_reasons(views: list[dict], hostname: str | None) -> list[str]:
    """RC1-846: why a visitor whose user agent says human is likely automated;
    empty when nothing suggests it. For labeling only, never for hiding a
    visitor, suppressing an alert, or changing the stored visitor_class."""
    reasons = []
    burst = _machine_file_burst(views)
    if burst >= 2:
        reasons.append(f"read {burst} machine files within a minute")
    if hostname and hostname.endswith(CLOUD_HOST_SUFFIXES):
        reasons.append(f"cloud server {hostname}")
    elif hostname and hostname.endswith(SEARCH_CRAWLER_HOST_SUFFIX):
        reasons.append(f"search crawler {hostname}")
    return reasons


# Metro aliases so a visitor's enriched city and an application's office
# metro compare equal (RC1-687). Shared by the digest and the sync script.
_METRO_ALIASES = {
    "new york city": "new york",
    "nyc": "new york",
    "brooklyn": "new york",
    "manhattan": "new york",
}


def normalize_metro(city: str | None) -> str:
    c = re.sub(r"\s+", " ", (city or "").strip().lower())
    return _METRO_ALIASES.get(c, c)


# Capitalized tokens that never start a company name; a candidate led by one
# is noise ("The Role", "We Are", ...), a trailing one gets trimmed.
_COMPANY_NOISE_TOKENS = frozenset(
    "the a an we our you your this that it they i us role team job position "
    "company who what why about senior staff lead principal remote "
    "responsibilities requirements qualifications benefits overview location "
    "description duties mission values".split()
)

# Ordered: the most company-specific phrasings first. Each captures up to
# four capitalized tokens (allowing &.'-+ inside a token).
# Keywords match any case via scoped (?i:...) groups; the captured tokens
# stay case-sensitive so only Capitalized names qualify.
_TOKEN = r"[A-Z][\w&.'’+-]*"
_SEP = r"[ \t]+"  # a company name never spans lines
_NAME = rf"{_TOKEN}(?:{_SEP}{_TOKEN}){{0,3}}"
_COMPANY_PATTERNS = (
    re.compile(rf"(?i:\babout){_SEP}({_NAME})"),
    re.compile(rf"(?i:\bjoin(?:ing)?){_SEP}({_NAME})"),
    re.compile(rf"(?i:\bat){_SEP}({_NAME})"),
    re.compile(
        rf"^({_NAME})(?i:{_SEP}(?:is|helps|builds|makes|provides|empowers|offers)"
        rf"{_SEP}(?:a\b|an\b|the\b|building|looking|seeking|hiring|on\b|you\b|teams?\b))",
        re.MULTILINE,
    ),
)


def guess_company(job_description: str | None) -> str:
    """Best-effort company name from pasted JD text (RC1-686). A labeled
    guess for the digest, never a decision input; '' when nothing plausible."""
    text = (job_description or "")[:4000]
    for pattern in _COMPANY_PATTERNS:
        for match in pattern.finditer(text):
            tokens = match.group(1).split()
            while tokens and tokens[-1].lower().strip(".,") in _COMPANY_NOISE_TOKENS:
                tokens.pop()
            if not tokens or tokens[0].lower().strip(".,") in _COMPANY_NOISE_TOKENS:
                continue
            candidate = " ".join(tokens).strip(".,:;")
            if 1 < len(candidate) <= 40:
                return candidate
    return ""


def location_line(info: dict | None) -> str:
    """'Org, City, Region, Country' with empty parts dropped; '' when unknown."""
    if not info:
        return ""
    parts = [info.get("org"), info.get("city"), info.get("region"), info.get("country")]
    return ", ".join(p for p in parts if p)
