"""Standalone DeepSeek Harness (dsh) runtime engine package.

This package owns the process pool, SDK adapter, context bridge, and checkpoint
store for executing agent runs through ``deepseek-harness-sdk``. Keeping it
decoupled from Clawith's product APIs allows the same execution kernel to serve
both standalone Clawith and future headless runtime deployments.
"""

from app.services.dsh_runtime.adapter import (
    DshEngineAdapter,
    DshEngineError,
    DshHarnessConfigSpec,
    DshHarnessProtocol,
    DshStreamDelta,
    DshTurnRequest,
    DshTurnResult,
)
from app.services.dsh_runtime.pool import DshProcessKey, DshProcessPool

__all__ = [
    "DshEngineAdapter",
    "DshEngineError",
    "DshHarnessConfigSpec",
    "DshHarnessProtocol",
    "DshProcessKey",
    "DshProcessPool",
    "DshStreamDelta",
    "DshTurnRequest",
    "DshTurnResult",
]
