"""Custom OpenCode-family provider runtime resolution (#85589).

A user-defined provider whose name extends an OpenCode family slug
(``opencode-go-bridge``) — or whose base_url is hosted on opencode.ai —
must get the same per-model api_mode derivation and /v1 base-url
normalization as the built-in ``opencode-go`` / ``opencode-zen``
providers. Before the fix, such providers resolved with a static
api_mode (chat_completions), so /v1/responses-only models like
``grok-4.5`` failed with HTTP 503 "Endpoint unavailable".
"""

import os
import tempfile

import pytest


@pytest.fixture()
def _bridge_env(monkeypatch, tmp_path):
    hermes_home = tmp_path / ".hermes"
    hermes_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    monkeypatch.setenv("OPENCODE_GO_BRIDGE_API_KEY", "sk-test-bridge")

    def write_config(provider_name: str, extra: str = "", default: str = "grok-4.5"):
        (hermes_home / "config.yaml").write_text(
            f"""
model:
  provider: {provider_name}
  default: {default}
providers:
  {provider_name}:
    base_url: https://opencode.ai/zen/go/v1
    key_env: OPENCODE_GO_BRIDGE_API_KEY
{extra}"""
        )

    return write_config


def _resolve(provider, model):
    from hermes_cli.runtime_provider import resolve_runtime_provider

    return resolve_runtime_provider(requested=provider, target_model=model)


class TestCustomOpencodeFamilyRuntime:
    def test_family_provider_routes_grok_to_responses(self, _bridge_env):
        """The #85589 repro: grok-4.5 on opencode-go-bridge → codex_responses."""
        _bridge_env("opencode-go-bridge")
        r = _resolve("opencode-go-bridge", "grok-4.5")
        assert r["api_mode"] == "codex_responses"
        assert r["base_url"].rstrip("/").endswith("/zen/go/v1")

    def test_family_provider_routes_minimax_to_messages_and_strips_v1(self, _bridge_env):
        _bridge_env("opencode-go-bridge")
        r = _resolve("opencode-go-bridge", "minimax-m2.7")
        assert r["api_mode"] == "anthropic_messages"
        # /v1 stripped so the Anthropic SDK's own /v1/messages doesn't double up
        assert r["base_url"].rstrip("/").endswith("/zen/go")

    def test_family_provider_keeps_chat_models_on_v1(self, _bridge_env):
        _bridge_env("opencode-go-bridge")
        r = _resolve("opencode-go-bridge", "deepseek-v4-flash")
        assert r["api_mode"] == "chat_completions"
        assert r["base_url"].rstrip("/").endswith("/zen/go/v1")

    def test_explicit_transport_in_config_wins(self, _bridge_env):
        """A user-declared transport is authoritative — no family override."""
        _bridge_env("opencode-go-bridge", extra="    transport: chat_completions\n")
        r = _resolve("opencode-go-bridge", "grok-4.5")
        assert r["api_mode"] == "chat_completions"

    def test_arbitrary_name_on_opencode_host_derives_family(self, _bridge_env):
        """A provider with a non-family name pointing at opencode.ai still
        gets per-model routing (host match)."""
        _bridge_env("my-oc-proxy", default="gpt-5.6-luna")
        r = _resolve("my-oc-proxy", "gpt-5.6-luna")
        assert r["api_mode"] == "codex_responses"

    def test_pooled_opencode_zen_custom_provider_derives_api_mode_per_model(self, monkeypatch, tmp_path):
        """Pooled providers.opencode-zen entries must still derive api_mode per model."""
        from hermes_cli import runtime_provider

        hermes_home = tmp_path / ".hermes"
        hermes_home.mkdir()
        monkeypatch.setenv("HERMES_HOME", str(hermes_home))
        (hermes_home / "config.yaml").write_text(
            """
model:
  provider: opencode-zen
  default: gemini-4-neon
providers:
  opencode-zen:
    base_url: http://excalibur:4141/v1
"""
        )

        def fake_pool(base_url, provider, api_mode, *, provider_name=None):
            return {
                "provider": "custom",
                "api_mode": api_mode or "chat_completions",
                "base_url": base_url,
                "api_key": "sk-pooled",
                "source": f"pool:{provider_name}",
            }

        monkeypatch.setattr(runtime_provider, "_try_resolve_from_custom_pool", fake_pool)

        assert _resolve("opencode-zen", "gpt-6.1-terra")["api_mode"] == "codex_responses"
        assert _resolve("opencode-zen", "gemini-4-neon")["api_mode"] == "chat_completions"
        assert _resolve("opencode-zen", "claude-sonnet-5.5")["api_mode"] == "anthropic_messages"


def _write_route_config(monkeypatch, tmp_path, body):
    hermes_home = tmp_path / ".hermes"
    hermes_home.mkdir()
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    (hermes_home / "config.yaml").write_text("providers:\n" + body)


def _context_length(base_url):
    from hermes_cli.config_providers import get_custom_provider_context_length

    return get_custom_provider_context_length("claude-sonnet-5.6", base_url)


def _entry(name, base_url, context_length):
    return (
        f"  {name}:\n    base_url: {base_url}\n    models:\n"
        f"      claude-sonnet-5.6:\n        context_length: {context_length}\n"
    )


class TestOpencodeStrippedRouteKeepsModelSettings:
    """Claude runs on the /v1-stripped URL; the entry's per-model block must still apply."""

    def test_stripped_route_finds_model_settings(self, monkeypatch, tmp_path):
        _write_route_config(monkeypatch, tmp_path, _entry("opencode-zen", "http://proxy.test:4141/v1", 500000))
        assert _context_length("http://proxy.test:4141") == 500000

    def test_exact_route_beats_stripped_match(self, monkeypatch, tmp_path):
        _write_route_config(
            monkeypatch,
            tmp_path,
            _entry("opencode-zen", "http://proxy.test:4141/v1", 500000)
            + _entry("opencode-zen-root", "http://proxy.test:4141", 300000),
        )
        assert _context_length("http://proxy.test:4141") == 300000

    def test_other_providers_get_no_v1_leniency(self, monkeypatch, tmp_path):
        _write_route_config(monkeypatch, tmp_path, _entry("my-proxy", "http://proxy.test:4141/v1", 500000))
        assert _context_length("http://proxy.test:4141") is None
