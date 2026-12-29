"""Unit tests for the browser domain skills response mapping. No server or network required."""

from __future__ import annotations

from myrm_agent_harness.toolkits.browser.domain_skills import DomainSkillManifest, DomainTool

from app.api.browser_domain_skills.router import DomainSkillResponse, _manifest_to_response


def test_manifest_maps_to_response() -> None:
    tool = DomainTool(
        name="echo",
        description="Echo back",
        args={"msg": {"type": "string", "required": "true"}},
        returns_description="echoed message",
    )
    manifest = DomainSkillManifest(
        id="test-skill",
        name="Test Skill",
        domains=("test.com", "*.test.com"),
        python_tools={"echo": tool},
    )

    resp = _manifest_to_response(manifest)
    assert isinstance(resp, DomainSkillResponse)
    assert resp.id == "test-skill"
    assert resp.domains == ["test.com", "*.test.com"]
    assert resp.python_tools["echo"].args == {"msg": {"type": "string", "required": "true"}}
    assert resp.python_tools["echo"].returns_description == "echoed message"
