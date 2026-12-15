"""Visitor classification and IP enrichment for the nightly digest (RC1-684).

Pure classification helpers (bot vs. human, device type) plus a cached
IP -> org/geo lookup against ipapi.co over HTTPS. Lookups run only from the
digest script, never in the request path; failures degrade to the bare IP.

Classification is per event and user-agent based. The owning org never flips
an event to bot on its own (a recruiter on a corporate network must stay
visible); is_crawler_org() only marks a visitor as suspected automation.
"""

import ipaddress
import json
import logging
import os
import re
import time
import urllib.request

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
    retry another night) and the IP simply has no entry in the result."""
    wanted = sorted({ip for ip in ips if ip and _is_lookupable(ip)})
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
