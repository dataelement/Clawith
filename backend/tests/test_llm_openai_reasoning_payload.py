"""Regression tests for OpenAI/Azure GPT-5 and o-series Chat Completions payload shape."""

from __future__ import annotations

import pytest
from app.services.llm.client import LLMMessage, OpenAICompatibleClient, create_llm_client

_SAMPLE_TOOL = [
    {
        "type": "function",
        "function": {
            "name": "ping",
            "description": "Ping tool",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]


@pytest.mark.parametrize("provider", ["openai", "azure"])
@pytest.mark.parametrize("model", ["gpt-5", "gpt-5.4-mini", "gpt-5.5", "o1", "o3", "o4-mini"])
@pytest.mark.parametrize("stream", [False, True])
def test_openai_and_azure_reasoning_models_use_max_completion_tokens(
    provider: str,
    model: str,
    stream: bool,
) -> None:
    client = create_llm_client(
        provider=provider,
        api_key="sk-test",
        model=model,
        base_url="https://example.openai.azure.com/openai/v1" if provider == "azure" else None,
    )
    assert isinstance(client, OpenAICompatibleClient)

    payload = client._build_payload(
        [LLMMessage(role="user", content="hi")],
        tools=_SAMPLE_TOOL,
        temperature=None,
        max_tokens=16384,
        stream=stream,
    )

    assert payload["max_completion_tokens"] == 16384
    assert "max_tokens" not in payload
    if model.startswith("o"):
        assert "parallel_tool_calls" not in payload
    else:
        assert payload["parallel_tool_calls"] is True


@pytest.mark.parametrize(
    ("provider", "model"),
    [
        ("openai", "gpt-4o"),
        ("openai", "gpt-4.1-mini"),
        ("azure", "gpt-4o-mini"),
        ("deepseek", "deepseek-reasoner"),
        ("openrouter", "openai/gpt-5.4-mini"),
        ("qwen", "qwen-plus"),
    ],
)
def test_older_openai_and_other_providers_keep_max_tokens(
    provider: str,
    model: str,
) -> None:
    client = create_llm_client(
        provider=provider,
        api_key="sk-test",
        model=model,
        base_url="https://example.openai.azure.com/openai/v1" if provider == "azure" else None,
    )
    assert isinstance(client, OpenAICompatibleClient)

    payload = client._build_payload(
        [LLMMessage(role="user", content="hi")],
        tools=_SAMPLE_TOOL,
        temperature=0.5,
        max_tokens=4096,
    )

    assert payload["max_tokens"] == 4096
    assert "max_completion_tokens" not in payload
    if provider in ("openai", "azure", "qwen"):
        assert payload["parallel_tool_calls"] is True
