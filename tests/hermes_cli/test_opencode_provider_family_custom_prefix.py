"""opencode_provider_family() must recognize a named custom provider's ``custom:`` prefix
(``model.provider: custom:opencode-zen``) the same way it recognizes the bare built-in name
(``opencode-zen``), or per-model api_mode derivation never runs for that route and every
model silently falls back to ``chat_completions`` (#120344)."""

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
