"""RC1-684: digest formatting - bot/human split, narratives, src tags, return flags."""

from datetime import date, datetime, timezone

import visitor_intel as vi
from scripts.chat_digest import EASTERN, MAX_CHECK_LINES, _lookup_order, build_digest

META_UA = "meta-externalagent/1.1 (+https://developers.facebook.com/docs/sharing/webmasters/crawler)"
CHROME_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
)
HUMAN_IP = "73.10.20.30"
META_IP = "57.141.0.57"
TODAY = "Tuesday, November 24, 2026"


def t(hour, minute, second=0):
    return datetime(2026, 11, 24, hour, minute, second, tzinfo=EASTERN)


def view(ip, path, when, ua=CHROME_UA, referrer="", src=None):
    return {"ip_address": ip, "path": path, "referrer": referrer,
            "user_agent": ua, "src": src, "created_at": when}


def download(ip, fmt, when, ua=CHROME_UA):
    return {"ip_address": ip, "format": fmt, "user_agent": ua,
            "referrer": "", "created_at": when}


ENRICHMENT = {
    HUMAN_IP: {"org": "Comcast Cable", "city": "Austin", "region": "Texas",
               "country": "United States"},
    META_IP: {"org": "Meta Platforms Ireland Limited", "city": "Dublin",
              "region": "Leinster", "country": "Ireland"},
}


def _mixed_night():
    views = [
        view(HUMAN_IP, "/", t(9, 14)),
        view(HUMAN_IP, "/work", t(9, 15, 40), src="figma"),
        view(META_IP, "/", t(3, 27), ua=META_UA),
    ]
    downloads = [
        download(HUMAN_IP, "pdf", t(9, 21)),
        download(META_IP, "pdf", t(3, 27, 32), ua=META_UA),
        download(META_IP, "docx", t(7, 3, 45), ua=META_UA),
    ]
    history = {HUMAN_IP: {"prior_days": 2, "first_seen": datetime(2026, 11, 12, tzinfo=EASTERN)}}
    return build_digest(views, downloads, [], [], ENRICHMENT, history, TODAY)


class TestBotHumanSplit:
    def test_meta_crawler_lands_in_bot_traffic(self):
        _, text = _mixed_night()
        bot_section = text.split("BOT TRAFFIC")[1]
        assert META_IP in bot_section
        assert "Meta Platforms" in bot_section
        assert "2 downloads (PDF, DOCX)" in bot_section

    def test_subject_counts_humans_only(self):
        subject, _ = _mixed_night()
        assert subject.startswith("Resume Digest: 2 views, 1 download, 0 contacts, 0 chats")
        assert "(+3 bot hits)" in subject

    def test_bot_only_night_has_no_visitors_section(self):
        _, text = build_digest(
            [view(META_IP, "/", t(3, 27), ua=META_UA)], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "VISITORS" not in text
        assert "BOT TRAFFIC" in text


class TestVisitorNarrative:
    def test_narrative_is_ordered_and_includes_download(self):
        _, text = _mixed_night()
        visitor_section = text.split("VISITORS")[1].split("DOWNLOADS")[0]
        assert "Comcast Cable, Austin, Texas, United States" in visitor_section
        assert "desktop" in visitor_section
        lines = [ln.strip() for ln in visitor_section.splitlines() if ln.strip()]
        events = [ln for ln in lines if ln[0].isdigit()]
        assert events[0].endswith("/")
        assert events[1].endswith("/work")
        assert events[2].endswith("PDF download")

    def test_return_flag_and_src_tag_on_headline(self):
        _, text = _mixed_night()
        headline = [ln for ln in text.splitlines() if ln.startswith("* ")][0]
        assert "returning: seen 2 prior days, first Nov 12" in headline
        assert "src: figma" in headline

    def test_first_time_visitor_has_no_return_flag(self):
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "returning" not in text


class TestDownloadSrc:
    def test_download_src_shown_and_feeds_headline_and_correlation(self):
        dl = download(HUMAN_IP, "pdf", t(9, 0))
        dl["src"] = "figma"
        apps = [application("Figma", applied_on=date(2026, 10, 15))]
        _, text = build_digest(
            [], [dl], [], [], ENRICHMENT, {}, TODAY,
            applications=apps, as_of=AS_OF,
        )
        assert "src: figma" in text.split("DOWNLOADS")[1]
        headline = [ln for ln in text.splitlines() if ln.startswith("* ")][0]
        assert "src: figma" in headline
        assert "applied to Figma 40 days ago (src tag)" in text


class TestSrcRollup:
    def test_src_tags_counted(self):
        _, text = _mixed_night()
        assert "By src tag:" in text
        assert "figma - 1" in text

    def test_no_src_section_when_untagged(self):
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "By src tag:" not in text


GOOGLEBOT_UA = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"


class TestPerEventClassification:
    def test_browser_then_crawler_at_same_ip(self):
        views = [
            view(HUMAN_IP, "/", t(9, 0)),
            view(HUMAN_IP, "/work", t(9, 5), ua=GOOGLEBOT_UA),
        ]
        subject, text = build_digest(views, [], [], [], ENRICHMENT, {}, TODAY)
        assert subject.startswith("Resume Digest: 1 view,")
        assert "(+1 bot hits)" in subject
        assert HUMAN_IP in text.split("BOT TRAFFIC")[1]

    def test_crawler_then_browser_at_same_ip(self):
        views = [
            view(HUMAN_IP, "/", t(9, 0), ua=GOOGLEBOT_UA),
            view(HUMAN_IP, "/work", t(9, 5)),
        ]
        subject, text = build_digest(views, [], [], [], ENRICHMENT, {}, TODAY)
        assert subject.startswith("Resume Digest: 1 view,")
        assert "(+1 bot hits)" in subject
        assert HUMAN_IP in text.split("BOT TRAFFIC")[1]

    def test_bot_download_does_not_ride_a_human_view(self):
        views = [view(HUMAN_IP, "/", t(9, 0))]
        downloads = [download(HUMAN_IP, "pdf", t(9, 1), ua="GPTBot/1.0")]
        subject, text = build_digest(views, downloads, [], [], ENRICHMENT, {}, TODAY)
        assert "1 view, 0 downloads" in subject
        assert "1 downloads (PDF)" in text.split("BOT TRAFFIC")[1]

    def test_human_download_does_not_ride_a_bot_view(self):
        views = [view(HUMAN_IP, "/", t(9, 0), ua=GOOGLEBOT_UA)]
        downloads = [download(HUMAN_IP, "pdf", t(9, 1))]
        subject, text = build_digest(views, downloads, [], [], ENRICHMENT, {}, TODAY)
        assert "0 views, 1 download" in subject
        assert "PDF download" in text.split("VISITORS")[1].split("BOT TRAFFIC")[0]


class TestSuspectedAutomation:
    def test_crawler_org_annotates_but_keeps_the_visitor(self):
        enrichment = {
            HUMAN_IP: {"org": "Anthropic, PBC", "city": "San Francisco",
                       "region": "California", "country": "United States"}
        }
        subject, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], enrichment, {}, TODAY
        )
        assert subject.startswith("Resume Digest: 1 view,")
        headline = [ln for ln in text.splitlines() if ln.startswith("* ")][0]
        assert "suspected automation (crawler org)" in headline
        assert "BOT TRAFFIC" not in text

    def test_residential_org_is_not_annotated(self):
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "suspected automation" not in text


class TestSelfExclusion:
    def test_self_traffic_excluded_and_summarized(self):
        views = [
            view(HUMAN_IP, "/", t(9, 0)),
            view(HUMAN_IP, "/work", t(9, 1)),
            view(META_IP, "/", t(3, 27), ua=META_UA),
        ]
        downloads = [download(HUMAN_IP, "pdf", t(9, 2))]
        subject, text = build_digest(
            views, downloads, [], [], ENRICHMENT, {}, TODAY,
            self_ips=frozenset({HUMAN_IP}),
        )
        assert subject.startswith("Resume Digest: 0 views, 0 downloads")
        assert "SELF TRAFFIC: 2 views, 1 downloads (excluded from counts)" in text
        assert "VISITORS" not in text
        assert "BOT TRAFFIC" in text

    def test_self_chat_session_labeled_not_hidden(self):
        chat_rows = [{
            "session_id": "s1", "ip_address": HUMAN_IP, "role": "user",
            "content": "hi", "created_at": t(9, 0),
        }]
        _, text = build_digest(
            [], [], [], chat_rows, ENRICHMENT, {}, TODAY,
            self_ips=frozenset({HUMAN_IP}),
        )
        assert f"IP: {HUMAN_IP}" in text
        assert "(self)" in text


def match_row(ip, when, jd, result="Good fit, some gaps for Senior TPM: close match."):
    return {"session_id": "s1", "ip_address": ip, "tool_args": {"job_description": jd},
            "tool_result": result, "created_at": when}


class TestMatchRuns:
    def test_match_run_rendered_with_company_guess(self):
        rows = [match_row(HUMAN_IP, t(10, 30), "Senior TPM at Stripe, driving launches.")]
        subject, text = build_digest(
            [], [], [], [], ENRICHMENT, {}, TODAY, match_rows=rows
        )
        assert ", 1 match - " in subject
        section = text.split("MATCH RUNS (1)")[1]
        assert "company guess: Stripe" in section
        assert "Good fit, some gaps for Senior TPM" in section
        assert "JD: Senior TPM at Stripe" in section
        assert "Comcast Cable, Austin" in section

    def test_long_jd_truncated_and_whitespace_collapsed(self):
        jd = "About Figma\n" + "word " * 200
        _, text = build_digest([], [], [], [], {}, {}, TODAY,
                               match_rows=[match_row(HUMAN_IP, t(10, 0), jd)])
        jd_line = [ln for ln in text.splitlines() if ln.strip().startswith("JD:")][0]
        assert jd_line.endswith("...")
        assert "\n" not in jd_line and len(jd_line) < 520

    def test_unguessable_company_says_none(self):
        _, text = build_digest([], [], [], [], {}, {}, TODAY,
                               match_rows=[match_row(HUMAN_IP, t(10, 0), "we need a tpm")])
        assert "company guess: none" in text

    def test_self_match_labeled_and_not_counted_in_subject(self):
        rows = [match_row(HUMAN_IP, t(10, 0), "Senior TPM at Stripe.")]
        subject, text = build_digest(
            [], [], [], [], ENRICHMENT, {}, TODAY,
            self_ips=frozenset({HUMAN_IP}), match_rows=rows,
        )
        assert "match" not in subject
        assert f"{HUMAN_IP} (self)" in text

    def test_string_tool_args_parsed(self):
        row = match_row(HUMAN_IP, t(10, 0), "x")
        row["tool_args"] = '{"job_description": "Join Datadog as a TPM."}'
        _, text = build_digest([], [], [], [], {}, {}, TODAY, match_rows=[row])
        assert "company guess: Datadog" in text

    def test_no_section_without_match_runs(self):
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "MATCH RUNS" not in text


AS_OF = date(2026, 11, 24)


def application(company, metros="", src_tag=None, applied_on=None):
    return {"role_id": company.lower(), "company": company, "role_title": "TPM",
            "metros": metros, "src_tag": src_tag or company.lower(),
            "applied_on": applied_on}


class TestApplicationCorrelation:
    def test_metro_match_within_window(self):
        apps = [application("SailPoint", metros="austin", applied_on=date(2026, 11, 20))]
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY,
            applications=apps, as_of=AS_OF,
        )
        assert (
            "correlation (not identification): applied to SailPoint 4 days ago "
            "(visitor metro 'austin')" in text
        )

    def test_stale_metro_match_is_dropped(self):
        apps = [application("SailPoint", metros="austin", applied_on=date(2026, 10, 1))]
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY,
            applications=apps, as_of=AS_OF,
        )
        assert "correlation" not in text

    def test_src_tag_match_ignores_age_and_metro(self):
        apps = [application("Figma", applied_on=date(2026, 10, 15))]
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0), src="figma")], [], [], [], ENRICHMENT, {},
            TODAY, applications=apps, as_of=AS_OF,
        )
        assert "applied to Figma 40 days ago (src tag)" in text

    def test_metro_alias_matches_new_york_city(self):
        enrichment = {HUMAN_IP: {"org": "Verizon", "city": "New York City",
                                 "region": "New York", "country": "United States"}}
        apps = [application("Anterior", metros="new york", applied_on=date(2026, 11, 21))]
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], enrichment, {}, TODAY,
            applications=apps, as_of=AS_OF,
        )
        assert "applied to Anterior 3 days ago" in text

    def test_no_applications_no_correlation_lines(self):
        _, text = build_digest(
            [view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY
        )
        assert "correlation" not in text


class TestUnknownIp:
    def test_unenriched_human_still_renders(self):
        _, text = build_digest(
            [view("203.0.113.9", "/", t(10, 0))], [], [], [], {}, {}, TODAY
        )
        assert "203.0.113.9 - location unknown - desktop" in text


class TestEasternTimes:
    """RC1-853: UTC timestamps are shown in Eastern, daylight saving included."""

    @staticmethod
    def digest(when, history=None) -> str:
        return build_digest([view(HUMAN_IP, "/", when)], [], [], [], {}, history or {}, TODAY)[1]

    def test_winter_and_summer_times(self):
        winter = self.digest(datetime(2026, 12, 22, 3, 23, 41, tzinfo=timezone.utc))
        summer = self.digest(datetime(2026, 7, 22, 3, 23, 41, tzinfo=timezone.utc))
        assert "10:23:41 PM  /" in winter
        assert "11:23:41 PM  /" in summer
        assert "All times are Eastern." in winter

    def test_first_seen_uses_the_eastern_day(self):
        first = datetime(2026, 12, 16, 2, 0, tzinfo=timezone.utc)
        text = self.digest(t(10, 0), {HUMAN_IP: {"prior_days": 1, "first_seen": first}})
        assert "seen 1 prior day, first Dec 15" in text


class TestAskSection:
    """RC1-825: /api/ask requests get their own digest section."""

    @staticmethod
    def ask(question="AWS?", status=200, answer=None, **extra) -> dict:
        return {
            "ip_address": HUMAN_IP, "user_agent": "AgentX/1.0", "question": question,
            "role_text": None, "status": status, "method": "GET", "saved": False,
            "answer": answer, "created_at": t(9, 0), **extra,
        }

    @staticmethod
    def section(rows, **kwargs) -> str:
        _, text = build_digest([], [], [], [], ENRICHMENT, {}, TODAY, ask_rows=rows, **kwargs)
        return text.split("AGENT ASK API")[1]

    def test_original_question_shows_the_whole_thread(self):
        question, answer = "q" * 400, "First line.\n\n- " + "a" * 900
        section = self.section([self.ask(question, answer=answer)])
        assert section.startswith(" (1)")
        assert "Original questions: 1\n" in section
        assert "Agent: AgentX/1.0" in section
        assert f"  [USER] {question}\n\n  [BOT] {answer}\n" in section
        assert "Not shown" not in section

    def test_other_requests_are_only_counted(self):
        section = self.section(
            [
                self.ask("What does Reid do?", saved=True, answer="Saved text"),
                self.ask("What does Reid do?", saved=True, answer="Saved text"),
                self.ask(None, status=400),
                self.ask("AWS?", method="HEAD"),
                self.ask("Own test", user_agent="hihelloreid-test/1.0 (bot)"),
                self.ask("From home", ip_address="198.51.100.77"),
            ],
            self_ips=frozenset({"198.51.100.77"}),
        )
        assert section.startswith(" (6)")
        assert "Original questions: 0\n" in section
        assert (
            "Not shown: 2 followed our example links, 2 our own tests, 1 blank, 1 HEAD checks"
            in section
        )
        assert "[USER]" not in section and "Saved text" not in section

    def test_question_without_an_answer_is_still_shown(self):
        section = self.section([self.ask("Okta?", status=429), self.ask("Old row")])
        assert "[USER] Okta?\n\n  [BOT] (no answer: status 429)" in section
        assert "[USER] Old row\n\n  [BOT] (answer not recorded)" in section

    def test_role_text_is_shortened_but_its_answer_is_not(self):
        row = self.ask(None, role_text="r" * 900, answer="Role fit: Strong " + "s" * 900)
        section = self.section([row])
        assert f"[USER] Role fit (900 chars): {'r' * 500}...\n" in section
        assert "s" * 900 in section

    def test_no_section_without_rows(self):
        _, text = build_digest([], [], [], [], ENRICHMENT, {}, TODAY)
        assert "AGENT ASK API" not in text


class TestAgentsSection:
    """RC1-826: agents get their own section, out of humans and bots."""

    BASIS = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"

    def test_agent_download_and_view_render_in_agents(self):
        views = [view(HUMAN_IP, "/", t(9, 0))]
        views.append({**views[0], "ip_address": "158.106.197.62", "user_agent": "ChatGPT-User/1.0", "created_at": t(9, 2)})
        downloads = [download("158.106.197.62", "pdf", t(9, 3), ua=self.BASIS)]
        subject, text = build_digest(views, downloads, [], [], ENRICHMENT, {}, TODAY)
        agents = text.split("AGENTS (1 IPs, 2 hits)")[1]
        assert "PDF download" in agents
        assert "ChatGPT-User" in agents  # first UA seen for the IP
        assert "1 view, 0 downloads" in subject
        assert "(+2 agent hits)" in subject
        assert "BOT TRAFFIC" not in text

    def test_no_agents_section_without_agents(self):
        _, text = build_digest([view(HUMAN_IP, "/", t(9, 0))], [], [], [], ENRICHMENT, {}, TODAY)
        assert "AGENTS (" not in text


class TestMonitoringChecks:
    """RC1-831: HEAD and 304 checks get their own section, out of the counts."""

    BASIS = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"

    def _check(self, kind, resource, method, status, when, validator=None, ip="158.106.197.62"):
        return {
            "kind": kind, "resource": resource, "ip_address": ip, "user_agent": self.BASIS,
            "method": method, "status": status, "if_none_match": validator,
            "if_modified_since": None, "created_at": when,
        }

    def test_checks_listed_and_counts_unchanged(self):
        checks = [
            self._check("download", "pdf", "GET", 304, t(9, 0), validator='"1797-75009"'),
            self._check("page", "/work.md", "HEAD", 200, t(9, 5)),
        ]
        subject, text = build_digest([], [], [], [], ENRICHMENT, {}, TODAY, check_rows=checks)
        section = text.split("MONITORING CHECKS (2")[1]
        assert "PDF - GET 304 (validator \"1797-75009\")" in section
        assert "/work.md - HEAD 200" in section
        assert "agent - BasisLabsTalentMonitor" in section
        assert "0 views, 0 downloads" in subject
        assert "(+2 monitor checks)" in subject

    def test_self_ip_checks_excluded(self):
        checks = [self._check("download", "pdf", "HEAD", 200, t(9, 0), ip="1.2.3.4")]
        subject, text = build_digest(
            [], [], [], [], ENRICHMENT, {}, TODAY, self_ips=frozenset({"1.2.3.4"}), check_rows=checks
        )
        assert "MONITORING CHECKS" not in text
        assert "monitor checks" not in subject

    def test_long_list_is_truncated(self):
        checks = [self._check("page", "/", "HEAD", 200, t(9, 0)) for _ in range(MAX_CHECK_LINES + 3)]
        _, text = build_digest([], [], [], [], ENRICHMENT, {}, TODAY, check_rows=checks)
        assert "... 3 more" in text


class TestAgentGroups:
    """RC1-832: AGENTS section grouped by kind."""

    def test_mixed_agents_grouped(self):
        basis = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"
        views = [
            view("158.106.197.62", "/", t(9, 0), ua=basis),
            view("20.30.40.50", "/work", t(9, 1), ua="ChatGPT-User/1.0"),
        ]
        _, text = build_digest(views, [], [], [], ENRICHMENT, {}, TODAY)
        section = text.split("AGENTS (2 IPs, 2 hits)")[1]
        sourcing, rest = section.split("AI assistants fetching for a person (1)")
        assert "Sourcing monitors (self-reported names) (1)" in sourcing
        assert "* BasisLabsTalentMonitor/1.0 - 158.106.197.62" in sourcing
        assert "* ChatGPT-User/1.0 - 20.30.40.50" in rest
        assert "Other agents" not in text


CLOUD_IP = "35.210.81.133"
OFFICE_IP = "104.132.1.1"
BASIS_IP = "34.1.232.99"
CLOUD_HOST = "133.81.210.35.bc.googleusercontent.com"
GOOGLE = {"org": "Google LLC", "city": "New York", "region": "New York",
          "country": "United States"}


class TestLikelyAutomated:
    """RC1-846: a crawler that claims to be Chrome is labeled, never hidden."""

    def _night(self, hostnames=None):
        views = [
            view(CLOUD_IP, "/robots.txt", t(17, 18, 2)),
            view(CLOUD_IP, "/sitemap.xml", t(17, 18, 2)),
            view(CLOUD_IP, "/llms.txt", t(17, 18, 9)),
            view(OFFICE_IP, "/", t(10, 0)),
            view(BASIS_IP, "/robots.txt", t(4, 0), ua="BasisLabsTalentMonitor/1.0"),
            view(BASIS_IP, "/llms.txt", t(4, 0, 1), ua="BasisLabsTalentMonitor/1.0"),
        ]
        downloads = [download(CLOUD_IP, "pdf", t(17, 18, 9)), download(OFFICE_IP, "pdf", t(10, 1))]
        if hostnames is None:
            hostnames = {CLOUD_IP: CLOUD_HOST, OFFICE_IP: "nyc-office.google.com",
                         BASIS_IP: "99.232.1.34.bc.googleusercontent.com"}
        return build_digest(views, downloads, [], [], dict.fromkeys(
            (CLOUD_IP, OFFICE_IP, BASIS_IP), GOOGLE), {}, TODAY, hostnames=hostnames)

    def _line(self, text, ip):
        return next(line for line in text.splitlines() if line.startswith("*") and ip in line)

    def test_crawler_is_labeled_with_both_reasons_and_still_listed(self):
        _, text = self._night()
        assert (
            f"likely automated (read 3 machine files within a minute; cloud server {CLOUD_HOST})"
            in self._line(text, CLOUD_IP)
        )
        assert "PDF download" in text.split(CLOUD_IP)[1].split("*")[0]

    def test_google_office_visitor_stays_human(self):
        _, text = self._night()
        assert "likely automated" not in self._line(text, OFFICE_IP)

    def test_sourcing_monitor_is_unchanged(self):
        _, text = self._night()
        line = self._line(text, BASIS_IP)
        assert "BasisLabsTalentMonitor" in line
        assert "likely automated" not in line

    def test_counts_are_split(self):
        subject, text = self._night()
        assert subject.startswith(
            "Resume Digest: 4 views (3 likely automated, 1 other), "
            "2 downloads (1 likely automated, 1 other), 0 contacts"
        )
        assert "  Views: 4 (3 likely automated, 1 other)" in text
        assert "  Visitors: 2 (1 likely automated, 1 other)" in text
        assert "DOWNLOADS (2) (1 likely automated, 1 other)" in text

    def test_failed_reverse_dns_leaves_the_behavior_label(self):
        _, text = self._night(hostnames={})
        line = self._line(text, CLOUD_IP)
        assert "machine files" in line
        assert "cloud server" not in line


class TestLookupOrder:
    """People get the capped company and location lookups before crawlers."""

    def test_people_then_agents_then_crawlers(self):
        order = _lookup_order(
            [{"ip_address": "99.0.0.1"}],
            [view("1.0.0.1", "/", t(1, 0), ua=META_UA),
             view("50.0.0.1", "/", t(1, 0), ua="ChatGPT-User/1.0"),
             view("98.0.0.1", "/", t(1, 0)),
             view("97.0.0.1", "/", t(1, 0), ua=META_UA),
             view("97.0.0.1", "/", t(2, 0))],
            [view("2.0.0.1", "/", t(1, 0), ua=META_UA)],
        )
        assert order == ["97.0.0.1", "98.0.0.1", "99.0.0.1", "50.0.0.1", "1.0.0.1", "2.0.0.1"]

    def test_a_person_is_looked_up_when_crawlers_alone_exceed_the_cap(self):
        class Cursor:
            def execute(self, query, params=None):
                pass

            def fetchall(self):
                return []

        crawlers = [view(f"5.9.0.{i}", "/", t(1, 0), ua=META_UA)
                    for i in range(1, vi.MAX_LOOKUPS_PER_RUN + 5)]
        found = vi.enrich_ips(
            _lookup_order([], [*crawlers, view("98.0.0.1", "/", t(1, 0))], []), Cursor(),
            fetch=lambda ip: ENRICHMENT[HUMAN_IP], pause=lambda s: None,
        )
        assert "98.0.0.1" in found
        assert len(found) == vi.MAX_LOOKUPS_PER_RUN
