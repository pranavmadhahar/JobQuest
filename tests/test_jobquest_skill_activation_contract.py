from pathlib import Path


SKILL_PATH = Path(__file__).resolve().parents[1] / ".agents" / "skills" / "jobquest" / "SKILL.md"


def _invocation_policy() -> str:
    text = SKILL_PATH.read_text(encoding="utf-8")
    heading = "### Skill invocation and task boundary"
    assert heading in text
    return text.split(heading, 1)[1].split("\n## ", 1)[0]


def test_bare_shortcut_only_activates_and_waits_for_a_workflow() -> None:
    policy = _invocation_policy().lower()

    assert "without an explicit workflow or task" in policy
    assert "ask which workflow the user wants" in policy
    assert "stop and wait for the next instruction" in policy
    for operation in ("discovery", "assessment", "postgresql", "google sheets", "excel", "gmail"):
        assert operation in policy
    assert "do not ask again what workflow they want or request confirmation for every internal step" in policy


def test_activation_does_not_authorize_candidate_data_or_tool_access() -> None:
    policy = _invocation_policy().lower()

    assert "do not read candidate configuration, preferences, resumes, or tracker data" in policy
    assert "invoke jobquest tools, scripts, providers, or integrations" in policy
