from pathlib import Path

from app.services.prompts import PROMPT_VERSION, build_user_prompt, prompt_version_for


def test_prompts_are_versioned_and_external_to_gateway():
    assert PROMPT_VERSION.startswith("parliament-prompts-v")
    assert prompt_version_for("vote") == f"{PROMPT_VERSION}:vote"
    prompt = build_user_prompt("vote", {"agent": {"name": "测试"}, "motion": "是否执行？"})
    assert "秘密投票" in prompt

    gateway_source = (Path(__file__).resolve().parents[1] / "app" / "services" / "model_gateway.py").read_text(encoding="utf-8")
    assert "def _build_user_prompt" in gateway_source
    assert "return build_user_prompt(purpose, payload)" in gateway_source
