import contextlib
import json
import mimetypes
import os

import pytest

import app as app_module
from app import (
    TOOLS,
    FIT_CARD_TOOL,
    MATCH_MAX_CHARS,
    _build_fit_card,
    execute_tool_call,
    _chunk_resume,
    _retrieve_context,
    _resume_path,
    _static_asset,
    _inject_route_meta,
    ROUTE_META,
    SITE_ORIGIN,
)


class TestDownload:
    def test_returns_404_for_invalid_format(self, client):
        res = client.get("/api/download/txt")
        assert res.status_code == 404
        assert res.json["error"] == "invalid format"

    def test_recognizes_valid_format(self, client):
        res = client.get("/api/download/pdf")
        if res.status_code == 404:
            assert res.json["error"] != "invalid format"


class TestDownloadAlert:
    HUMAN_UA = (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"
    )

    @pytest.fixture
    def sent(self, monkeypatch):
        captured = {}

        def fake_send(**kwargs):
            captured.update(kwargs)
            return "reid@example.com"

        monkeypatch.setattr(app_module, "send_notification_email", fake_send)
        # One row in the window: the download being served right now.
        monkeypatch.setattr(app_module, "_recent_downloads_count", lambda ip: 1)
        monkeypatch.delenv("SELF_IPS", raising=False)
        return captured

    def test_human_download_sends_alert(self, client, sent):
        res = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200
        assert sent["subject"].startswith("Resume download: PDF")
        assert "IP: 127.0.0.1" in sent["body"]

    def test_bot_download_does_not_alert(self, client, sent):
        res = client.get("/api/download/pdf", headers={"User-Agent": "GPTBot/1.0"})
        assert res.status_code == 200
        assert sent == {}

    def test_sourcing_monitor_download_alerts_labeled(self, client, sent):
        ua = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"
        res = client.get("/api/download/pdf", headers={"User-Agent": ua})
        assert res.status_code == 200
        assert sent["subject"].startswith("Resume download: PDF (sourcing monitor)")
        assert "PDF resume download (sourcing monitor)" in sent["body"]

    def test_ai_fetcher_download_alerts(self, client, sent):
        res = client.get("/api/download/pdf", headers={"User-Agent": "ChatGPT-User/1.0"})
        assert res.status_code == 200
        assert "(AI assistant)" in sent["subject"]

    def test_self_ip_does_not_alert(self, client, sent, monkeypatch):
        monkeypatch.setenv("SELF_IPS", "127.0.0.1")
        res = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200
        assert sent == {}

    def test_repeat_download_within_hour_does_not_alert(self, client, sent, monkeypatch):
        monkeypatch.setattr(app_module, "_recent_downloads_count", lambda ip: 2)
        res = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200
        assert sent == {}

    def test_src_tag_parsed_from_referrer(self, client, sent):
        res = client.get(
            "/api/download/pdf",
            headers={
                "User-Agent": self.HUMAN_UA,
                "Referer": "https://www.hihelloreid.com/?src=figma",
            },
        )
        assert res.status_code == 200
        assert "src tag: figma" in sent["body"]

    def test_src_query_param_stored_and_beats_referrer(self, client, sent, monkeypatch):
        executed = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: executed.append((q, p))
        )
        res = client.get(
            "/api/download/pdf?src=figma",
            headers={
                "User-Agent": self.HUMAN_UA,
                "Referer": "https://www.hihelloreid.com/?src=other",
            },
        )
        assert res.status_code == 200
        assert "src tag: figma" in sent["body"]
        _, params = [e for e in executed if "download_logs" in e[0]][0]
        assert params[4] == "figma"

    def test_alert_failure_never_breaks_the_download(self, client, monkeypatch):
        def boom(**_kwargs):
            raise RuntimeError("smtp down")

        monkeypatch.setattr(app_module, "send_notification_email", boom)
        monkeypatch.setattr(app_module, "_recent_downloads_count", lambda ip: 1)
        res = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200


class TestDownloadConditionalLogging:
    """RC1-823: conditional headers, method, and status are logged; only a
    full GET alerts."""

    HUMAN_UA = TestDownloadAlert.HUMAN_UA

    @pytest.fixture
    def env(self, monkeypatch):
        sent, rows = [], []
        monkeypatch.setattr(
            app_module, "send_notification_email", lambda **kw: sent.append(kw)
        )
        monkeypatch.setattr(app_module, "_recent_downloads_count", lambda ip: 1)
        monkeypatch.setattr(
            app_module,
            "_db_execute",
            lambda q, p=None: rows.append(p) if "download_logs" in q else None,
        )
        monkeypatch.delenv("SELF_IPS", raising=False)
        return sent, rows

    def test_plain_get_logs_200_and_alerts(self, client, env):
        sent, rows = env
        res = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200
        assert rows[-1][5:] == ["GET", None, None, 200, None, None]
        assert len(sent) == 1

    def test_matching_etag_logs_304_without_alert(self, client, env):
        sent, rows = env
        etag = client.get("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA}).headers["ETag"]
        sent.clear()
        res = client.get(
            "/api/download/pdf",
            headers={"User-Agent": self.HUMAN_UA, "If-None-Match": etag},
        )
        assert res.status_code == 304
        assert rows[-1][5] == "GET"
        assert rows[-1][6] == etag
        assert rows[-1][8] == 304
        assert sent == []

    def test_if_modified_since_is_logged(self, client, env):
        _, rows = env
        client.get(
            "/api/download/pdf",
            headers={"User-Agent": self.HUMAN_UA, "If-Modified-Since": "Tue, 01 Dec 2026 00:00:00 GMT"},
        )
        assert rows[-1][7] == "Tue, 01 Dec 2026 00:00:00 GMT"

    def test_head_logs_without_alert(self, client, env):
        sent, rows = env
        res = client.head("/api/download/pdf", headers={"User-Agent": self.HUMAN_UA})
        assert res.status_code == 200
        assert rows[-1][5] == "HEAD"
        assert rows[-1][8] == 200
        assert sent == []

    def test_logged_header_values_are_bounded(self, client, env):
        _, rows = env
        client.get(
            "/api/download/pdf",
            headers={"User-Agent": self.HUMAN_UA, "If-None-Match": "x" * 5000},
        )
        assert len(rows[-1][6]) == app_module.MAX_HEADER_LOG_CHARS


class TestServerPageLogging:
    """RC1-827 (and RC1-823 for llms.txt): server-side page_views rows."""

    CHROME = TestDownloadAlert.HUMAN_UA

    def _log(self, monkeypatch, path, asset, ua, method="GET", status=200, headers=None):
        executed = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: executed.append((q, p))
        )
        with app_module.app.test_request_context(
            "/" + path,
            method=method,
            headers={"User-Agent": ua, **(headers or {})},
            environ_base={"REMOTE_ADDR": "127.0.0.1"},
        ):
            app_module._log_spa_request(path, asset, app_module.Response("", status=status))
        return [p for q, p in executed if "page_views" in q]

    def test_crawler_page_request_logged(self, monkeypatch):
        rows = self._log(monkeypatch, "work", None, "ClaudeBot/1.0")
        assert rows == [
            ["/work", "127.0.0.1", "ClaudeBot/1.0", "", None, "server", "crawler", "GET", 200, None, None, None, None]
        ]

    def test_agent_page_request_logged(self, monkeypatch):
        rows = self._log(monkeypatch, "projects/launch-planner/", None, "ChatGPT-User/1.0")
        assert rows[0][0] == "/projects/launch-planner"
        assert rows[0][6] == "agent"

    def test_root_is_logged_as_slash(self, monkeypatch):
        assert self._log(monkeypatch, "", None, "GPTBot/1.0")[0][0] == "/"

    def test_human_browser_page_not_logged(self, monkeypatch):
        assert self._log(monkeypatch, "work", None, self.CHROME) == []

    def test_static_asset_never_logged(self, monkeypatch):
        assert self._log(monkeypatch, "assets/index-abc.js", "assets/index-abc.js", "ClaudeBot/1.0") == []

    def test_llms_txt_logged_for_every_client(self, monkeypatch):
        rows = self._log(monkeypatch, "llms.txt", "llms.txt", self.CHROME)
        assert rows[0][0] == "/llms.txt"
        assert rows[0][5:7] == ["server", "human"]

    def test_markdown_copy_logged(self, monkeypatch):
        rows = self._log(monkeypatch, "work.md", "work.md", "Claude-User/1.0")
        assert rows[0][0] == "/work.md"
        assert rows[0][6] == "agent"


class TestServerPageCheckLogging:
    """RC1-831: method, status and validators on server-logged pages."""

    _log = TestServerPageLogging._log

    def test_conditional_get_logs_304_and_validator(self, monkeypatch):
        rows = self._log(
            monkeypatch, "work.md", "work.md", "Claude-User/1.0",
            status=304, headers={"If-None-Match": '"abc"'},
        )
        assert rows[0][7:10] == ["GET", 304, '"abc"']

    def test_head_logged_with_method(self, monkeypatch):
        rows = self._log(monkeypatch, "work", None, "BasisLabsTalentMonitor/1.0", method="HEAD")
        assert rows[0][7] == "HEAD"

    def test_if_modified_since_logged(self, monkeypatch):
        rows = self._log(
            monkeypatch, "llms.txt", "llms.txt", "GPTBot/1.0",
            status=304, headers={"If-Modified-Since": "Tue, 15 Dec 2026 00:00:00 GMT"},
        )
        assert rows[0][10] == "Tue, 15 Dec 2026 00:00:00 GMT"

    @pytest.mark.parametrize("asset", ["robots.txt", "sitemap.xml"])
    def test_robots_and_sitemap_logged_for_every_client(self, monkeypatch, asset):
        rows = self._log(monkeypatch, asset, asset, TestDownloadAlert.HUMAN_UA)
        assert rows[0][0] == "/" + asset

    def test_machine_404_logs_status(self, monkeypatch):
        rows = []
        monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: rows.append(p))
        with app_module.app.test_request_context("/openapi.json", headers={"User-Agent": "GPTBot/1.0"}):
            app_module._spa_response("openapi.json")
        assert rows[0][0] == "/openapi.json"
        assert rows[0][8] == 404


class TestPageview:
    def test_beacon_row_marked_beacon_with_class(self, client, monkeypatch):
        executed = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: executed.append((q, p))
        )
        client.post("/api/pageview", json={"path": "/work"}, headers={"User-Agent": "Mozilla/5.0 (Macintosh) Chrome/130.0"})
        params = [p for q, p in executed if "page_views" in q][0]
        assert params[5:] == ["beacon", "human", None, None]

    def test_returns_204(self, client):
        res = client.post(
            "/api/pageview",
            json={"path": "/", "referrer": ""},
        )
        assert res.status_code == 204


class TestContact:
    def test_rejects_empty_body(self, client):
        res = client.post("/api/contact", json={})
        assert res.status_code == 400
        assert "required" in res.json["error"].lower()

    def test_rejects_missing_name(self, client):
        res = client.post(
            "/api/contact",
            json={"email": "a@b.com", "message": "hi"},
        )
        assert res.status_code == 400

    def test_accepts_valid_submission(self, client):
        res = client.post(
            "/api/contact",
            json={"name": "Test", "email": "test@test.com", "message": "Hello"},
        )
        assert res.status_code == 200
        assert res.json["ok"] is True


class TestChat:
    def test_rejects_missing_message(self, client):
        res = client.post("/api/chat", json={})
        assert res.status_code == 400
        assert "message" in res.json["error"].lower()

    def test_rejects_empty_message_string(self, client):
        res = client.post("/api/chat", json={"message": "   "})
        assert res.status_code == 400
        assert "message" in res.json["error"].lower()

    def test_rejects_non_string_message(self, client):
        res = client.post("/api/chat", json={"message": []})
        assert res.status_code == 400

    def test_bare_match_returns_prompt_without_model(self, client):
        # "/match" with no job description is answered statically — no model
        # call — so it works even when chat is unconfigured, and never 503s.
        res = client.post("/api/chat", json={"message": "/match"})
        assert res.status_code == 200
        assert "job description" in res.json["reply"].lower()
        assert "fitCard" not in res.json


class _Block:
    """Minimal stand-in for an Anthropic content block."""

    def __init__(self, type, name=None, input=None, text=None):
        self.type = type
        self.name = name
        self.input = input
        self.text = text


class _Resp:
    def __init__(self, content):
        self.content = content


class _FakeMessages:
    def __init__(self, response=None, error=None):
        self._response = response
        self._error = error
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return self._response


class _FakeClient:
    def __init__(self, response=None, error=None):
        self.messages = _FakeMessages(response, error)


class TestMatchEndpoint:
    """Covers the forced-tool /match branch of the chat endpoint."""

    def _patch_client(self, monkeypatch, fake):
        import app as app_module

        monkeypatch.setattr(app_module, "anthropic_client", fake)
        return fake

    def test_returns_structured_fit_card_via_forced_tool(self, client, monkeypatch):
        tool_block = _Block(
            "tool_use",
            name="render_fit_card",
            input={
                "role_title": "Senior Backend Engineer",
                "verdict": "good",
                "verdict_label": "Good fit, some gaps",
                "strengths": ["Python depth"],
                "transferable": ["ECS → K8s"],
                "gaps": ["No production Kubernetes"],
                "summary": "Strong backend fit.",
            },
        )
        fake = self._patch_client(monkeypatch, _FakeClient(_Resp([tool_block])))

        res = client.post(
            "/api/chat",
            json={"message": "/match Backend role needs Python and K8s", "sessionId": "m1"},
        )

        assert res.status_code == 200
        body = res.json
        card = body["fitCard"]
        assert card["roleTitle"] == "Senior Backend Engineer"
        assert card["verdict"] == "good"
        assert card["gaps"] == ["No production Kubernetes"]
        assert card["sectionsReviewed"] >= 1
        assert body["reply"]  # conversational follow-up accompanies the card

        # The model call must force the render_fit_card tool.
        kwargs = fake.messages.calls[0]
        assert kwargs["tool_choice"] == {"type": "tool", "name": "render_fit_card"}

    def test_match_run_recorded_in_tool_usage(self, client, monkeypatch):
        tool_block = _Block(
            "tool_use",
            name="render_fit_card",
            input={
                "role_title": "Senior TPM",
                "verdict": "good",
                "verdict_label": "Good fit, some gaps",
                "strengths": ["a"],
                "transferable": [],
                "gaps": [],
                "summary": "Close match.",
            },
        )
        self._patch_client(monkeypatch, _FakeClient(_Resp([tool_block])))
        executed = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: executed.append((q, p))
        )

        res = client.post(
            "/api/chat",
            json={"message": "/match Senior TPM at Stripe.", "sessionId": "m9"},
        )

        assert res.status_code == 200
        tool_inserts = [(q, p) for q, p in executed if "tool_usage" in q]
        assert len(tool_inserts) == 1
        _, params = tool_inserts[0]
        assert params[2] == "render_fit_card"
        assert json.loads(params[3]) == {"job_description": "Senior TPM at Stripe."}
        assert params[4].startswith("Good fit, some gaps for Senior TPM")

    def test_falls_back_when_model_returns_no_tool_block(self, client, monkeypatch):
        self._patch_client(monkeypatch, _FakeClient(_Resp([_Block("text", text="hi")])))

        res = client.post(
            "/api/chat", json={"message": "/match some role", "sessionId": "m2"}
        )

        assert res.status_code == 200
        assert "fitCard" not in res.json
        assert "couldn't analyze" in res.json["reply"].lower()

    def test_falls_back_gracefully_on_api_error(self, client, monkeypatch):
        self._patch_client(monkeypatch, _FakeClient(error=RuntimeError("boom")))

        res = client.post(
            "/api/chat", json={"message": "/match some role", "sessionId": "m3"}
        )

        assert res.status_code == 200
        assert "fitCard" not in res.json
        assert "couldn't analyze" in res.json["reply"].lower()

    def test_caps_oversized_job_description_before_the_api_call(self, client, monkeypatch):
        tool_block = _Block(
            "tool_use",
            name="render_fit_card",
            input={
                "role_title": "X",
                "verdict": "good",
                "verdict_label": "Good fit",
                "strengths": ["a"],
                "transferable": [],
                "gaps": [],
                "summary": "s",
            },
        )
        fake = self._patch_client(monkeypatch, _FakeClient(_Resp([tool_block])))

        huge = "x" * (MATCH_MAX_CHARS + 5000)
        res = client.post(
            "/api/chat", json={"message": "/match " + huge, "sessionId": "m4"}
        )

        assert res.status_code == 200
        sent = fake.messages.calls[0]["messages"][0]["content"]
        assert len(sent) <= MATCH_MAX_CHARS


class _SequenceMessages(_FakeMessages):
    """Returns one queued response per create() call."""

    def __init__(self, responses):
        super().__init__()
        self._responses = list(responses)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        return self._responses.pop(0)


class TestChatHallucinationContext:
    """RC1-444: every chat-loop model call carries the question and the
    grounding text the hallucination judge compares the answer against."""

    def _patch(self, monkeypatch, responses):
        import app as app_module
        import observability

        class RecordingLLMObs:
            enabled = True

            def __init__(self):
                self.prompts = []

            def annotation_context(self, prompt, tags):
                self.prompts.append(prompt)
                return contextlib.nullcontext()

        llmobs = RecordingLLMObs()
        monkeypatch.setattr(observability, "LLMObs", llmobs)
        client = _FakeClient()
        client.messages = _SequenceMessages(responses)
        monkeypatch.setattr(app_module, "anthropic_client", client)
        return llmobs, client

    def test_turn_annotates_question_and_retrieved_context(self, client, monkeypatch):
        llmobs, fake = self._patch(
            monkeypatch, [_Resp([_Block("text", text="He was at Marigold.")])]
        )

        res = client.post(
            "/api/chat",
            json={"message": "Where did Reid work before Marigold?", "sessionId": "h1"},
        )

        assert res.status_code == 200
        assert len(llmobs.prompts) == 1
        prompt = llmobs.prompts[0]
        assert prompt["variables"]["query"] == "Where did Reid work before Marigold?"
        context = prompt["variables"]["context"]
        assert context
        # RC1-480: the grounding is the catalog plus the retrieved context —
        # the judge must see the same evidence the model saw. Both halves
        # appear in the system prompt (the catalog under its own label, the
        # retrieved text under the context heading).
        catalog_part, retrieved_part = context.split("\n\n---\n\n", 1)
        assert catalog_part.startswith("Project: Reid Collins's project portfolio")
        system = fake.messages.calls[0]["system"]
        assert catalog_part in system
        assert retrieved_part in system
        assert prompt["rag_context_variables"] == ["context"]
        assert prompt["rag_query_variables"] == ["query"]

    def test_tool_results_join_the_context_for_the_next_call(self, client, monkeypatch):
        tool_round = _Resp(
            [_Block("tool_use", name="schedule_meeting", input={})]
        )
        tool_round.content[0].id = "tu_1"
        llmobs, _ = self._patch(
            monkeypatch,
            [tool_round, _Resp([_Block("text", text="Here's the link.")])],
        )
        monkeypatch.setenv("SCHEDULING_URL", "https://cal.example/reid")

        res = client.post(
            "/api/chat",
            json={"message": "Can I book a call with Reid?", "sessionId": "h2"},
        )

        assert res.status_code == 200
        first, second = (p["variables"]["context"] for p in llmobs.prompts)
        assert "cal.example" not in first
        assert second.startswith(first)
        assert "Result of tool schedule_meeting" in second
        assert "cal.example" in second


class TestFitCardTool:
    def test_schema_requires_honest_gaps(self):
        props = FIT_CARD_TOOL["input_schema"]["properties"]
        required = FIT_CARD_TOOL["input_schema"]["required"]
        assert FIT_CARD_TOOL["name"] == "render_fit_card"
        for field in ("role_title", "verdict", "strengths", "transferable", "gaps", "summary"):
            assert field in props
            assert field in required
        assert props["verdict"]["enum"] == ["strong", "good", "partial"]

    def test_build_fit_card_normalizes_to_camel_case(self):
        card = _build_fit_card(
            {
                "role_title": "Senior Backend Engineer",
                "verdict": "good",
                "verdict_label": "Good fit, some gaps",
                "strengths": ["7+ yrs backend", "  AWS at scale  "],
                "transferable": ["ECS → K8s"],
                "gaps": ["No production Kubernetes"],
                "summary": "Strong backend fit; main gap is K8s.",
            },
            sections_reviewed=8,
        )
        assert card["roleTitle"] == "Senior Backend Engineer"
        assert card["verdict"] == "good"
        assert card["strengths"] == ["7+ yrs backend", "AWS at scale"]
        assert card["gaps"] == ["No production Kubernetes"]
        assert card["sectionsReviewed"] == 8

    def test_build_fit_card_defaults_unknown_verdict(self):
        card = _build_fit_card({"verdict": "amazing"}, sections_reviewed=0)
        assert card["verdict"] == "good"
        assert card["roleTitle"] == "this role"
        assert card["strengths"] == []
        assert card["gaps"] == []


class TestToolsDefinition:
    def test_exports_non_empty_tools_array(self):
        assert isinstance(TOOLS, list)
        assert len(TOOLS) > 0

    def test_schedule_meeting_schema(self):
        tool = next(
            (t for t in TOOLS if t["name"] == "schedule_meeting"), None
        )
        assert tool is not None
        assert "input_schema" in tool
        assert "topic" in tool["input_schema"]["properties"]

    def test_send_contact_schema(self):
        tool = next(
            (t for t in TOOLS if t["name"] == "send_contact"), None
        )
        assert tool is not None
        assert "input_schema" in tool
        props = tool["input_schema"]["properties"]
        assert set(tool["input_schema"]["required"]) == {
            "name",
            "email",
            "message",
        }
        assert set(props.keys()) == {"name", "email", "message"}


class TestExecuteToolCall:
    def test_returns_scheduling_link_when_set(self):
        os.environ["SCHEDULING_URL"] = "https://calendly.com/test"
        result = json.loads(
            execute_tool_call("schedule_meeting", {"topic": "engineering role"})
        )
        assert result["available"] is True
        assert result["scheduling_link"] == "[scheduling link](https://calendly.com/test)"
        assert result["topic"] == "engineering role"
        del os.environ["SCHEDULING_URL"]

    def test_returns_fallback_when_not_set(self):
        os.environ.pop("SCHEDULING_URL", None)
        result = json.loads(execute_tool_call("schedule_meeting", {}))
        assert result["available"] is False
        assert result["fallback_email"] == "hire.reid.collins@gmail.com"

    def test_handles_unknown_tool(self):
        result = json.loads(execute_tool_call("unknown_tool", {}))
        assert "unknown tool" in result["error"].lower()

    def test_send_contact_rejects_empty_fields(self):
        result = json.loads(
            execute_tool_call(
                "send_contact",
                {"name": "", "email": "a@b.com", "message": "hi"},
                client_ip="203.0.113.50",
            )
        )
        assert result["ok"] is False
        assert result["error"] == "validation"

    def test_send_contact_rejects_invalid_email(self):
        result = json.loads(
            execute_tool_call(
                "send_contact",
                {"name": "Test", "email": "not-an-email", "message": "Hello"},
                client_ip="203.0.113.51",
            )
        )
        assert result["ok"] is False
        assert result["error"] == "validation"
        assert "email" in result["message"].lower()

    def test_send_contact_accepts_valid_payload(self):
        result = json.loads(
            execute_tool_call(
                "send_contact",
                {
                    "name": "Tool Test",
                    "email": "tooltest@example.com",
                    "message": "Sent via execute_tool_call test",
                },
                client_ip="203.0.113.52",
            )
        )
        assert result["ok"] is True


# ---------------------------------------------------------------------------
# RAG tests
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def resume_text():
    return _resume_path.read_text()


@pytest.fixture(scope="module")
def projects_text():
    from app import _projects_path

    return _projects_path.read_text()


@pytest.fixture(scope="module")
def corpus_text(resume_text, projects_text):
    # What _fallback_text(None) returns: the chat path's degraded-mode context.
    return f"{resume_text}\n\n---\n\n{projects_text}"


class TestChunkResume:
    def test_produces_expected_chunk_count(self, resume_text):
        # 10 chunks: contact, summary, 4 Marigold sub-sections, Cheetah Digital,
        # CheetahMail, skills, education+certifications (merged).
        chunks = _chunk_resume(resume_text)
        assert len(chunks) == 10

    def test_all_chunks_have_non_empty_text_and_metadata(self, resume_text):
        chunks = _chunk_resume(resume_text)
        for chunk in chunks:
            assert "text" in chunk and chunk["text"].strip()
            assert "metadata" in chunk and isinstance(chunk["metadata"], dict)

    def test_bare_professional_experience_marker_is_excluded(self, resume_text):
        # "PROFESSIONAL EXPERIENCE" is a structural header with no content of
        # its own and should not appear as a standalone chunk.
        chunks = _chunk_resume(resume_text)
        texts = [c["text"] for c in chunks]
        assert not any(t.strip() == "PROFESSIONAL EXPERIENCE" for t in texts)

    def test_marigold_produces_four_subsection_chunks(self, resume_text):
        chunks = _chunk_resume(resume_text)
        marigold = [c for c in chunks if c["metadata"].get("employer") == "Zeta Global (acquired Marigold, November 2025)"]
        assert len(marigold) == 4

    def test_marigold_subsection_chunks_are_prefixed_with_employer_line(self, resume_text):
        # Self-containedness: each sub-section chunk must include the employer
        # header so it is unambiguous when retrieved in isolation.
        chunks = _chunk_resume(resume_text)
        marigold = [c for c in chunks if c["metadata"].get("employer") == "Zeta Global (acquired Marigold, November 2025)"]
        for chunk in marigold:
            assert chunk["text"].startswith("Zeta Global (acquired Marigold, November 2025)")

    def test_marigold_subsection_names_are_captured_in_metadata(self, resume_text):
        chunks = _chunk_resume(resume_text)
        subsections = {
            c["metadata"]["subsection"]
            for c in chunks
            if "subsection" in c["metadata"]
        }
        assert "Program Leadership & Delivery" in subsections
        assert "Platform & Backend Systems" in subsections
        assert "Machine Learning / Data Platform" in subsections
        assert "Observability & Reliability" in subsections

    def test_employer_with_inline_bullets_is_not_prefixed(self, resume_text):
        # Cheetah Digital has no sub-sections, so its chunk starts with its
        # own employer line rather than a prepended employer prefix.
        chunks = _chunk_resume(resume_text)
        cheetah = next(
            (c for c in chunks if c["metadata"].get("employer") == "Cheetah Digital"),
            None,
        )
        assert cheetah is not None
        assert cheetah["text"].startswith("Cheetah Digital")

    def test_section_metadata_covers_all_expected_values(self, resume_text):
        chunks = _chunk_resume(resume_text)
        sections = {c["metadata"]["section"] for c in chunks}
        assert sections >= {"contact", "summary", "experience", "skills", "education_and_certifications"}

    def test_education_and_certifications_are_merged(self, resume_text):
        # Short chunks are merged so the embedder has more signal to work with.
        chunks = _chunk_resume(resume_text)
        merged = next(c for c in chunks if c["metadata"]["section"] == "education_and_certifications")
        assert "Tulane" in merged["text"]
        assert "Scrum Master" in merged["text"]
        # There should be no separate certifications-only chunk.
        assert not any(c["metadata"]["section"] == "certifications" for c in chunks)

    def test_skills_chunk_contains_expected_languages(self, resume_text):
        chunks = _chunk_resume(resume_text)
        skills_chunk = next(c for c in chunks if c["metadata"]["section"] == "skills")
        assert "Python" in skills_chunk["text"]
        assert "AWS" in skills_chunk["text"]


class TestChunkProjects:
    """RC1-478: the project corpus rendered from the /work TS data files."""

    EXPECTED_SLUGS = {
        "launch-planner",
        "drift-detector",
        "incident-summarizer",
        "pr-review-agent",
        "automation-suite",
        "job-search-agent",
        "concert-intelligence",
        "agent-evals",
        "fleet-observability",
        "esp-migration-agent",
        "api-compatibility-lab",
        "poc-benchmark-agent",
        "customer-install-kit",
        "program-copilot",
        "order-intake-desk",
        "portfolio",  # the catalog chunk (RC1-479)
    }

    def test_every_paragraph_becomes_a_chunk(self, projects_text):
        from app import _chunk_projects

        paragraphs = [p for p in projects_text.split("\n\n") if p.strip()]
        chunks = _chunk_projects(projects_text)
        assert len(chunks) == len(paragraphs)

    def test_every_project_is_present(self, projects_text):
        from app import _chunk_projects

        slugs = {c["metadata"]["project"] for c in _chunk_projects(projects_text)}
        assert slugs == self.EXPECTED_SLUGS

    def test_chunks_are_self_contained_with_project_headers(self, projects_text):
        from app import _chunk_projects

        for chunk in _chunk_projects(projects_text):
            assert chunk["text"].startswith("Project: ")
            assert chunk["metadata"]["section"] == "project"
            assert chunk["metadata"]["project_name"]

    def test_aspect_chunks_carry_aspect_metadata(self, projects_text):
        from app import _chunk_projects

        aspects = {
            (c["metadata"]["project"], c["metadata"].get("aspect"))
            for c in _chunk_projects(projects_text)
        }
        # Overview chunks have no aspect; facet chunks name theirs.
        assert ("launch-planner", None) in aspects
        assert ("launch-planner", "pipeline") in aspects
        assert ("drift-detector", "chains") in aspects

    def test_headerless_paragraph_is_skipped_not_indexed(self):
        from app import _chunk_projects

        text = "Project: Real Thing [real-thing]\nA line.\n\nStray paragraph, no header."
        chunks = _chunk_projects(text)
        assert len(chunks) == 1
        assert chunks[0]["metadata"]["project"] == "real-thing"


class TestProjectCatalog:
    """RC1-479: the portfolio catalog rides in the chat system prompt."""

    def test_catalog_is_loaded_and_names_every_project(self):
        import app as app_module

        assert app_module._project_catalog_text
        for name in (
            "Launch Planner",
            "Dependency Drift Detector",
            "AI Incident Summarizer",
            "PR Review Agent",
            "TPM Workflow Automation",
            "Job Scout",
            "Concert Intelligence Agent",
            "Agent Evals",
            "Fleet Observability",
        ):
            assert name in app_module._project_catalog_text

    def test_catalog_refreshes_when_the_index_rebuilds(self, monkeypatch, tmp_path):
        import app as app_module

        projects_copy = tmp_path / "projects-prompt.txt"
        projects_copy.write_text(
            "Project: New Portfolio [portfolio]\n- Only Project [only]: One line.\n"
        )
        monkeypatch.setattr(app_module, "_projects_path", projects_copy)
        monkeypatch.setattr(app_module, "_project_catalog_text", "stale")
        app_module._build_resume_index()
        assert app_module._project_catalog_text.startswith("Project: New Portfolio")


class TestRetrieveContext:
    def test_falls_back_to_full_corpus_when_index_is_unavailable(self, corpus_text):
        # In the test environment there is no OPENAI_API_KEY (or
        # PINECONE_API_KEY), so _resume_index is None and _retrieve_context
        # must return the full corpus text rather than raising an exception.
        result = _retrieve_context("AWS experience")
        assert result == corpus_text

    def test_resume_filtered_fallback_returns_resume_only(self, resume_text):
        # /match passes source="resume"; its degraded mode must not widen the
        # fit card's evidence to the project corpus (RC1-478).
        result = _retrieve_context("job description", source="resume")
        assert result == resume_text

    def test_fallback_is_non_empty(self):
        result = _retrieve_context("skills")
        assert result.strip()


class _FakeMatch:
    def __init__(self, text, section, score):
        self.metadata = {"text": text, "section": section}
        self.score = score


class _FakeQueryResponse:
    def __init__(self, matches):
        self.matches = matches


class _FakeEmbeddingsClient:
    """Stands in for the OpenAI client: embeddings.create -> fixed vectors."""

    class _Embeddings:
        def create(self, model, input):
            class _Item:
                embedding = [0.0] * 8

            class _Response:
                data = [_Item() for _ in input]

            return _Response()

    embeddings = _Embeddings()


class TestRetrieveContextWithIndex:
    """The Pinecone path, offline: a fake index returns canned matches."""

    @pytest.fixture
    def app_module(self, monkeypatch):
        import app as app_module

        monkeypatch.setattr(app_module, "openai_client", _FakeEmbeddingsClient())
        monkeypatch.setattr(app_module, "_resume_namespace", "kb-testhash")
        monkeypatch.setattr(
            app_module, "_resume_chunks_list", ["chunk a", "chunk b", "chunk c", "chunk d"]
        )
        # Corpus = 4 resume chunks + 2 project chunks (RC1-478).
        monkeypatch.setattr(app_module, "_corpus_chunk_count", 6)
        return app_module

    def test_joins_retrieved_chunk_texts_in_score_order(self, app_module, monkeypatch):
        class FakeIndex:
            def query(self, **kwargs):
                self.kwargs = kwargs
                return _FakeQueryResponse(
                    [
                        _FakeMatch("chunk b", "experience", 0.91),
                        _FakeMatch("chunk d", "skills", 0.72),
                    ]
                )

        fake = FakeIndex()
        monkeypatch.setattr(app_module, "_resume_index", fake)
        result = app_module._retrieve_context("AWS experience", n_results=2)
        assert result == "chunk b\n\n---\n\nchunk d"
        # The query must stay scoped to the current corpus version's
        # namespace, or a stale version could answer.
        assert fake.kwargs["namespace"] == "kb-testhash"
        assert fake.kwargs["top_k"] == 2
        assert fake.kwargs["include_metadata"] is True
        # The chat path searches the whole corpus: no source filter.
        assert "filter" not in fake.kwargs

    def test_top_k_is_capped_at_the_corpus_chunk_count(self, app_module, monkeypatch):
        class FakeIndex:
            def query(self, **kwargs):
                self.kwargs = kwargs
                return _FakeQueryResponse([_FakeMatch("chunk a", "summary", 0.5)])

        fake = FakeIndex()
        monkeypatch.setattr(app_module, "_resume_index", fake)
        app_module._retrieve_context("everything", n_results=99)
        assert fake.kwargs["top_k"] == 6

    def test_resume_source_filters_and_caps_at_resume_chunk_count(
        self, app_module, monkeypatch
    ):
        # RC1-478: /match retrieves with source="resume" — the Pinecone query
        # must carry the metadata filter and cap top_k at the resume chunk
        # count, not the whole corpus.
        class FakeIndex:
            def query(self, **kwargs):
                self.kwargs = kwargs
                return _FakeQueryResponse([_FakeMatch("chunk a", "summary", 0.5)])

        fake = FakeIndex()
        monkeypatch.setattr(app_module, "_resume_index", fake)
        app_module._retrieve_context("job description", n_results=99, source="resume")
        assert fake.kwargs["top_k"] == 4
        assert fake.kwargs["filter"] == {"source": {"$eq": "resume"}}

    def test_empty_matches_fall_back_to_full_corpus(self, app_module, monkeypatch, corpus_text):
        # A fresh upsert is eventually consistent: a query can land before
        # the vectors are queryable and legitimately return nothing.
        class FakeIndex:
            def query(self, **kwargs):
                return _FakeQueryResponse([])

        monkeypatch.setattr(app_module, "_resume_index", FakeIndex())
        assert app_module._retrieve_context("anything") == corpus_text

    def test_query_error_falls_back_to_full_corpus(self, app_module, monkeypatch, corpus_text):
        class FakeIndex:
            def query(self, **kwargs):
                raise RuntimeError("pinecone unavailable")

        monkeypatch.setattr(app_module, "_resume_index", FakeIndex())
        assert app_module._retrieve_context("anything") == corpus_text


class TestStaticAsset:
    """The SPA catch-all resolves user-supplied paths under dist/ only (RC1-368)."""

    @pytest.fixture
    def root(self, tmp_path):
        (tmp_path / "dist" / "assets").mkdir(parents=True)
        (tmp_path / "dist" / "assets" / "app.js").write_text("// js")
        (tmp_path / "dist" / "index.html").write_text("<html></html>")
        (tmp_path / "secret.txt").write_text("outside dist")
        return str(tmp_path / "dist")

    def test_file_under_root_is_returned_relative(self, root):
        assert _static_asset(root, "assets/app.js") == os.path.join("assets", "app.js")

    def test_dotdot_that_stays_under_root_is_normalised(self, root):
        assert _static_asset(root, "assets/../assets/app.js") == os.path.join("assets", "app.js")

    @pytest.mark.parametrize(
        "path",
        ["../secret.txt", "assets/../../secret.txt", "..", "/etc/passwd"],
    )
    def test_paths_escaping_root_are_rejected(self, root, path):
        assert _static_asset(root, path) is None

    def test_directory_and_missing_file_are_rejected(self, root):
        assert _static_asset(root, "assets") is None
        assert _static_asset(root, "nope.js") is None

    def test_empty_path_is_rejected(self, root):
        assert _static_asset(root, "") is None


# The source shell is what Vite builds into dist/index.html, so testing it
# here covers what serve_spa serves without needing a build in CI.
_INDEX_HTML = os.path.join(os.path.dirname(__file__), "..", "index.html")


def _content(html_text, selector, attr_val):
    """Pull the content="..." of a <meta {selector}="{attr_val}" ...> tag.

    Returns the unescaped value, matching what a scraper actually reads, so an
    "&" in the source copy compares equal to the "&amp;" written into the tag.
    """
    import html
    import re

    m = re.search(
        r'<meta ' + selector + r'="' + re.escape(attr_val) + r'" content="([^"]*)"',
        html_text,
    )
    return html.unescape(m.group(1)) if m else None


class TestSocialMetaStaticShell:
    """Static OG/Twitter tags must be present in the shell itself (RC1-512)."""

    @pytest.fixture
    def shell(self):
        with open(_INDEX_HTML, encoding="utf-8") as f:
            return f.read()

    def test_og_image_is_absolute_https(self, shell):
        img = _content(shell, "property", "og:image")
        assert img is not None
        assert img.startswith("https://")

    def test_og_image_dimensions_declared(self, shell):
        assert _content(shell, "property", "og:image:width") == "1200"
        assert _content(shell, "property", "og:image:height") == "630"

    def test_twitter_card_is_summary_large_image(self, shell):
        assert _content(shell, "name", "twitter:card") == "summary_large_image"

    def test_twitter_image_present(self, shell):
        assert _content(shell, "name", "twitter:image", ).startswith("https://")


class TestInjectRouteMeta:
    """serve_spa rewrites the shell's social card per route (RC1-512)."""

    @pytest.fixture
    def shell(self):
        with open(_INDEX_HTML, encoding="utf-8") as f:
            return f.read()

    def test_home_keeps_default_card(self, shell):
        out = _inject_route_meta(shell, "")
        assert _content(out, "property", "og:url") == SITE_ORIGIN + "/"
        assert "Senior Technical Program Manager" in _content(out, "property", "og:title")

    def test_work_gets_route_specific_card(self, shell):
        out = _inject_route_meta(shell, "work")
        assert _content(out, "property", "og:url") == SITE_ORIGIN + "/work"
        assert _content(out, "property", "og:title") == ROUTE_META["/work"]["og:title"]
        assert _content(out, "property", "og:description") == ROUTE_META["/work"]["og:description"]
        assert "TPM automation" in out[out.index("<title>"): out.index("</title>")]

    def test_work_differs_from_home(self, shell):
        home = _inject_route_meta(shell, "")
        work = _inject_route_meta(shell, "work")
        assert _content(home, "property", "og:title") != _content(work, "property", "og:title")
        assert _content(home, "name", "description") != _content(work, "name", "description")

    def test_trailing_slash_is_tolerated(self, shell):
        assert _inject_route_meta(shell, "work/") == _inject_route_meta(shell, "work")

    def test_image_and_card_survive_injection(self, shell):
        # The shared image and card type must never be clobbered per route.
        for path in ("", "work", "projects/launch-planner"):
            out = _inject_route_meta(shell, path)
            assert _content(out, "property", "og:image") == _content(shell, "property", "og:image")
            assert _content(out, "name", "twitter:card") == "summary_large_image"

    def test_unknown_route_keeps_home_text_but_own_url(self, shell):
        out = _inject_route_meta(shell, "projects/launch-planner")
        # No custom card, so the text stays the homepage default...
        assert _content(out, "property", "og:title") == _content(shell, "property", "og:title")
        # ...but og:url and canonical still point at the real route.
        assert _content(out, "property", "og:url") == SITE_ORIGIN + "/projects/launch-planner"
        assert 'href="' + SITE_ORIGIN + '/projects/launch-planner"' in out

    def test_canonical_tracks_route(self, shell):
        out = _inject_route_meta(shell, "work")
        assert 'rel="canonical" href="' + SITE_ORIGIN + '/work"' in out


class TestResumeWatcherWithoutKey:
    """RC1-381: with no OpenAI key the skip warning must fire once, not every tick."""

    def test_skip_warning_fires_once_until_resume_changes(self, monkeypatch, caplog, tmp_path):
        import logging

        import app as app_module

        resume_copy = tmp_path / "resume-prompt.txt"
        resume_copy.write_text("REID COLLINS\n\nSUMMARY\nfirst version\n")
        monkeypatch.setattr(app_module, "openai_client", None)
        monkeypatch.setattr(app_module, "_resume_path", resume_copy)
        monkeypatch.setattr(app_module, "_resume_hash", "")

        def skip_warnings():
            return [r for r in caplog.records if "RAG index skipped" in r.getMessage()]

        with caplog.at_level(logging.WARNING):
            app_module._build_resume_index()
            assert len(skip_warnings()) == 1

            # Two watcher ticks with an unchanged file: no rebuild, no new warning.
            assert app_module._rebuild_index_if_resume_changed() is False
            assert app_module._rebuild_index_if_resume_changed() is False
            assert len(skip_warnings()) == 1

            # A real edit still triggers a rebuild attempt (and one more warning).
            resume_copy.write_text("REID COLLINS\n\nSUMMARY\nsecond version\n")
            assert app_module._rebuild_index_if_resume_changed() is True
            assert len(skip_warnings()) == 2

    def test_missing_pinecone_key_also_skips_with_a_named_warning(
        self, monkeypatch, caplog, tmp_path
    ):
        # RC1-440: the index now needs both keys. With OpenAI configured but
        # Pinecone missing, the build must skip (never raise) and the warning
        # must name the key that is actually absent.
        import logging

        import app as app_module

        resume_copy = tmp_path / "resume-prompt.txt"
        resume_copy.write_text("REID COLLINS\n\nSUMMARY\nonly version\n")
        monkeypatch.setattr(app_module, "openai_client", _FakeEmbeddingsClient())
        monkeypatch.setattr(app_module, "_resume_path", resume_copy)
        monkeypatch.setattr(app_module, "_resume_hash", "")
        monkeypatch.setattr(app_module, "_resume_index", None)
        monkeypatch.delenv("PINECONE_API_KEY", raising=False)

        with caplog.at_level(logging.WARNING):
            app_module._build_resume_index()

        assert app_module._resume_index is None
        skips = [r for r in caplog.records if "RAG index skipped" in r.getMessage()]
        assert len(skips) == 1
        assert "PINECONE_API_KEY" in skips[0].getMessage()


class _FakeRerankClient:
    """Stands in for cohere.ClientV2: rerank -> a canned index order."""

    def __init__(self, order=None, scores=None, error=None):
        self.order = order or []
        self.scores = scores or {}
        self.error = error
        self.calls = []

    def rerank(self, *, model, query, documents, top_n):
        self.calls.append(
            {"model": model, "query": query, "documents": documents, "top_n": top_n}
        )
        if self.error:
            raise self.error

        class _Result:
            def __init__(self, index, relevance_score):
                self.index = index
                self.relevance_score = relevance_score

        class _Response:
            results = [
                _Result(i, self.scores.get(i, 0.5)) for i in self.order[:top_n]
            ]

        return _Response()


class TestRetrieveContextRerank:
    """RC1-473: the optional Cohere rerank hop in _retrieve_context."""

    @pytest.fixture
    def app_module(self, monkeypatch):
        import app as app_module

        monkeypatch.setattr(app_module, "openai_client", _FakeEmbeddingsClient())
        monkeypatch.setattr(app_module, "_resume_namespace", "kb-testhash")
        monkeypatch.setattr(
            app_module, "_resume_chunks_list", ["chunk a", "chunk b", "chunk c"]
        )
        monkeypatch.setattr(app_module, "_corpus_chunk_count", 8)
        monkeypatch.setenv("COHERE_RERANK_ENABLED", "true")
        return app_module

    def _index_with_matches(self, texts):
        class FakeIndex:
            def query(self, **kwargs):
                self.kwargs = kwargs
                return _FakeQueryResponse(
                    [
                        _FakeMatch(t, "experience", 0.9 - 0.1 * i)
                        for i, t in enumerate(texts)
                    ]
                )

        return FakeIndex()

    def test_widens_first_stage_and_returns_reranked_order(
        self, app_module, monkeypatch
    ):
        fake_index = self._index_with_matches(["m0", "m1", "m2", "m3", "m4"])
        fake_cohere = _FakeRerankClient(order=[3, 0, 4], scores={3: 0.99, 0: 0.5, 4: 0.2})
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        result = app_module._retrieve_context("AWS experience", n_results=3)

        # First stage widened to RERANK_FIRST_STAGE_K (capped at corpus 8).
        assert fake_index.kwargs["top_k"] == 8
        # Context follows the rerank order, not cosine order.
        assert result == "m3\n\n---\n\nm0\n\n---\n\nm4"
        assert fake_cohere.calls[0]["top_n"] == 3
        assert fake_cohere.calls[0]["model"] == app_module.COHERE_RERANK_MODEL

    def test_cohere_failure_degrades_to_cosine_order(self, app_module, monkeypatch):
        fake_index = self._index_with_matches(["m0", "m1", "m2", "m3", "m4"])
        fake_cohere = _FakeRerankClient(error=RuntimeError("invalid api token"))
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        result = app_module._retrieve_context("AWS experience", n_results=3)

        # Cosine top-3 of the widened pool == what top_k=3 would have returned.
        assert result == "m0\n\n---\n\nm1\n\n---\n\nm2"

    def test_flag_off_keeps_the_query_byte_identical(self, app_module, monkeypatch):
        monkeypatch.setenv("COHERE_RERANK_ENABLED", "")
        fake_index = self._index_with_matches(["m0", "m1", "m2"])
        fake_cohere = _FakeRerankClient(order=[2, 1, 0])
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        result = app_module._retrieve_context("AWS experience", n_results=3)

        assert fake_index.kwargs["top_k"] == 3
        assert fake_cohere.calls == []
        assert result == "m0\n\n---\n\nm1\n\n---\n\nm2"

    def test_missing_cohere_client_means_no_widening(self, app_module, monkeypatch):
        # Flag on but no COHERE_API_KEY at boot: behave exactly as flag-off.
        fake_index = self._index_with_matches(["m0", "m1", "m2"])
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", None)

        app_module._retrieve_context("AWS experience", n_results=3)

        assert fake_index.kwargs["top_k"] == 3

    def test_full_coverage_match_path_never_reranks(self, app_module, monkeypatch):
        # /match retrieves every resume chunk (n == cap): reranking would
        # reorder a full-coverage set — the Cohere call must not happen.
        fake_index = self._index_with_matches(["chunk a", "chunk b", "chunk c"])
        fake_cohere = _FakeRerankClient(order=[0, 1, 2])
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        app_module._retrieve_context("job description", n_results=99, source="resume")

        assert fake_index.kwargs["top_k"] == 3
        assert fake_cohere.calls == []

    def test_rerank_score_joins_the_chunk_log_line(
        self, app_module, monkeypatch, caplog
    ):
        import logging

        fake_index = self._index_with_matches(["m0", "m1", "m2", "m3", "m4"])
        fake_cohere = _FakeRerankClient(order=[1, 0, 2], scores={1: 0.9876})
        monkeypatch.setattr(app_module, "_resume_index", fake_index)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        with caplog.at_level(logging.INFO):
            app_module._retrieve_context("AWS experience", n_results=3)

        lines = [r.getMessage() for r in caplog.records if "RAG retrieved" in r.getMessage()]
        assert len(lines) == 3
        assert "rerank=0.9876" in lines[0]


class _FakeCohereChat:
    """Stands in for cohere.ClientV2: chat -> one canned text reply."""

    def __init__(self, reply="Command says hi.", error=None):
        self._reply = reply
        self._error = error
        self.calls = []

    def chat(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error

        class _Item:
            text = self._reply

        class _Message:
            content = [_Item()]

        class _Response:
            message = _Message()
            usage = None

        return _Response()


class TestChatProviderSwap:
    """RC1-475: CHAT_PROVIDER routes the conversational path to Command."""

    def test_default_provider_is_claude(self, client, monkeypatch):
        import app as app_module

        fake_anthropic = _FakeClient(_Resp([_Block("text", text="Claude reply")]))
        fake_cohere = _FakeCohereChat()
        monkeypatch.setattr(app_module, "anthropic_client", fake_anthropic)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        res = client.post("/api/chat", json={"message": "hi", "sessionId": "p1"})

        assert res.status_code == 200
        assert res.json["reply"] == "Claude reply"
        assert fake_cohere.calls == []

    def test_cohere_provider_answers_via_command(self, client, monkeypatch):
        import app as app_module

        fake_anthropic = _FakeClient(_Resp([_Block("text", text="Claude reply")]))
        fake_cohere = _FakeCohereChat(reply="Command reply")
        monkeypatch.setattr(app_module, "anthropic_client", fake_anthropic)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)
        monkeypatch.setenv("CHAT_PROVIDER", "cohere")

        res = client.post(
            "/api/chat", json={"message": "what did Reid build?", "sessionId": "p2"}
        )

        assert res.status_code == 200
        assert res.json["reply"] == "Command reply"
        assert fake_anthropic.messages.calls == []
        call = fake_cohere.calls[0]
        assert call["model"] == app_module.COHERE_CHAT_MODEL
        # Same seat, same conditioning: the system prompt (instructions +
        # catalog + retrieved context) leads the message list, and the
        # user's question follows.
        assert call["messages"][0]["role"] == "system"
        assert "Relevant context about Reid" in call["messages"][0]["content"]
        assert call["messages"][-1] == {
            "role": "user",
            "content": "what did Reid build?",
        }

    def test_cohere_selected_without_client_falls_back_to_claude(
        self, client, monkeypatch
    ):
        import app as app_module

        fake_anthropic = _FakeClient(_Resp([_Block("text", text="Claude reply")]))
        monkeypatch.setattr(app_module, "anthropic_client", fake_anthropic)
        monkeypatch.setattr(app_module, "cohere_client", None)
        monkeypatch.setenv("CHAT_PROVIDER", "cohere")

        res = client.post("/api/chat", json={"message": "hi", "sessionId": "p3"})

        assert res.status_code == 200
        assert res.json["reply"] == "Claude reply"

    def test_cohere_api_failure_uses_the_same_error_path(self, client, monkeypatch):
        # AC2: parity with an Anthropic failure — the outer handler's 500.
        import app as app_module

        fake_cohere = _FakeCohereChat(error=RuntimeError("invalid api token"))
        monkeypatch.setattr(
            app_module,
            "anthropic_client",
            _FakeClient(_Resp([_Block("text", text="unused")])),
        )
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)
        monkeypatch.setenv("CHAT_PROVIDER", "cohere")

        res = client.post("/api/chat", json={"message": "hi", "sessionId": "p4"})

        assert res.status_code == 500
        assert res.json["error"] == "Failed to generate response"

    def test_match_stays_on_claude_even_with_cohere_provider(
        self, client, monkeypatch
    ):
        # The forced-tool fit card is Anthropic-protocol; the swap arm covers
        # the conversational path only.
        import app as app_module

        tool_block = _Block(
            "tool_use",
            name="render_fit_card",
            input={
                "role_title": "TPM",
                "verdict": "good",
                "verdict_label": "Good fit",
                "strengths": ["a"],
                "transferable": ["b"],
                "gaps": ["c"],
                "summary": "s",
            },
        )
        fake_anthropic = _FakeClient(_Resp([tool_block]))
        fake_cohere = _FakeCohereChat()
        monkeypatch.setattr(app_module, "anthropic_client", fake_anthropic)
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)
        monkeypatch.setenv("CHAT_PROVIDER", "cohere")

        res = client.post(
            "/api/chat", json={"message": "/match TPM role", "sessionId": "p5"}
        )

        assert res.status_code == 200
        assert "fitCard" in res.json
        assert fake_cohere.calls == []

    def test_tool_block_history_is_flattened_for_cohere(self, monkeypatch):
        import app as app_module

        fake_cohere = _FakeCohereChat(reply="ok")
        monkeypatch.setattr(app_module, "cohere_client", fake_cohere)

        app_module._cohere_chat_reply(
            "system text",
            [
                {"role": "user", "content": "book a call"},
                {
                    "role": "assistant",
                    "content": [
                        {"type": "text", "text": "Sure —"},
                        {"type": "tool_use", "id": "t1", "name": "schedule_meeting", "input": {}},
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "t1", "content": "{}"}
                    ],
                },
                {"role": "user", "content": "thanks"},
            ],
        )

        roles_and_texts = [
            (m["role"], m["content"]) for m in fake_cohere.calls[0]["messages"]
        ]
        assert roles_and_texts == [
            ("system", "system text"),
            ("user", "book a call"),
            ("assistant", "Sure —"),
            ("user", "thanks"),
        ]


class TestLlmsTxtLinkHeader:
    """RC1-824: rel=describedby Link header on HTML pages and resume downloads."""

    def test_download_carries_link_header(self, client):
        res = client.get("/api/download/pdf", headers={"User-Agent": "GPTBot/1.0"})
        assert app_module.LLMS_TXT_LINK in res.headers.getlist("Link")

    def test_head_on_download_carries_link_header(self, client):
        res = client.head("/api/download/pdf", headers={"User-Agent": "GPTBot/1.0"})
        assert app_module.LLMS_TXT_LINK in res.headers.getlist("Link")

    def test_html_response_carries_link_header(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", {})  # no local dist/ influence
        with app_module.app.test_request_context("/work"):
            res = app_module._add_llms_link_header(
                app_module.Response("<html></html>", mimetype="text/html")
            )
        assert res.headers.getlist("Link") == [app_module.LLMS_TXT_LINK]

    def test_only_html_and_download_paths_get_link_header(self, client):
        res = client.get("/api/download/txt")  # 404 JSON, but a download path
        assert app_module.LLMS_TXT_LINK in res.headers.getlist("Link")
        res = client.post("/api/contact", json={})
        assert "Link" not in res.headers

    def test_existing_link_header_is_kept(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", {})  # no local dist/ influence
        with app_module.app.test_request_context("/"):
            r = app_module.Response("<html></html>", mimetype="text/html")
            r.headers["Link"] = "</a.css>; rel=preload"
            res = app_module._add_llms_link_header(r)
        assert res.headers.getlist("Link") == ["</a.css>; rel=preload", app_module.LLMS_TXT_LINK]


class TestMarkdownAlternates:
    """RC1-828: rel=alternate links to each route's markdown copy."""

    ROUTES = {"/": "/index.md", "/work": "/work.md"}
    SHELL = (
        '<head><link rel="canonical" href="https://www.hihelloreid.com/" />'
        '<meta property="og:url" content="https://www.hihelloreid.com/" /></head>'
    )

    def test_head_link_for_known_route(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", self.ROUTES)
        out = _inject_route_meta(self.SHELL, "work/")
        assert '<link rel="alternate" type="text/markdown" href="https://www.hihelloreid.com/work.md" />' in out

    def test_root_points_at_index_md(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", self.ROUTES)
        assert "https://www.hihelloreid.com/index.md" in _inject_route_meta(self.SHELL, "")

    def test_unknown_route_gets_no_alternate(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", self.ROUTES)
        assert 'rel="alternate"' not in _inject_route_meta(self.SHELL, "nope")

    def test_link_header_on_html(self, monkeypatch):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", self.ROUTES)
        with app_module.app.test_request_context("/work"):
            res = app_module._add_llms_link_header(
                app_module.Response("<html></html>", mimetype="text/html")
            )
        assert '</work.md>; rel="alternate"; type="text/markdown"' in res.headers.getlist("Link")

    def test_no_alternate_header_on_downloads(self, monkeypatch, client):
        monkeypatch.setattr(app_module, "MARKDOWN_ROUTES", self.ROUTES)
        res = client.get("/api/download/pdf", headers={"User-Agent": "GPTBot/1.0"})
        assert not any("alternate" in h for h in res.headers.getlist("Link"))

    def test_markdown_mimetype_registered(self):
        assert mimetypes.guess_type("work.md")[0] == "text/markdown"



class TestAgentSurfaceRouting:
    """RC1-830: tracked /docs downloads and real 404s for machine probes."""

    @pytest.mark.parametrize(
        "path",
        ["openapi.json", ".well-known/agent-card.json", "nope.md", "x/feed.xml", "a.txt", "old.pdf"],
    )
    def test_machine_paths(self, path):
        assert app_module._is_machine_path(path)

    @pytest.mark.parametrize("path", ["", "work", "projects/launch-planner", "projects/x/"])
    def test_html_routes_are_not_machine_paths(self, path):
        assert not app_module._is_machine_path(path)

    def test_unknown_machine_path_is_404(self, monkeypatch):
        monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: None)
        with app_module.app.test_request_context("/openapi.json"):
            res = app_module._spa_response("openapi.json")
        assert res.status_code == 404

    def test_docs_pdf_goes_through_tracked_download(self, monkeypatch):
        rows = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: rows.append(q) if "download_logs" in q else None
        )
        monkeypatch.setattr(app_module, "_send_download_alert", lambda *a, **k: None)
        with app_module.app.test_request_context(
            "/docs/reidcollins.pdf", headers={"User-Agent": "GPTBot/1.0"}
        ):
            res = app_module._spa_response("docs/reidcollins.pdf")
            res = app_module._add_llms_link_header(res)
        assert res.status_code == 200
        assert len(rows) == 1
        assert app_module.LLMS_TXT_LINK in res.headers.getlist("Link")

    def test_tracked_doc_formats(self):
        assert app_module.TRACKED_DOC_FORMATS == {
            "docs/reidcollins.pdf": "pdf",
            "docs/reidcollins.docx": "docx",
        }

    def test_other_docs_files_logged_as_server_views(self, monkeypatch):
        executed = []
        monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: executed.append(p))
        with app_module.app.test_request_context("/docs/reidcollins.txt", headers={"User-Agent": "X"}):
            app_module._log_spa_request(
                "docs/reidcollins.txt", "docs/reidcollins.txt", app_module.Response("")
            )
        assert executed[0][0] == "/docs/reidcollins.txt"



class TestAgentKindLogging:
    """RC1-832: agent kind and self-reported name on event rows."""

    BASIS = "BasisLabsTalentMonitor/1.0 (public professional page change monitoring)"

    def test_download_row_records_kind_and_name(self, client, monkeypatch):
        rows = []
        monkeypatch.setattr(
            app_module, "_db_execute", lambda q, p=None: rows.append(p) if "download_logs" in q else None
        )
        monkeypatch.setattr(app_module, "_send_download_alert", lambda *a, **k: None)
        client.get("/api/download/pdf", headers={"User-Agent": self.BASIS})
        assert rows[-1][9:] == ["sourcing", "BasisLabsTalentMonitor/1.0"]

    def test_server_page_row_records_assistant(self, monkeypatch):
        rows = TestServerPageLogging._log(
            None, monkeypatch, "work", None,
            "Mozilla/5.0 AppleWebKit/537.36 (KHTML, like Gecko); compatible; ChatGPT-User/1.0; +https://openai.com/bot",
        )
        assert rows[0][11:] == ["assistant", "ChatGPT-User/1.0"]
