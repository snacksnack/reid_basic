"""RC1-684: bot/human classification, device detection, enrichment cache."""

import socket
import time
from datetime import datetime, timedelta

import pytest

import visitor_intel as vi

META_UA = "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)"
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
IPHONE_UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_5 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.5 Mobile/15E148 Safari/604.1"
)


class TestIsBot:
    def test_named_crawlers_are_bots(self):
        for ua in (META_UA, "GPTBot/1.0", "Googlebot/2.1", "ClaudeBot/1.0", "curl/8.4.0"):
            assert vi.is_bot(ua)

    def test_empty_user_agent_is_a_bot(self):
        assert vi.is_bot("")
        assert vi.is_bot(None)

    def test_browsers_are_human(self):
        assert not vi.is_bot(CHROME_UA)
        assert not vi.is_bot(IPHONE_UA)

    def test_user_agent_is_the_only_bot_evidence(self):
        # A recruiter on any corporate network must stay human; the owning
        # org can only mark a visitor as suspected (is_crawler_org).
        assert not vi.is_bot(CHROME_UA)


BASIS_UA = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"
CHATGPT_USER_UA = (
    "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; "
    "ChatGPT-User/1.0; +https://openai.com/bot"
)


class TestClassify:
    """RC1-826: human / crawler / agent."""

    def test_agents(self):
        for ua in (
            CHATGPT_USER_UA,
            BASIS_UA,
            "Claude-User/1.0",
            "Mozilla/5.0 (compatible; Perplexity-User/1.0; +https://perplexity.ai/perplexity-user)",
            "MistralAI-User/1.0",
            "NewVendor-User/2.3",
        ):
            assert vi.classify(ua) == vi.VISITOR_AGENT, ua

    def test_crawlers(self):
        for ua in ("GPTBot/1.0", "ClaudeBot/1.0", "PerplexityBot/1.0", META_UA, "curl/8.7.1", "", None):
            assert vi.classify(ua) == vi.VISITOR_CRAWLER, ua

    def test_browsers_are_human(self):
        assert vi.classify(CHROME_UA) == vi.VISITOR_HUMAN
        assert vi.classify(IPHONE_UA) == vi.VISITOR_HUMAN

    def test_is_bot_means_crawler_only(self):
        assert vi.is_bot("GPTBot/1.0")
        assert not vi.is_bot(CHATGPT_USER_UA)
        assert not vi.is_bot(BASIS_UA)
        assert vi.is_agent(BASIS_UA)

    def test_extra_signatures_from_env(self, monkeypatch):
        monkeypatch.setenv("AGENT_UA_EXTRA", "AcmeRecruitWatch, other")
        assert vi.classify("AcmeRecruitWatch/0.1") == vi.VISITOR_AGENT


class TestAgentKind:
    """RC1-832: sourcing vs assistant vs other, plus the product token."""

    def test_kinds(self):
        assert vi.agent_kind(BASIS_UA) == vi.AGENT_KIND_SOURCING
        assert vi.agent_kind(CHATGPT_USER_UA) == vi.AGENT_KIND_ASSISTANT
        assert vi.agent_kind("Claude-User/1.0") == vi.AGENT_KIND_ASSISTANT
        assert vi.agent_kind("NewVendor-User/2.3") == vi.AGENT_KIND_ASSISTANT

    def test_non_agents_have_no_kind_or_name(self):
        for ua in (CHROME_UA, "GPTBot/1.0", ""):
            assert vi.agent_kind(ua) is None
            assert vi.agent_name(ua) is None

    def test_sourcing_wins_over_user_token(self):
        assert vi.agent_kind("AcmeTalentMonitor-User/1.0") == vi.AGENT_KIND_SOURCING

    def test_extra_env_lists(self, monkeypatch):
        monkeypatch.setenv("SOURCING_UA_EXTRA", "RecruitWatch")
        monkeypatch.setenv("AGENT_UA_EXTRA", "SomeFetcher")
        assert vi.agent_kind("RecruitWatch/0.1") == vi.AGENT_KIND_SOURCING
        assert vi.agent_kind("SomeFetcher/2.0") == vi.AGENT_KIND_OTHER

    def test_names(self):
        assert vi.agent_name(BASIS_UA) == "BasisLabsTalentMonitor/1.0"
        assert vi.agent_name(CHATGPT_USER_UA) == "ChatGPT-User/1.0"
        assert vi.agent_name("Mozilla/5.0 (compatible; Perplexity-User/1.0; +https://perplexity.ai)") == "Perplexity-User/1.0"

    def test_name_parse_is_linear_on_hostile_input(self):
        # CodeQL py/polynomial-redos: long slash-free input must stay fast.
        hostile = "TalentMonitor " + "A" * 200_000
        start = time.perf_counter()
        vi.agent_name(hostile)
        assert time.perf_counter() - start < 0.5

    def test_product_tokens(self):
        assert vi._product_tokens("Mozilla/5.0 (compatible; Claude-User/1.0; +https://x)") == [
            "Mozilla/5.0",
            "Claude-User/1.0",
        ]
        assert vi._product_tokens("no tokens here") == []

    def test_labels(self):
        assert vi.agent_label(BASIS_UA) == "sourcing monitor"
        assert vi.agent_label(CHATGPT_USER_UA) == "AI assistant"
        assert vi.agent_label(CHROME_UA) is None


class TestIsCrawlerOrg:
    def test_crawler_infrastructure_orgs_match(self):
        assert vi.is_crawler_org("Meta Platforms Ireland Limited")
        assert vi.is_crawler_org("OpenAI, LLC")

    def test_employer_orgs_and_unknowns_do_not_match(self):
        assert not vi.is_crawler_org("Google LLC")
        assert not vi.is_crawler_org("Microsoft Corporation")
        assert not vi.is_crawler_org(None)
        assert not vi.is_crawler_org("")


class TestDeviceType:
    def test_desktop_mobile_tablet(self):
        assert vi.device_type(CHROME_UA) == "desktop"
        assert vi.device_type(IPHONE_UA) == "mobile"
        assert vi.device_type("Mozilla/5.0 (iPad; CPU OS 17_5 ...)") == "tablet"
        assert vi.device_type("") == "unknown"


class FakeCursor:
    """Just enough cursor for enrich_ips: one SELECT then INSERTs."""

    def __init__(self, cached_rows):
        self._cached = cached_rows
        self.inserts = []
        self._last_query = ""

    def execute(self, query, params=None):
        self._last_query = query
        if query.lstrip().upper().startswith("INSERT"):
            self.inserts.append(params)

    def fetchall(self):
        return self._cached


class TestEnrichIps:
    def test_cached_ip_is_not_looked_up_again(self):
        cur = FakeCursor(
            [{"ip": "57.141.0.57", "org": "Meta Platforms", "city": "Dublin",
              "region": "Leinster", "country": "Ireland"}]
        )
        calls = []

        def fetch(ip):
            calls.append(ip)
            return {"org": "x", "city": "", "region": "", "country": ""}

        result = vi.enrich_ips(["57.141.0.57"], cur, fetch=fetch)
        assert calls == []
        assert cur.inserts == []
        assert result["57.141.0.57"]["org"] == "Meta Platforms"

    def test_new_ip_is_fetched_and_cached(self):
        cur = FakeCursor([])
        info = {"org": "Comcast Cable", "city": "Austin", "region": "Texas",
                "country": "United States"}
        result = vi.enrich_ips(["73.10.20.30"], cur, fetch=lambda ip: info)
        assert result["73.10.20.30"] == info
        assert len(cur.inserts) == 1
        assert cur.inserts[0][0] == "73.10.20.30"

    def test_failed_lookup_is_not_cached(self):
        cur = FakeCursor([])
        result = vi.enrich_ips(["73.10.20.30"], cur, fetch=lambda ip: None)
        assert result == {}
        assert cur.inserts == []

    def test_lookups_are_paced_between_requests(self):
        cur = FakeCursor([])
        pauses = []
        info = {"org": "x", "city": "", "region": "", "country": ""}
        vi.enrich_ips(
            ["73.10.20.30", "73.10.20.31", "73.10.20.32"],
            cur,
            fetch=lambda ip: info,
            pause=pauses.append,
        )
        # No pause before the first lookup, one before each later one.
        assert pauses == [vi.LOOKUP_PAUSE_SECONDS] * 2

    def test_cached_ips_consume_no_pause(self):
        cur = FakeCursor(
            [{"ip": "57.141.0.57", "org": "Meta Platforms", "city": "",
              "region": "", "country": ""}]
        )
        pauses = []
        vi.enrich_ips(
            ["57.141.0.57"], cur, fetch=lambda ip: None, pause=pauses.append
        )
        assert pauses == []

    def test_private_and_garbage_ips_are_skipped(self):
        cur = FakeCursor([])
        calls = []
        vi.enrich_ips(
            ["127.0.0.1", "10.0.0.5", "unknown", "", None],
            cur,
            fetch=lambda ip: calls.append(ip),
        )
        assert calls == []


class TestSelfIps:
    def test_parses_comma_separated_env(self, monkeypatch):
        monkeypatch.setenv("SELF_IPS", " 1.2.3.4 ,5.6.7.8,")
        assert vi.self_ips() == {"1.2.3.4", "5.6.7.8"}

    def test_empty_when_unset(self, monkeypatch):
        monkeypatch.delenv("SELF_IPS", raising=False)
        assert vi.self_ips() == frozenset()


class TestGuessCompany:
    def test_about_header(self):
        jd = "Senior TPM\n\nAbout Figma\nFigma is a design platform used by teams."
        assert vi.guess_company(jd) == "Figma"

    def test_at_phrasing(self):
        jd = "As a Senior Technical Program Manager at Stripe, you'll drive launches."
        assert vi.guess_company(jd) == "Stripe"

    def test_join_phrasing(self):
        assert vi.guess_company("Join Datadog as a Senior TPM.") == "Datadog"

    def test_company_is_phrasing(self):
        assert vi.guess_company("Acme Robotics is building warehouse automation.") == "Acme Robotics"

    def test_noise_tokens_are_not_companies(self):
        assert vi.guess_company("About The Role\nWe are looking for a leader.") == ""
        assert vi.guess_company("") == ""
        assert vi.guess_company(None) == ""

    def test_trailing_noise_is_trimmed(self):
        jd = "About Figma We believe design belongs to everyone."
        assert vi.guess_company(jd) == "Figma"


class TestNormalizeMetro:
    def test_aliases_collapse_to_one_metro(self):
        assert vi.normalize_metro("New York City") == "new york"
        assert vi.normalize_metro("Brooklyn") == "new york"
        assert vi.normalize_metro("  Austin ") == "austin"
        assert vi.normalize_metro(None) == ""


class TestLocationLine:
    def test_joins_known_parts(self):
        assert (
            vi.location_line({"org": "Comcast", "city": "Austin", "region": "Texas",
                              "country": "United States"})
            == "Comcast, Austin, Texas, United States"
        )

    def test_empty_when_unknown(self):
        assert vi.location_line(None) == ""
        assert vi.location_line({"org": "", "city": "", "region": "", "country": ""}) == ""


class TestAutomationReasons:
    def _views(self, *hits):
        return [
            {"path": p, "created_at": datetime(2026, 12, 21, 22, 18) + timedelta(seconds=s)}
            for p, s in hits
        ]

    def test_two_machine_files_a_minute_apart(self):
        assert vi.automation_reasons(self._views(("/robots.txt", 0), ("/llms.txt", 60)), "")

    def test_two_machine_files_further_apart(self):
        assert not vi.automation_reasons(self._views(("/robots.txt", 0), ("/llms.txt", 61)), "")

    def test_one_machine_file_read_twice(self):
        assert not vi.automation_reasons(self._views(("/llms.txt", 0), ("/llms.txt", 5)), "")

    def test_burst_after_a_quiet_start(self):
        views = self._views(("/robots.txt", 0), ("/llms.txt", 600), ("/openapi.json", 610))
        assert vi.automation_reasons(views, None) == ["read 2 machine files within a minute"]

    @pytest.mark.parametrize("hostname", [
        "133.81.210.35.bc.googleusercontent.com",
        "ec2-3-1-2-3.eu-west-1.compute.amazonaws.com",
        "ec2-3-1-2-3.compute-1.amazonaws.com",
    ])
    def test_cloud_hostname(self, hostname):
        assert vi.automation_reasons([], hostname) == [f"cloud server {hostname}"]

    def test_googlebot_hostname(self):
        hostname = "crawl-66-249-79-2.googlebot.com"
        assert vi.automation_reasons([], hostname) == [f"search crawler {hostname}"]

    @pytest.mark.parametrize("hostname", [
        "", None, "nyc-office.google.com", "pool-1.nycmny.fios.verizon.net",
        "compute.amazonaws.com.example.net",
    ])
    def test_other_hostname(self, hostname):
        assert vi.automation_reasons([], hostname) == []


class TestReverseDns:
    def _raise(self, monkeypatch, error):
        def gethostbyaddr(ip):
            raise error
        monkeypatch.setattr(vi.socket, "gethostbyaddr", gethostbyaddr)

    def test_no_name_is_an_answer(self, monkeypatch):
        self._raise(monkeypatch, socket.herror(1, "Unknown host"))
        assert vi.reverse_dns("8.8.8.8") == ""

    @pytest.mark.parametrize("error", [socket.herror(2, "try again"), TimeoutError()])
    def test_resolver_trouble_is_not(self, monkeypatch, error):
        self._raise(monkeypatch, error)
        assert vi.reverse_dns("8.8.8.8") is None


class HostnameCursor:
    def __init__(self, cached_rows):
        self._cached = cached_rows
        self.updates = []

    def execute(self, query, params=None):
        if query.startswith("UPDATE"):
            self.updates.append(params)

    def fetchall(self):
        return self._cached


class TestResolveHostnames:
    def test_only_uncached_ips_are_looked_up_and_failures_are_not_cached(self):
        cur = HostnameCursor([{"ip": "8.8.8.8", "hostname": ""}])
        answers = {"1.1.1.1": "one.one.one.one", "9.9.9.9": None}
        found = vi.resolve_hostnames(
            ["8.8.8.8", "1.1.1.1", "9.9.9.9", "10.0.0.1", "unknown"], cur, answers.__getitem__
        )
        assert found == {"8.8.8.8": "", "1.1.1.1": "one.one.one.one"}
        assert cur.updates == [("one.one.one.one", "1.1.1.1")]
