"""The business rules a recruiter can review before HR creates an employee."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

SopText = Annotated[str, StringConstraints(strip_whitespace=True, max_length=900)]
SopItem = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class SopContract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SopRule(SopContract):
    condition: SopItem
    action: SopItem


class BusinessSop(SopContract):
    goal: SopText = ""
    trigger: SopText = ""
    inputs: list[SopItem] = Field(default_factory=list, max_length=8)
    rules: list[SopRule] = Field(default_factory=list, max_length=10)
    output: SopText = ""
    boundaries: list[SopItem] = Field(default_factory=list, max_length=8)
    open_questions: list[SopItem] = Field(default_factory=list, max_length=5)

    def ready(self) -> bool:
        return bool(
            self.goal and self.trigger and self.inputs and self.rules and self.output and self.boundaries
            and not self.open_questions
        )

    def as_instructions(self) -> str:
        rules = "\n".join(f"- {rule.condition}：{rule.action}" for rule in self.rules)
        return "\n".join((
            f"目标：{self.goal}", f"触发：{self.trigger}", f"输入：{'、'.join(self.inputs)}",
            f"判断与处理：\n{rules}", f"交付：{self.output}", f"操作边界：{'、'.join(self.boundaries)}",
        ))


class SopRecord(SopContract):
    draft: BusinessSop = Field(default_factory=BusinessSop)
    confirmed_at: datetime | None = None


class SopReply(SopContract):
    reply: str = Field(min_length=1, max_length=3000)
    sop: BusinessSop
