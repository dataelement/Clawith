"""Typed rollout policy for the durable Agent Runtime."""

import uuid
from dataclasses import dataclass
from typing import Literal

from app.config import Settings, get_settings
from app.services.agent_runtime.contracts import (
    DURABLE_RUNTIME_TYPES,
    DurableRuntimeType,
    RuntimeType,
)

SUPPORTED_RUNTIME_SOURCE_TYPES = frozenset(
    {"chat", "trigger", "task", "a2a", "heartbeat"}
)
SUPPORTED_RUNTIME_TYPES = frozenset({"legacy", *DURABLE_RUNTIME_TYPES})

RuntimeGateReason = Literal[
    "existing_langgraph_run",
    "existing_dsh_run",
    "existing_legacy_run",
    "agent_allowlist",
    "source_type",
    "global_flag",
]


class RuntimeConfigurationError(ValueError):
    """Runtime rollout configuration cannot be interpreted safely."""


@dataclass(frozen=True, slots=True)
class RuntimeGateDecision:
    """One auditable Runtime routing decision."""

    use_v2: bool
    reason: RuntimeGateReason
    runtime_type: RuntimeType = "legacy"


def _split_csv(raw_value: str, *, setting_name: str) -> tuple[str, ...]:
    value = raw_value.strip()
    if not value:
        return ()
    parts = tuple(part.strip() for part in value.split(","))
    if any(not part for part in parts):
        raise RuntimeConfigurationError(
            f"{setting_name} contains an empty comma-separated value"
        )
    return parts


def _parse_agent_ids(raw_value: str, *, setting_name: str = "AGENT_RUNTIME_V2_AGENT_IDS") -> frozenset[uuid.UUID]:
    parsed: set[uuid.UUID] = set()
    for value in _split_csv(
        raw_value,
        setting_name=setting_name,
    ):
        try:
            parsed.add(uuid.UUID(value))
        except ValueError as exc:
            raise RuntimeConfigurationError(
                f"{setting_name} contains invalid UUID {value!r}"
            ) from exc
    return frozenset(parsed)


def _parse_source_types(raw_value: str, *, setting_name: str = "AGENT_RUNTIME_V2_SOURCE_TYPES") -> frozenset[str]:
    parsed = frozenset(
        value.lower()
        for value in _split_csv(
            raw_value,
            setting_name=setting_name,
        )
    )
    unknown = parsed - SUPPORTED_RUNTIME_SOURCE_TYPES
    if unknown:
        raise RuntimeConfigurationError(
            f"{setting_name} contains unsupported values: "
            + ", ".join(sorted(unknown))
        )
    return parsed


def _parse_engine(raw_value: str) -> DurableRuntimeType:
    normalized = raw_value.strip().lower()
    if normalized == "langgraph":
        return "langgraph"
    if normalized == "dsh":
        return "dsh"
    raise RuntimeConfigurationError(
        f"AGENT_RUNTIME_ENGINE must be 'langgraph' or 'dsh', got {raw_value!r}"
    )


@dataclass(frozen=True, slots=True)
class RuntimeRolloutPolicy:
    """Parsed v2 rollout gates with deterministic precedence."""

    globally_enabled: bool
    agent_ids: frozenset[uuid.UUID]
    source_types: frozenset[str]
    default_engine: DurableRuntimeType = "langgraph"
    dsh_agent_ids: frozenset[uuid.UUID] = frozenset()
    dsh_source_types: frozenset[str] = frozenset()

    @classmethod
    def from_settings(cls, settings: Settings | None = None) -> "RuntimeRolloutPolicy":
        runtime_settings = settings or get_settings()
        return cls(
            globally_enabled=runtime_settings.AGENT_RUNTIME_V2_ENABLED,
            agent_ids=_parse_agent_ids(
                runtime_settings.AGENT_RUNTIME_V2_AGENT_IDS,
                setting_name="AGENT_RUNTIME_V2_AGENT_IDS",
            ),
            source_types=_parse_source_types(
                runtime_settings.AGENT_RUNTIME_V2_SOURCE_TYPES,
                setting_name="AGENT_RUNTIME_V2_SOURCE_TYPES",
            ),
            default_engine=_parse_engine(runtime_settings.AGENT_RUNTIME_ENGINE),
            dsh_agent_ids=_parse_agent_ids(
                runtime_settings.AGENT_RUNTIME_DSH_AGENT_IDS,
                setting_name="AGENT_RUNTIME_DSH_AGENT_IDS",
            ),
            dsh_source_types=_parse_source_types(
                runtime_settings.AGENT_RUNTIME_DSH_SOURCE_TYPES,
                setting_name="AGENT_RUNTIME_DSH_SOURCE_TYPES",
            ),
        )

    def _resolve_durable_engine(
        self,
        *,
        agent_id: uuid.UUID | None,
        normalized_source_type: str,
        run_kind: str | None = None,
    ) -> DurableRuntimeType:
        # Group planning orchestration remains on LangGraph in PR 1.
        if run_kind == "orchestration":
            return "langgraph"
        if agent_id is not None and agent_id in self.dsh_agent_ids:
            return "dsh"
        if normalized_source_type in self.dsh_source_types:
            return "dsh"
        return self.default_engine

    def decide(
        self,
        *,
        agent_id: uuid.UUID | None,
        source_type: str,
        existing_runtime_type: str | None = None,
        run_kind: str | None = None,
    ) -> RuntimeGateDecision:
        """Choose v2 and its durable engine for a new Run, or preserve an existing Run's runtime.

        Existing LangGraph and DSH Runs must remain resumable even after rollout
        flags are disabled or changed. Existing legacy Runs are never switched
        mid-execution. For a new Run the v2 precedence is Agent allowlist, source
        type, then the global flag.
        """
        if existing_runtime_type is not None:
            if existing_runtime_type not in SUPPORTED_RUNTIME_TYPES:
                raise RuntimeConfigurationError(
                    f"Unsupported existing runtime_type {existing_runtime_type!r}"
                )
            if existing_runtime_type == "langgraph":
                return RuntimeGateDecision(True, "existing_langgraph_run", "langgraph")
            if existing_runtime_type == "dsh":
                return RuntimeGateDecision(True, "existing_dsh_run", "dsh")
            return RuntimeGateDecision(False, "existing_legacy_run", "legacy")

        normalized_source_type = source_type.strip().lower()
        if normalized_source_type not in SUPPORTED_RUNTIME_SOURCE_TYPES:
            raise RuntimeConfigurationError(
                f"Unsupported Runtime source_type {source_type!r}"
            )
        engine = self._resolve_durable_engine(
            agent_id=agent_id,
            normalized_source_type=normalized_source_type,
            run_kind=run_kind,
        )
        if agent_id is not None and agent_id in self.agent_ids:
            return RuntimeGateDecision(True, "agent_allowlist", engine)
        if normalized_source_type in self.source_types:
            return RuntimeGateDecision(True, "source_type", engine)
        if self.globally_enabled:
            return RuntimeGateDecision(True, "global_flag", engine)
        return RuntimeGateDecision(False, "global_flag", "legacy")


def decide_runtime_v2(
    *,
    agent_id: uuid.UUID | None,
    source_type: str,
    existing_runtime_type: str | None = None,
    settings: Settings | None = None,
) -> RuntimeGateDecision:
    """Resolve settings and return one Runtime gate decision."""
    return RuntimeRolloutPolicy.from_settings(settings).decide(
        agent_id=agent_id,
        source_type=source_type,
        existing_runtime_type=existing_runtime_type,
    )
