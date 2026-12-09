import pytest
from app.services.llm.client import (
    PROVIDER_REGISTRY,
    AnthropicClient,
    OpenAICompatibleClient,
    create_llm_client,
    get_provider_manifest,
)


def test_minimax_registry_contains_target_models_and_endpoints():
    spec = PROVIDER_REGISTRY["minimax"]

    assert spec.default_model_id == "MiniMax-M3.1-Flash"
    assert [model.model_id for model in spec.models] == ["MiniMax-M3.1-Flash", "MiniMax-M3", "MiniMax-M4"]
    assert spec.models[0].max_output_tokens == 524288
    assert spec.models[0].thinking == ("adaptive",)
    assert spec.models[0].pricing_usd_per_million_tokens == {
        "input": 0.15,
        "output": 0.60,
        "cache_read": 0.015,
        "cache_write": None,
    }
    assert spec.models[1].pricing_usd_per_million_tokens == {
        "input": 0.3,
        "output": 1.2,
        "cache_read": 0.06,
        "cache_write": None,
    }
    assert "<=512k" in spec.models[1].pricing_notes
    assert "above 512k" in spec.models[1].pricing_notes
    assert "$0.60/$2.40/$0.12" in spec.models[1].pricing_notes
    assert "1.5x" in spec.models[1].pricing_notes
    assert {endpoint.region for endpoint in spec.endpoints} == {"global_en", "cn_zh"}
    assert {
        (endpoint.openai_base_url, endpoint.anthropic_base_url)
        for endpoint in spec.endpoints
    } == {
        ("https://api.minimax.io/v1", "https://api.minimax.io/anthropic"),
        ("https://api.minimaxi.com/v1", "https://api.minimaxi.com/anthropic"),
    }
    assert all(endpoint.anthropic_base_url.endswith("/anthropic") for endpoint in spec.endpoints)


def test_minimax_manifest_exposes_model_metadata_and_endpoint_choices():
    manifest = next(item for item in get_provider_manifest() if item["provider"] == "minimax")

    assert manifest["model_ids"] == ["MiniMax-M3.1-Flash", "MiniMax-M3", "MiniMax-M4"]
    assert manifest["default_model_id"] == manifest["model_ids"][0]
    assert manifest["models"][0]["context_window"] == 1000000
    assert manifest["models"][0]["max_output_tokens"] == 524288
    assert manifest["models"][0]["input_modalities"] == ["text", "image", "video"]
    assert manifest["models"][0]["thinking"] == ["adaptive"]
    assert manifest["models"][1]["thinking"] == ["adaptive", "disabled"]
    assert {endpoint["region"] for endpoint in manifest["endpoints"]} == {"global_en", "cn_zh"}


def test_minimax_anthropic_base_uses_anthropic_client():
    client = create_llm_client(
        provider="minimax",
        api_key="test-key",
        model="MiniMax-M3",
        base_url="https://api.minimax.io/anthropic",
    )

    assert isinstance(client, AnthropicClient)
    assert client._normalize_base_url() == "https://api.minimax.io/anthropic"


def test_minimax_openai_base_uses_openai_compatible_client():
    client = create_llm_client(
        provider="minimax",
        api_key="test-key",
        model="MiniMax-M3",
        base_url="https://api.minimaxi.com/v1",
    )

    assert isinstance(client, OpenAICompatibleClient)


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.minimax.io/anthropic",
        "https://api.minimax.io/anthropic/v1/messages",
        "https://api.minimax.io/anthropic/v1",
        "https://api.minimax.io/anthropic/",
    ],
)
def test_minimax_anthropic_endpoint_variants_route_to_anthropic_client(base_url):
    """Full Anthropic endpoint variants entered by admins must route to AnthropicClient."""
    client = create_llm_client(
        provider="minimax",
        api_key="test-key",
        model="MiniMax-M3",
        base_url=base_url,
    )

    assert isinstance(client, AnthropicClient)
    assert client._normalize_base_url() == "https://api.minimax.io/anthropic"
