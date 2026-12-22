"""RC1-845: saved answers for the /api/ask links the site publishes."""

import json
import re
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import unquote_plus

import pytest

import app as app_module

ROOT = Path(__file__).resolve().parent.parent
SAVED = json.loads((ROOT / "src" / "data" / "ask-answers.json").read_text(encoding="utf-8"))
AWS_QUESTION = "What AWS services has Reid run in production?"
QUESTIONS = [entry["question"] for entry in SAVED["answers"]]


def _published_questions() -> set[str]:
    pages = [ROOT / "index.html", *(ROOT / "public").rglob("*.txt"), *(ROOT / "public").rglob("*.md")]
    pages += [*(ROOT / "src").rglob("*.ts"), *(ROOT / "src").rglob("*.tsx")]
    text = "\n".join(p.read_text(encoding="utf-8") for p in pages)
    return {unquote_plus(q) for q in re.findall(r"/api/ask\?q=([^\s\"'<>)&`]+)", text)}


@pytest.fixture
def no_model(monkeypatch):
    """Any model call, retrieval, or cap check fails the test."""
    rows: list = []

    def forbidden(*_args, **_kwargs):
        pytest.fail("a saved answer must not reach the model path")

    messages = SimpleNamespace(create=forbidden)
    monkeypatch.setattr(app_module, "anthropic_client", SimpleNamespace(messages=messages))
    monkeypatch.setattr(app_module, "_retrieve_context", forbidden)
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", forbidden)
    monkeypatch.setattr(
        app_module,
        "_db_execute",
        lambda q, p=None: rows.append(p) if "ask_logs" in q else None,
    )
    return rows


def test_every_published_link_has_a_saved_answer():
    published = _published_questions()
    assert len(published) >= 2
    missing = {q for q in published if app_module._ask_key(q) not in app_module.ASK_SAVED_ANSWERS}
    assert not missing, f"published /api/ask links without a saved answer: {missing}"


def test_answers_were_approved_against_the_current_corpus():
    current = app_module._corpus_hash()
    assert SAVED["approved_corpus_sha256"] == current, (
        "The resume or project text changed since the saved /api/ask answers were "
        "approved. Re-read src/data/ask-answers.json against the new text, get Reid's "
        f"approval for any edit, then set approved_corpus_sha256 to {current}"
    )


@pytest.mark.parametrize("entry", SAVED["answers"], ids=QUESTIONS)
def test_answers_are_short_plain_text(entry):
    assert len(entry["answer"].split()) <= 150
    assert not re.search(r"\*\*|`|\u2014|^#", entry["answer"], re.MULTILINE)


def test_every_aws_service_named_is_in_the_resume():
    resume = (ROOT / "src" / "data" / "resume-prompt.txt").read_text(encoding="utf-8")
    text = app_module.ASK_SAVED_ANSWERS[app_module._ask_key(AWS_QUESTION)]
    bullets = [line[2:].split(":")[0] for line in text.splitlines() if line.startswith("- ")]
    services = [s for b in bullets for s in re.split(r", | and |/", b)]
    assert len(services) == 11
    assert [s for s in services if s not in resume] == []


@pytest.mark.parametrize("entry", SAVED["answers"], ids=QUESTIONS)
def test_saved_question_skips_the_model(client, no_model, entry):
    res = client.get("/api/ask", query_string={"q": entry["question"]})
    assert res.status_code == 200
    assert res.mimetype == "text/plain"
    body = res.get_data(as_text=True)
    assert body == f"{entry['answer']}\n\n{app_module.ASK_SOURCE_LINE}\n"
    assert no_model[-1][2:] == [entry["question"], None, 200, "GET", True, entry["answer"]]


def test_match_ignores_case_and_outer_spaces_and_works_by_post(client, no_model):
    res = client.post("/api/ask", json={"q": "  what does REID do?  "})
    assert res.status_code == 200
    assert no_model[-1][5:7] == ["POST", True]


def test_saved_answer_works_without_a_model_client(client, no_model, monkeypatch):
    monkeypatch.setattr(app_module, "anthropic_client", None)
    assert client.get("/api/ask", query_string={"q": AWS_QUESTION}).status_code == 200


def test_saved_answers_still_count_toward_the_per_ip_limit(client, no_model):
    app_module.limiter.enabled = True
    try:
        app_module.limiter.reset()
        codes = [
            client.get("/api/ask", query_string={"q": AWS_QUESTION}).status_code
            for _ in range(11)
        ]
    finally:
        app_module.limiter.reset()
        app_module.limiter.enabled = False
    assert codes == [200] * 10 + [429]


def test_role_still_wins_over_a_saved_question(client, no_model, monkeypatch):
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: 0)
    monkeypatch.setattr(app_module, "_ask_fit_card", lambda role: f"Role fit: {role}")
    res = client.post("/api/ask", json={"q": AWS_QUESTION, "role": "Engineer"})
    assert res.get_data(as_text=True).startswith("Role fit: Engineer")
    assert no_model[-1][6] is False


def test_the_cap_query_excludes_saved_rows(monkeypatch):
    seen: list[str] = []

    class Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *_exc):
            return False

        def execute(self, sql):
            seen.append(sql)

        def fetchone(self):
            return (3,)

    pool = SimpleNamespace(
        getconn=lambda: SimpleNamespace(cursor=Cursor), putconn=lambda _conn: None
    )
    monkeypatch.setattr(app_module, "_get_pool", lambda: pool)
    assert app_module._ask_model_calls_last_24h() == 3
    assert "saved IS NOT TRUE" in seen[0]
