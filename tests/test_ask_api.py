"""RC1-825: GET /api/ask, the read-only agent endpoint."""

from types import SimpleNamespace

import pytest

import app as app_module


def _text_response(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)])


def _fit_card_response():
    return SimpleNamespace(
        content=[
            SimpleNamespace(
                type="tool_use",
                name="render_fit_card",
                input={
                    "role_title": "Solutions Engineer",
                    "verdict": "good",
                    "verdict_label": "Good fit, some gaps",
                    "strengths": ["API integrations across 100+ clients"],
                    "transferable": [],
                    "gaps": ["Accounting domain"],
                    "summary": "Strong integration background; accounting is new.",
                },
            )
        ]
    )


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.response, Exception):
            raise self.response
        return self.response


@pytest.fixture
def env(monkeypatch):
    rows = []
    fake = FakeMessages(_text_response("Reid ran ECS/Fargate and Lambda in production."))
    monkeypatch.setattr(app_module, "anthropic_client", SimpleNamespace(messages=fake))
    monkeypatch.setattr(app_module, "_retrieve_context", lambda *a, **k: "resume context")
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: 0)
    monkeypatch.setattr(
        app_module,
        "_db_execute",
        lambda q, p=None: rows.append(p) if "ask_logs" in q else None,
    )
    return SimpleNamespace(fake=fake, rows=rows)


def test_question_returns_plain_text_with_source_link(client, env):
    res = client.get("/api/ask?q=What AWS has he used?", headers={"User-Agent": "AgentX/1.0"})
    assert res.status_code == 200
    assert res.mimetype == "text/plain"
    body = res.get_data(as_text=True)
    assert body.startswith("Reid ran ECS/Fargate")
    assert app_module.ASK_SOURCE_LINE in body
    assert env.rows[-1] == [
        "127.0.0.1", "AgentX/1.0", "What AWS has he used?", None, 200, "GET", False,
        "Reid ran ECS/Fargate and Lambda in production.",
    ]


def test_question_call_has_no_tools_and_agent_note(client, env):
    client.get("/api/ask?q=hello there")
    call = env.fake.calls[0]
    assert "tools" not in call
    assert call["system"].startswith(app_module.ASK_AGENT_NOTE)
    assert call["max_tokens"] == app_module.ASK_MAX_TOKENS


def test_role_returns_text_fit_card(client, env):
    env.fake.response = _fit_card_response()
    res = client.get("/api/ask", query_string={"role": "Solutions Engineer at an AI startup"})
    assert res.status_code == 200
    body = res.get_data(as_text=True)
    assert "Role fit: Good fit, some gaps for Solutions Engineer" in body
    assert "Gaps:\n- Accounting domain" in body
    assert "Transferable:\n- None listed" in body
    assert env.fake.calls[0]["tools"] == [app_module.FIT_CARD_TOOL]
    assert env.rows[-1][3] == "Solutions Engineer at an AI startup"


@pytest.mark.parametrize(
    "query",
    [
        {},
        {"q": "   "},
        {"q": "x" * (app_module.ASK_MAX_QUESTION_CHARS + 1)},
        {"role": "x" * (app_module.MATCH_MAX_CHARS + 1)},
    ],
)
def test_bad_input_is_400_without_model_call(client, env, query):
    res = client.get("/api/ask", query_string=query)
    assert res.status_code == 400
    assert "error" in res.json
    assert env.fake.calls == []
    assert env.rows[-1][4] == 400


def test_daily_cap_returns_429_without_model_call(client, env, monkeypatch):
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: app_module.ASK_DAILY_CAP)
    res = client.get("/api/ask?q=anything")
    assert res.status_code == 429
    assert env.fake.calls == []
    assert env.rows[-1][4] == 429


def test_unreadable_cap_fails_closed(client, env, monkeypatch):
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: None)
    res = client.get("/api/ask?q=anything")
    assert res.status_code == 503
    assert env.fake.calls == []


def test_model_failure_is_502_and_logged(client, env):
    env.fake.response = RuntimeError("overloaded")
    res = client.get("/api/ask?q=anything")
    assert res.status_code == 502
    assert env.rows[-1][4] == 502
    assert env.rows[-1][7] is None


def test_unconfigured_client_is_503(client, env, monkeypatch):
    monkeypatch.setattr(app_module, "anthropic_client", None)
    res = client.get("/api/ask?q=anything")
    assert res.status_code == 503


def test_per_ip_rate_limit(client, env):
    app_module.limiter.enabled = True
    try:
        app_module.limiter.reset()
        codes = [client.get("/api/ask?q=hi").status_code for _ in range(11)]
    finally:
        app_module.limiter.reset()
        app_module.limiter.enabled = False
    assert codes[:10] == [200] * 10
    assert codes[10] == 429


# --- RC1-830 -----------------------------------------------------------------


def test_head_makes_no_model_call_and_logs_head(client, env, monkeypatch):
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: pytest.fail("cap checked on HEAD"))
    res = client.head("/api/ask?q=anything")
    assert res.status_code == 200
    assert env.fake.calls == []
    assert env.rows[-1][4:] == [200, "HEAD", False, None]


def test_head_is_exempt_from_the_per_ip_limit(client, env):
    app_module.limiter.enabled = True
    try:
        app_module.limiter.reset()
        codes = [client.head("/api/ask?q=hi").status_code for _ in range(15)]
    finally:
        app_module.limiter.reset()
        app_module.limiter.enabled = False
    assert set(codes) == {200}


def test_post_long_role_returns_fit_card(client, env):
    env.fake.response = _fit_card_response()
    res = client.post("/api/ask", json={"role": "x" * app_module.MATCH_MAX_CHARS})
    assert res.status_code == 200
    assert "Role fit: Good fit, some gaps" in res.get_data(as_text=True)
    assert env.rows[-1][5] == "POST"


def test_post_question(client, env):
    res = client.post("/api/ask", json={"q": "What AWS has he used?"})
    assert res.status_code == 200
    assert env.fake.calls[0]["messages"][0]["content"] == "What AWS has he used?"


def test_role_wins_when_both_sent(client, env):
    env.fake.response = _fit_card_response()
    res = client.post("/api/ask", json={"q": "hi", "role": "Solutions Engineer"})
    assert "Role fit:" in res.get_data(as_text=True)


@pytest.mark.parametrize("body", ["not json", "[1, 2]"])
def test_post_non_object_body_is_400(client, env, body):
    res = client.post("/api/ask", data=body, content_type="application/json")
    assert res.status_code == 400
    assert env.fake.calls == []


def test_post_oversized_role_is_400(client, env):
    res = client.post("/api/ask", json={"role": "x" * (app_module.MATCH_MAX_CHARS + 1)})
    assert res.status_code == 400


def test_get_role_over_get_limit_points_to_post(client, env):
    res = client.get("/api/ask", query_string={"role": "x" * (app_module.ASK_MAX_GET_ROLE_CHARS + 1)})
    assert res.status_code == 400
    assert "POST" in res.json["error"]
    assert env.fake.calls == []


def test_get_role_at_limit_is_accepted(client, env):
    env.fake.response = _fit_card_response()
    res = client.get("/api/ask", query_string={"role": "x" * app_module.ASK_MAX_GET_ROLE_CHARS})
    assert res.status_code == 200


def test_get_role_limit_fits_gunicorns_request_line():
    # Worst common case: every character percent-encoded (3 bytes each).
    line = f"GET /api/ask?role={'%2C' * app_module.ASK_MAX_GET_ROLE_CHARS} HTTP/1.1"
    assert len(line) <= 4094
