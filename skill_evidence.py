"""Where each technical skill is named in the resume and project write-ups
(RC1-848).

Given only the Technical Skills section, the chat model filled in an employer
by guessing ("he used Okta at Zeta Global"), even when told not to. This list
is computed from the text, so the model reads the answer instead of inferring
it. It only ever reports what the corpus names: a skill with no employer or
project beside it is still a real skill, and the bot says so (Reid's call). Its
line offers related skills instead, so the bot has something true to add.
"""

import re
from functools import lru_cache

SKILL_LINES = (
    "Languages",
    "Cloud & Infrastructure",
    "Identity",
    "Data",
    "Observability",
    "Developer Tools",
)
HEADING = "SKILL FACTS"
QUESTION_HEADING = "SKILL FACTS FOR THIS QUESTION"
ALIASES = {"PostgreSQL": {"Postgres"}}

_EMPLOYER_LINE = re.compile(r"^(?P<name>[^•\n]+?) — .+ — \d{4}–\d{4}$")
_PROJECT_LINE = re.compile(r"^Project: (?P<name>.+?)(?: — .+)? \[(?P<slug>[^\]]+)\]$")


def _skill_groups(resume: str) -> list[list[str]]:
    """The technical skills, grouped by their line in the resume."""
    groups = []
    for line in resume.partition("TECHNICAL SKILLS")[2].splitlines():
        label, sep, items = line.partition(": ")
        if sep and label in SKILL_LINES:
            groups.append([s.strip() for s in re.split(r"[,()]", items) if s.strip()])
    return groups


def _employer_text(resume: str) -> dict[str, str]:
    section = resume.partition("PROFESSIONAL EXPERIENCE")[2].partition("TECHNICAL SKILLS")[0]
    text: dict[str, str] = {}
    employer = None
    for line in section.splitlines():
        header = _EMPLOYER_LINE.match(line)
        if header:
            employer = header["name"].partition(" (")[0]
            text[employer] = ""
        elif employer:
            # A clause about a personal rebuild is not work done there.
            clauses = [c for c in line.split(";") if "personal" not in c]
            text[employer] += ";".join(clauses) + "\n"
    return text


def _project_technologies(projects: str) -> dict[str, str]:
    text: dict[str, str] = {}
    project = None
    for line in projects.splitlines():
        header = _PROJECT_LINE.match(line)
        if header:
            project = header["name"]
        elif project and line.startswith("Technologies: "):
            text[project] = text.get(project, "") + line + "\n"
    return text


def _names(text: str, skill: str) -> bool:
    # "ECS/Fargate" and "OIDC SSO" also match their first word on its own.
    first = re.split(r"[ /]", skill)[0]
    terms = {skill, first} if first.isupper() and first != "AWS" else {skill}
    terms |= ALIASES.get(skill, set())
    return any(re.search(rf"(?<!\w){re.escape(t)}(?!\w)", text, re.IGNORECASE) for t in terms)


@lru_cache(maxsize=2)  # the corpus only changes on a deploy or a local edit
def _facts(resume: str, projects: str) -> dict[str, str]:
    employers = _employer_text(resume)
    technologies = _project_technologies(projects)
    facts: dict[str, str] = {}
    for group in _skill_groups(resume):
        for skill in group:
            at = [name for name, text in employers.items() if _names(text, skill)]
            used = [name for name, text in technologies.items() if _names(text, skill)]
            parts = ["Reid has this skill."]
            if at:
                parts.append(f"Used at: {', '.join(at)}.")
            if used:
                parts.append(f"Used in projects: {', '.join(used)}.")
            if not at and not used:
                related = [s for s in group if s != skill][:4]
                parts.append(f"Related skills he also has: {', '.join(related)}.")
            facts[skill] = " ".join(parts)
    return facts


def _block(heading: str, facts: dict[str, str]) -> str:
    return "\n".join([f"{heading}:", *(f"- {s}: {fact}" for s, fact in facts.items())])


def skill_evidence(resume: str, projects: str) -> str:
    """The facts for every technical skill."""
    return _block(HEADING, _facts(resume, projects))


def skill_evidence_for(question: str, resume: str, projects: str) -> str:
    """The facts for the skills a question names, or "" when it names none.
    Repeated at the end of the prompt, where the model follows them best."""
    asked = {s: f for s, f in _facts(resume, projects).items() if _names(question, s)}
    return _block(QUESTION_HEADING, asked) if asked else ""
