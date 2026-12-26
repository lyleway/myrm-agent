"""YAML-facing schema for one subagent definition, validated before conversion to SubagentConfig.

Unknown keys are rejected by StrictSchema. A misspelled key must fail validation: silently dropping
``tools`` would leave the allowlist unset, which means inherit every parent tool.

[INPUT]
- .strategic_advisor_schema::StrictSchema, StrategicAdvisorySchema, StrategicIdentitySchema, StrategicOutputProtocolSchema, StrategicScopeSchema, compile_strategic_advisor_prompt, validate_strategic_readonly_safety (POS: 4-section schema and compiler for strategic advisor subagents)

[OUTPUT]
- SubagentConfigSchema: Pydantic model for one YAML subagent definition. ``tools`` is None when unset (inherit every parent tool) and an empty list when explicitly empty (no parent tool).

[POS]
Validation layer between raw YAML dicts and SubagentConfig. Consumed by SubagentConfigLoader.
"""

from __future__ import annotations

import re

from pydantic import Field, field_validator, model_validator

from .strategic_advisor_schema import (
    StrategicAdvisorySchema,
    StrategicIdentitySchema,
    StrategicOutputProtocolSchema,
    StrategicScopeSchema,
    StrictSchema,
    compile_strategic_advisor_prompt,
    validate_strategic_readonly_safety,
)

_TOOL_NAME_PATTERN = re.compile(r"^[a-zA-Z][a-zA-Z0-9_]*$")
_MAX_SYSTEM_PROMPT_LENGTH = 10000  # 10K chars


class SubagentConfigSchema(StrictSchema):
    """Pydantic schema for validating YAML subagent configuration.

    Provides strict validation beyond SubagentConfig dataclass.
    Supports both traditional subagent configs and 4-section strategic advisor schemas.
    """

    name: str = Field(min_length=1, max_length=100)
    description: str = Field(default="", max_length=1000)
    display_name: str = Field(default="", max_length=200)
    theme_color: str = Field(default="", max_length=20, pattern=r"^(|blue|green|purple|orange|pink|cyan|amber|red)$")
    model: str | None = Field(default=None, max_length=200)
    # None (key absent or null) inherits every parent tool; [] is an explicit empty allowlist.
    tools: list[str] | None = Field(default=None)
    disallowed_tools: list[str] = Field(default_factory=list)
    system_prompt: str = Field(default="")
    config: dict[str, object] = Field(default_factory=dict)

    # 4-section strategic advisor schema fields
    identity: StrategicIdentitySchema | None = None
    scope: StrategicScopeSchema | None = None
    advisory_principles: list[str] | None = None
    output_protocol: StrategicOutputProtocolSchema | None = None
    advisory: StrategicAdvisorySchema | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        if not v.replace("_", "").replace("-", "").isalnum():
            raise ValueError(f"Invalid name '{v}': must be alphanumeric with _ or -")
        return v

    @field_validator("tools", "disallowed_tools")
    @classmethod
    def validate_tool_names(cls, v: list[str] | None) -> list[str] | None:
        for tool_name in v or ():
            if not _TOOL_NAME_PATTERN.match(tool_name):
                raise ValueError(f"Invalid tool name '{tool_name}': must match {_TOOL_NAME_PATTERN.pattern}")
        return v

    @field_validator("system_prompt")
    @classmethod
    def validate_system_prompt(cls, v: str) -> str:
        if len(v) > _MAX_SYSTEM_PROMPT_LENGTH:
            raise ValueError(f"System prompt too long: {len(v)} > {_MAX_SYSTEM_PROMPT_LENGTH}")
        return v

    @model_validator(mode="after")
    def validate_and_compile_advisory(self) -> SubagentConfigSchema:
        has_advisory_fields = (
            self.advisory is not None or self.identity is not None or self.advisory_principles is not None
        )
        if has_advisory_fields:
            if self.advisory is None:
                if self.identity is None:
                    raise ValueError("Strategic advisor requires 'identity' section with role and description")
                if not self.advisory_principles:
                    raise ValueError("Strategic advisor requires 'advisory_principles' with at least 1 principle")
                scope = self.scope or StrategicScopeSchema()
                output_proto = self.output_protocol or StrategicOutputProtocolSchema()
                self.advisory = StrategicAdvisorySchema(
                    identity=self.identity,
                    scope=scope,
                    advisory_principles=self.advisory_principles,
                    output_protocol=output_proto,
                )

            if not self.description and self.advisory.identity.description:
                self.description = self.advisory.identity.description

            # Top-level tools wins when present (even []); scope.tools fills it only when undeclared, even as [].
            if self.tools is None and self.advisory.scope.tools is not None:
                self.tools = list(self.advisory.scope.tools)
            if not self.disallowed_tools and self.advisory.scope.disallowed_tools:
                self.disallowed_tools = list(self.advisory.scope.disallowed_tools)
            # An inherited allowlist would dodge the read-only check below, so an advisor must name its tools.
            if self.tools is None:
                raise ValueError("Strategic advisor requires an explicit 'tools' allowlist in scope or at top level")

            validate_strategic_readonly_safety(self.advisory.scope, self.tools)

            if not self.system_prompt:
                self.system_prompt = compile_strategic_advisor_prompt(self.advisory)

        if not self.system_prompt or len(self.system_prompt.strip()) < 10:
            raise ValueError("system_prompt must be at least 10 characters")
        if not self.description:
            raise ValueError("description is required and must not be empty")

        return self
