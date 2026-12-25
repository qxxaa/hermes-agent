"""opencode_provider_family() must recognize a named custom provider's ``custom:`` prefix
(``model.provider: custom:opencode-zen``) the same way it recognizes the bare built-in name
(``opencode-zen``), or per-model api_mode derivation never runs for that route and every
model silently falls back to ``chat_completions`` (#120344)."""

from types import SimpleNamespace

from agent.vision_message_prep import VisionMessagePrepMixin
from hermes_cli.model_normalize import normalize_model_for_provider
from hermes_cli.models import opencode_provider_family


def test_bare_builtin_names_resolve_to_their_family():
    assert opencode_provider_family("opencode-zen") == "opencode-zen"
    assert opencode_provider_family("opencode-go") == "opencode-go"


def test_custom_prefixed_names_resolve_to_the_same_family():
    assert opencode_provider_family("custom:opencode-zen") == "opencode-zen"
    assert opencode_provider_family("custom:opencode-go") == "opencode-go"


def test_custom_prefixed_extended_slug_still_resolves():
    # e.g. a user-named entry like ``opencode-go-bridge`` pointing at a go sub-route (#85589),
    # reached via its custom: identity.
    assert opencode_provider_family("custom:opencode-go-bridge") == "opencode-go"


def test_unrelated_custom_provider_returns_none():
    assert opencode_provider_family("custom:openai") is None
    assert opencode_provider_family("custom:") is None
    assert opencode_provider_family("") is None
    assert opencode_provider_family(None) is None


def test_case_insensitive_with_prefix():
    assert opencode_provider_family("CUSTOM:OpenCode-Zen") == "opencode-zen"


def _preserves_dots(base_url):
    agent = SimpleNamespace(provider="custom", base_url=base_url)
    return VisionMessagePrepMixin._anthropic_preserve_dots(agent)


def test_pooled_custom_route_keeps_claude_dots(monkeypatch, tmp_path):
    # A pooled entry reports provider "custom", so only the route identifies the family.
    monkeypatch.setenv("HERMES_HOME", str(tmp_path))
    (tmp_path / "config.yaml").write_text(
        "providers:\n  opencode-zen:\n    base_url: http://proxy.test:4141/v1\n"
    )
    assert _preserves_dots("http://proxy.test:4141") is True
    assert _preserves_dots("http://elsewhere.test:4141") is False


def test_opencode_zen_claude_ids_keep_dots():
    for provider in ("opencode-zen", "custom:opencode-zen"):
        assert normalize_model_for_provider("claude-sonnet-5.6", provider) == "claude-sonnet-5.6"
