"""Bounded inputs and outputs for authoring one recruitment capability."""

import json
import uuid
from typing import Annotated

from pydantic import AnyHttpUrl, Field, JsonValue, StringConstraints, model_validator

from app.schemas.recruitment import Contract, Revision

ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
DescriptionText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=250)]
ExclusionText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=140)]
SourceKey = Annotated[str, StringConstraints(min_length=1, max_length=80, pattern=r"^[a-zA-Z0-9_-]+$")]


class SkillPlan(Contract):
    summary: DescriptionText
    trigger: DescriptionText
    exclude_when: list[ExclusionText] = Field(default_factory=list, max_length=2)
    steps: list[ShortText] = Field(min_length=1, max_length=8)
    result_rules: list[ShortText] = Field(min_length=1, max_length=8)
    checks: list[ShortText] = Field(min_length=1, max_length=5)


class ToolSample(Contract):
    label: ShortText
    arguments: dict[str, JsonValue]
    expected: dict[str, JsonValue] = Field(min_length=1)


RuleName = Annotated[str, StringConstraints(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]{0,47}$")]


class AuthoredToolInput(Contract):
    input_key: RuleName
    data_contract: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
    dataset: dict[str, JsonValue] = Field(min_length=1)
    samples: list[ToolSample] = Field(min_length=2, max_length=5)

    @model_validator(mode="after")
    def validate_material(self):
        material = {"dataset": self.dataset, "samples": [sample.model_dump() for sample in self.samples]}
        if len(json.dumps(material, ensure_ascii=False, allow_nan=False).encode()) > 64_000:
            raise ValueError("工具数据和样例合计不能超过 64 KB")
        identifiers = set()
        for sample in self.samples:
            identifier = sample.arguments.get(self.input_key)
            if set(sample.arguments) != {self.input_key} or not isinstance(identifier, str) or not 1 <= len(identifier) <= 120:
                raise ValueError("每个样例都要提供唯一字符串单号")
            identifiers.add(identifier)
        if len(identifiers) != len(self.samples) or len({sample.label for sample in self.samples}) != len(self.samples):
            raise ValueError("样例名称和单号不可重复")
        return self


class ToolStep(Contract):
    name: RuleName
    value: JsonValue


class DataToolPlan(Contract):
    label: DescriptionText
    description: ShortText
    steps: list[ToolStep] = Field(max_length=24)
    result: JsonValue


class ToolCheck(Contract):
    label: ShortText
    passed: bool
    expected: dict[str, JsonValue]
    actual: dict[str, JsonValue] | None


class DraftCapability(Revision):
    capability_key: str = Field(min_length=1, max_length=80)
    model_id: uuid.UUID | None = None
    tool_id: uuid.UUID | None = None
    source_id: SourceKey | None = None
    authored_tool: AuthoredToolInput | None = None
    requirement: ShortText | None = None

    @model_validator(mode="after")
    def one_source(self):
        if sum(value is not None for value in (self.tool_id, self.source_id, self.authored_tool)) > 1:
            raise ValueError("请选择一种工具来源")
        return self


class ApprovedSource(Contract):
    tenant_id: uuid.UUID
    label: ShortText
    url: AnyHttpUrl
    tool_name: SourceKey
    samples: list[ToolSample] = Field(min_length=1, max_length=5)

    @model_validator(mode="after")
    def no_embedded_credentials(self):
        if self.url.username or self.url.password or self.url.query or self.url.fragment:
            raise ValueError("Use an approved MCP URL without embedded credentials")
        return self


class SourceOption(Contract):
    id: SourceKey
    label: ShortText


class CapabilityDraft(Contract):
    id: uuid.UUID
    markdown: str
    tool_name: str | None
    sample_labels: list[str]
    authored_plan: DataToolPlan | None = None
    tool_checks: list[ToolCheck] = Field(default_factory=list)


class ApplyCapability(Revision):
    draft_id: uuid.UUID
