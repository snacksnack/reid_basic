"""RC1-833: /openapi.json describes /api/ask and matches what ask() enforces."""

from openapi_spec_validator import validate

import app as app_module


def _spec():
    return app_module._openapi_spec()


def test_spec_is_valid_openapi_3_1():
    spec = _spec()
    assert spec["openapi"] == "3.1.0"
    validate(spec)  # raises on any schema violation


def test_documents_get_post_and_head():
    ops = _spec()["paths"]["/api/ask"]
    assert set(ops) == {"get", "post", "head"}
    assert _spec()["security"] == []


def test_limits_match_the_handler():
    spec = _spec()
    get_params = {p["name"]: p["schema"] for p in spec["paths"]["/api/ask"]["get"]["parameters"]}
    assert get_params["q"]["maxLength"] == app_module.ASK_MAX_QUESTION_CHARS
    assert get_params["role"]["maxLength"] == app_module.ASK_MAX_GET_ROLE_CHARS
    body = spec["components"]["schemas"]["AskRequest"]["properties"]
    assert body["q"]["maxLength"] == app_module.ASK_MAX_QUESTION_CHARS
    assert body["role"]["maxLength"] == app_module.MATCH_MAX_CHARS
    too_many = spec["paths"]["/api/ask"]["get"]["responses"]["429"]["description"]
    assert app_module.ASK_RATE_LIMIT in too_many
    assert str(app_module.ASK_DAILY_CAP) in too_many


def test_documented_limits_are_enforced(client, monkeypatch):
    # The spec's numbers are the handler's numbers: one over each is a 400.
    monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: None)
    over_q = "x" * (app_module.ASK_MAX_QUESTION_CHARS + 1)
    over_get_role = "x" * (app_module.ASK_MAX_GET_ROLE_CHARS + 1)
    over_post_role = "x" * (app_module.MATCH_MAX_CHARS + 1)
    assert client.get("/api/ask", query_string={"q": over_q}).status_code == 400
    assert client.get("/api/ask", query_string={"role": over_get_role}).status_code == 400
    assert client.post("/api/ask", json={"role": over_post_role}).status_code == 400


def test_route_serves_json_and_logs(client, monkeypatch):
    rows = []
    monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: rows.append(p) if "page_views" in q else None)
    res = client.get("/openapi.json", headers={"User-Agent": "GPTBot/1.0"})
    assert res.status_code == 200
    assert res.mimetype == "application/json"
    assert res.json["paths"]["/api/ask"]
    assert rows[0][0] == "/openapi.json"


def test_ask_responses_link_the_spec(client, monkeypatch):
    monkeypatch.setattr(app_module, "_db_execute", lambda q, p=None: None)
    res = client.head("/api/ask?q=hi")
    assert app_module.OPENAPI_LINK in res.headers.getlist("Link")
