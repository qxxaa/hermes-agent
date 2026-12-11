"""Tests for per-model pricing overrides declared under providers.*.models.*.pricing."""

from decimal import Decimal

import pytest

from agent.prompt_cache_lifecycle.economics import evaluate_economics
from agent.usage_pricing import CanonicalUsage, estimate_usage_cost, get_pricing_entry


@pytest.fixture
def _config_with_pricing(monkeypatch, tmp_path):
    hermes_home = tmp_path / ".hermes"
    hermes_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    (hermes_home / "config.yaml").write_text(
        """
providers:
  opencode-zen:
    base_url: http://excalibur:4141/v1
    models:
      gemini-4-neon:
        context_length: 340000
        pricing:
          input: 3.0
          cache_read: 0.15
          output: 15.0
      claude-sonnet-5.5:
        context_length: 1000000
        pricing:
          input: 2.0
          cache_read: 0.1
          cache_write: 2.5
          output: 10.0
      unpriced-model:
        context_length: 128000
"""
    )
    return hermes_home


def test_config_pricing_matches_custom_base_url(_config_with_pricing):
    entry = get_pricing_entry(
        "gemini-4-neon", provider="custom", base_url="http://excalibur:4141/v1"
    )
    assert entry is not None
    assert entry.source == "user_override"
    assert entry.input_cost_per_million == Decimal("3.0")
    assert entry.cache_read_cost_per_million == Decimal("0.15")
    assert entry.output_cost_per_million == Decimal("15.0")
    assert entry.cache_write_cost_per_million is None


def test_config_pricing_matches_stripped_v1_base_url(_config_with_pricing):
    entry = get_pricing_entry(
        "claude-sonnet-5.5", provider="custom", base_url="http://excalibur:4141"
    )
    assert entry is not None
    assert entry.source == "user_override"
    assert entry.cache_write_cost_per_million == Decimal("2.5")


def test_config_pricing_enables_warmer_economics_and_cost_estimation(_config_with_pricing):
    entry = get_pricing_entry(
        "gemini-4-neon", provider="custom", base_url="http://excalibur:4141/v1"
    )
    assert entry is not None

    decision = evaluate_economics(entry, cached_tokens=200_000, uncached_tokens=500, output_tokens=1)
    assert decision.economics_available is True
    assert decision.action == "warm"
    assert decision.warm_cost < decision.miss_cost

    refresh = estimate_usage_cost(
        "gemini-4-neon",
        CanonicalUsage(input_tokens=500, output_tokens=1, cache_read_tokens=200_000),
        provider="custom",
        base_url="http://excalibur:4141/v1",
    )
    miss = estimate_usage_cost(
        "gemini-4-neon",
        CanonicalUsage(input_tokens=200_500, output_tokens=1),
        provider="custom",
        base_url="http://excalibur:4141/v1",
    )
    assert refresh.amount_usd is not None
    assert miss.amount_usd is not None
    assert refresh.amount_usd < miss.amount_usd


def test_unpriced_model_falls_through(_config_with_pricing, monkeypatch):
    monkeypatch.setattr("agent.usage_pricing.fetch_endpoint_model_metadata", lambda *a, **kw: {})
    entry = get_pricing_entry(
        "unpriced-model", provider="custom", base_url="http://excalibur:4141/v1"
    )
    assert entry is None
