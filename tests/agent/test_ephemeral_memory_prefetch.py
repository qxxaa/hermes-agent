"""Regression tests for unconditionally ephemeral external-memory prefetch.

External memory prefetch (`ext_prefetch_cache`, fenced in `<memory-context>`)
must appear on every API iteration of Turn N, never be stamped into
`api_content` / multimodal live lists / `state.db`, and be absent from Turn N+1
onward (both warm in-memory and after reload), while durable context
(`plugin_user_context`, gateway notes, timestamps) continues to persist.
"""

from __future__ import annotations

import types
from unittest.mock import patch

from agent.memory_context import build_memory_context_block
from agent.turn_context import build_api_messages
from persistence_assembly import open_persistence, profile_scope
from tests.agent.test_api_content_sidecar import _FakeAgent, _build
from tests.fixtures.storage_read import transcript_rows
from tests.fixtures.storage_seed import seed_session


def _agent_with_prefetch(prefetch_text: str, *, db=None, session_id="s-ephemeral"):
    agent = _FakeAgent()
    agent.session_id = session_id
    if db is not None:
        agent._session_db = db
        agent.persistence = db
    agent._memory_manager = types.SimpleNamespace(
        on_turn_start=lambda *a, **k: None,
        prefetch_all=lambda *a, **k: prefetch_text,
    )
    agent._copy_reasoning_content_for_api = lambda _s, _t: None
    agent._should_sanitize_tool_calls = lambda: False
    agent.ephemeral_system_prompt = ""
    return agent


def test_string_turn_prefetch_ephemeral_across_iterations_and_next_turn():
    agent = _agent_with_prefetch("boiler is Vaillant 615")
    with patch(
        "hermes_cli.plugins.invoke_hook",
        return_value=[{"context": "PLUGIN-NOTE"}],
    ):
        ctx1 = _build(agent, user_message="check my boiler settings")
    turn1_msg = ctx1.messages[ctx1.current_turn_user_idx]

    # Durable plugin_user_context persists in api_content; prefetch does not.
    assert turn1_msg["content"] == "check my boiler settings"
    assert turn1_msg["api_content"] == "check my boiler settings\n\nPLUGIN-NOTE"
    assert "<memory-context>" not in turn1_msg["api_content"]
    assert ctx1.ext_prefetch_cache == "boiler is Vaillant 615"

    fenced1 = build_memory_context_block("boiler is Vaillant 615")
    # Iteration 1 and Iteration 2 of Turn 1 both receive identical wire bytes with prefetch.
    api1, _ = build_api_messages(
        agent, ctx1.messages, current_turn_user_idx=ctx1.current_turn_user_idx,
        ext_prefetch_cache=ctx1.ext_prefetch_cache, plugin_user_context=ctx1.plugin_user_context,
        moa_config=None, active_system_prompt="SYS",
    )
    ctx1.messages.append({"role": "assistant", "content": "checking"})
    api2, _ = build_api_messages(
        agent, ctx1.messages, current_turn_user_idx=ctx1.current_turn_user_idx,
        ext_prefetch_cache=ctx1.ext_prefetch_cache, plugin_user_context=ctx1.plugin_user_context,
        moa_config=None, active_system_prompt="SYS",
    )
    assert api1[1]["content"] == "check my boiler settings\n\nPLUGIN-NOTE\n\n" + fenced1
    assert api2[1]["content"] == api1[1]["content"]

    # Turn 2: Turn 1 replays durable PLUGIN-NOTE only; Turn 1's prefetch is gone.
    agent._memory_manager = types.SimpleNamespace(
        on_turn_start=lambda *a, **k: None,
        prefetch_all=lambda *a, **k: "second turn recall",
    )
    with patch("hermes_cli.plugins.invoke_hook", return_value=[]):
        ctx2 = _build(agent, user_message="tell me more about the boiler", conversation_history=ctx1.messages)
    api_turn2, _ = build_api_messages(
        agent, ctx2.messages, current_turn_user_idx=ctx2.current_turn_user_idx,
        ext_prefetch_cache=ctx2.ext_prefetch_cache, plugin_user_context=ctx2.plugin_user_context,
        moa_config=None, active_system_prompt="SYS",
    )
    # api_turn2 = [system, user1, assistant1, user2]
    assert api_turn2[1]["content"] == "check my boiler settings\n\nPLUGIN-NOTE"
    assert "Vaillant 615" not in api_turn2[1]["content"]
    assert "<memory-context>" not in api_turn2[1]["content"]
    assert "second turn recall" in api_turn2[3]["content"]
    assert "api_content" not in ctx2.messages[ctx2.current_turn_user_idx]


def test_multimodal_turn_prefetch_wire_only_and_whitespace_guarded():
    agent = _agent_with_prefetch("garage door is white")
    parts = [
        {"type": "text", "text": "describe this"},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AA=="}},
    ]
    with patch(
        "hermes_cli.plugins.invoke_hook",
        return_value=[{"context": "MM-PLUGIN"}],
    ):
        ctx = _build(agent, user_message=parts, summarize_user_message_for_log=lambda _m: "[image]")
    live_msg = ctx.messages[ctx.current_turn_user_idx]

    # Live list carries durable plugin context, never prefetch.
    assert any(p.get("text") == "MM-PLUGIN" for p in live_msg["content"] if isinstance(p, dict))
    assert not any("garage door is white" in str(p) for p in live_msg["content"])

    # Wire copy carries fenced prefetch as a trailing text part; live list stays untouched.
    api_msgs, _ = build_api_messages(
        agent, ctx.messages, current_turn_user_idx=ctx.current_turn_user_idx,
        ext_prefetch_cache=ctx.ext_prefetch_cache, plugin_user_context=ctx.plugin_user_context,
        moa_config=None, active_system_prompt="SYS",
    )
    wire_parts = api_msgs[1]["content"]
    assert isinstance(wire_parts, list)
    assert wire_parts[-1]["type"] == "text"
    assert "garage door is white" in wire_parts[-1]["text"]
    assert not any("garage door is white" in str(p) for p in live_msg["content"])

    # Whitespace-only ext_prefetch_cache must NOT append an empty text part.
    api_ws, _ = build_api_messages(
        agent, ctx.messages, current_turn_user_idx=ctx.current_turn_user_idx,
        ext_prefetch_cache="   \n\t  ", plugin_user_context=ctx.plugin_user_context,
        moa_config=None, active_system_prompt="SYS",
    )
    ws_parts = api_ws[1]["content"]
    assert not any(isinstance(p, dict) and p.get("type") == "text" and p.get("text") == "" for p in ws_parts)


def test_db_reload_never_persists_or_replays_prefetch(tmp_path):
    db = open_persistence(profile_scope(home=tmp_path))
    seed_session(db, "s-reload", "cli")
    try:
        agent = _agent_with_prefetch("secret recalled fact", db=db, session_id="s-reload")
        with patch(
            "hermes_cli.plugins.invoke_hook",
            return_value=[{"context": "DURABLE-NOTE"}],
        ):
            ctx = _build(agent, user_message="check my heating config")
        msg = ctx.messages[ctx.current_turn_user_idx]
        assert ctx.ext_prefetch_cache == "secret recalled fact"
        assert msg["api_content"] == "check my heating config\n\nDURABLE-NOTE"
        assert "secret recalled fact" not in msg["api_content"]

        # Persisted row (if flushed) must never contain the prefetched memory.
        for row in transcript_rows(db, "s-reload"):
            assert "secret recalled fact" not in (row.get("api_content") or "")
            assert "secret recalled fact" not in (row.get("content") or "")
    finally:
        db.close()
