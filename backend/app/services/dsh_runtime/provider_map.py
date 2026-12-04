"""Zero-ORM provider mapping and base_url normalization for DeepSeek Harness (dsh)."""

from __future__ import annotations

from app.services.dsh_runtime.adapter import DshEngineError

_DSH_PROVIDER_MAP: dict[str, str] = {
    "deepseek": "deepseek-official",
    "deepseek-official": "deepseek-official",
    "anthropic": "deepseek-official",
    "minimax": "deepseek-official",
    "custom": "deepseek-official",
    "openai": "deepseek-official",
    "openai_compatible": "deepseek-official",
    "openai-compatible": "deepseek-official",
    "openrouter": "deepseek-official",
    "dashscope": "deepseek-official",
    "qwen": "deepseek-official",
    "moonshot": "deepseek-official",
    "zhipu": "deepseek-official",
    "siliconflow": "deepseek-official",
    "volcengine": "deepseek-official",
}


def resolve_dsh_provider(provider_name: str) -> str:
    """Map a platform LLM provider name to a dsh provider identifier."""
    normalized = (provider_name or "").strip().lower()
    mapped = _DSH_PROVIDER_MAP.get(normalized)
    if mapped is None:
        raise DshEngineError(
            "dsh_unsupported_provider",
            f"Provider {provider_name!r} is not supported by the dsh runtime engine",
            retryable=False,
        )
    return mapped


def normalize_dsh_base_url(base_url: str | None) -> str | None:
    """Normalize provider base_url for dsh's Messages wire protocol."""
    cleaned = (base_url or "").strip().rstrip("/")
    if not cleaned:
        return None
    # MiniMax exposes its Anthropic/Messages endpoint at /anthropic rather than /v1.
    if cleaned.endswith(("api.minimaxi.com/v1", "api.minimax.io/v1")):
        return cleaned[:-3] + "/anthropic"
    return cleaned
