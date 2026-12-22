"""RC1-848: every chat and /api/ask answer sees the full resume, exactly once,
and the hallucination judge sees the same text."""

import contextlib
from pathlib import Path
from types import SimpleNamespace

import pytest

import app as app_module
from skill_evidence import HEADING, QUESTION_HEADING, skill_evidence, skill_evidence_for

DATA = Path(__file__).resolve().parent.parent / "src" / "data"
RESUME = (DATA / "resume-prompt.txt").read_text()
PROJECTS = (DATA / "projects-prompt.txt").read_text()


class FakeIndex:
    def __init__(self):
        self.queries = []

    def query(self, **kwargs):
        self.queries.append(kwargs)
        match = SimpleNamespace(metadata={"text": "project chunk", "source": "project"}, score=0.9)
        return SimpleNamespace(matches=[match])


@pytest.fixture
def env(monkeypatch):
    systems, groundings = [], []

    def create(**kwargs):
        systems.append(kwargs["system"])
        return SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")])

    @contextlib.contextmanager
    def rag_prompt(_query, context, extra_tags=None):
        groundings.append(context)
        yield

    index = FakeIndex()
    monkeypatch.setattr(app_module, "anthropic_client", SimpleNamespace(messages=SimpleNamespace(create=create)))
    monkeypatch.setattr(app_module, "rag_prompt", rag_prompt)
    monkeypatch.setattr(app_module, "_resume_index", index)
    monkeypatch.setattr(app_module, "_embed", lambda texts: [[0.0]] * len(texts))
    monkeypatch.setattr(app_module, "_resume_chunks_list", ["r"] * 10)
    monkeypatch.setattr(app_module, "_corpus_chunk_count", 14)
    monkeypatch.setattr(app_module, "_ask_model_calls_last_24h", lambda: 0)
    monkeypatch.setattr(app_module, "_db_execute", lambda *_a, **_k: None)
    return SimpleNamespace(systems=systems, groundings=groundings, index=index)


def _ask(client):
    return client.get("/api/ask", query_string={"q": "Has Reid worked with Okta?"})


def _chat(client):
    return client.post("/api/chat", json={"message": "Has Reid worked with Okta?", "sessionId": "rc1-848"})


@pytest.mark.parametrize("send", [_ask, _chat], ids=["ask", "chat"])
def test_model_and_judge_both_get_the_full_resume_once(client, env, send):
    assert send(client).status_code == 200
    for text in (env.systems[0], env.groundings[0]):
        assert text.count(RESUME) == 1
        assert "project chunk" in text


@pytest.mark.parametrize("send", [_ask, _chat], ids=["ask", "chat"])
def test_retrieval_covers_projects_only(client, env, send):
    send(client)
    query = env.index.queries[0]
    assert query["filter"] == {"source": {"$eq": "project"}}
    # 14 corpus chunks less 10 resume chunks: never ask for more than exist.
    assert query["top_k"] == 4


@pytest.mark.parametrize("send", [_ask, _chat], ids=["ask", "chat"])
def test_index_outage_does_not_send_the_resume_twice(client, env, monkeypatch, send):
    monkeypatch.setattr(app_module, "_resume_index", None)
    send(client)
    for text in (env.systems[0], env.groundings[0]):
        assert text.count(RESUME) == 1
        assert PROJECTS in text


@pytest.mark.parametrize("send", [_ask, _chat], ids=["ask", "chat"])
def test_model_and_judge_both_get_the_skill_list(client, env, send):
    send(client)
    for text in (env.systems[0], env.groundings[0]):
        assert text.count(f"{HEADING}:") == 1
        # The skill the question names is repeated last.
        last = text.rpartition(f"{QUESTION_HEADING}:")[2]
        assert last.strip().startswith("- Okta: Reid has this skill.")
        assert last.strip().count("\n") == 0


@pytest.fixture(scope="module")
def evidence():
    lines = skill_evidence(RESUME, PROJECTS).splitlines()[1:]
    return dict(line[2:].split(": ", 1) for line in lines)


def test_okta_is_credited_to_projects_and_no_employer(evidence):
    assert "Used at" not in evidence["Okta"]
    assert "Program Copilot" in evidence["Okta"]


def test_skill_named_under_an_employer_is_credited_to_it(evidence):
    assert "Used at: Zeta Global." in evidence["Athena"]


def test_skill_named_nowhere_else_is_still_listed(evidence):
    assert evidence["Ruby"] == (
        "Reid has this skill. Related skills he also has: Python, Perl, Bash."
    )


def test_personal_rebuild_clause_is_not_employer_work(evidence):
    """The Zeta incident bullet ends "later rebuilt ... as a live personal
    system with Datadog": that is not Datadog work at Zeta."""
    assert "Used at" not in evidence["Datadog"]


def test_every_technical_skill_is_listed(evidence):
    for skill in ("Python", "SageMaker", "SCIM provisioning", "PostgreSQL", "Grafana", "n8n"):
        assert skill in evidence
    assert len(evidence) >= 35


def test_question_without_a_skill_adds_no_question_facts():
    assert skill_evidence_for("Where did Reid go to college?", RESUME, PROJECTS) == ""


def test_question_naming_two_skills_gets_exactly_those_two():
    lines = skill_evidence_for("Has Reid used Athena and Bash?", RESUME, PROJECTS).splitlines()
    assert [line.split(":")[0] for line in lines[1:]] == ["- Bash", "- Athena"]
