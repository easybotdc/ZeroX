"""Tool registry consistency: every tool has a schema, a handler, a category, and matching params."""

from __future__ import annotations

import inspect

import pytest

from zeroai.tools.registry.catalog import _GROUPS, render_prompt_index
from zeroai.tools.registry.dispatch import HANDLERS, READ_ONLY_TOOLS
from zeroai.tools.registry.schemas import TOOL_SCHEMAS
from zeroai.tools.registry.selection import _KEYWORDS, CORE, names_from_keywords, select_schemas

RESERVED = {"guild", "requester", "current_channel", "source_message"}
SCHEMA_NAMES = [s["function"]["name"] for s in TOOL_SCHEMAS]


def test_schema_names_unique() -> None:
    assert len(SCHEMA_NAMES) == len(set(SCHEMA_NAMES))


def test_every_handler_has_a_schema_and_vice_versa() -> None:
    assert set(HANDLERS) == set(SCHEMA_NAMES)


def test_every_tool_is_in_a_category() -> None:
    grouped = {n for names in _GROUPS.values() for n in names}
    assert set(HANDLERS) - grouped - {"load_tools", "list_tools"} == set()
    assert grouped - set(HANDLERS) == set()


@pytest.mark.parametrize("schema", TOOL_SCHEMAS, ids=SCHEMA_NAMES)
def test_schema_params_reach_the_handler(schema: dict) -> None:
    fn = schema["function"]
    handler = HANDLERS[fn["name"]]
    params = inspect.signature(handler).parameters
    named = {n for n, p in params.items() if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)} - RESERVED
    props = set(fn["parameters"]["properties"])
    source = inspect.getsource(handler)
    ignored = {p for p in props - named if f'"{p}"' not in source}
    assert not ignored, f"{fn['name']}: schema params the handler never reads: {ignored}"
    assert set(fn["parameters"]["required"]) <= props
    assert fn["description"]


def test_keyword_map_and_core_reference_real_tools() -> None:
    for _words, tools in _KEYWORDS:
        assert set(tools) <= set(HANDLERS)
    assert CORE <= set(HANDLERS)


@pytest.mark.parametrize(
    "text",
    ["wait a sec, can you say hi again", "urban dictionary lol", "that was a great movie", "thanks!"],
)
def test_no_false_positive_keywords(text: str) -> None:
    assert names_from_keywords(text) == set()


@pytest.mark.parametrize(
    ("text", "tool"),
    [
        ("ban that guy", "ban_member"),
        ("unban bob", "unban_member"),
        ("lock the category", "lock_category"),
        ("make a role menu", "create_button_role_menu"),
        ("set up logging for deleted messages", "set_log_channel"),
        ("every monday post hi", "create_recurring_announcement"),
        ("undo that", "list_undoable_actions"),
        ("add an auto reply for 'ip'", "add_auto_response"),
    ],
)
def test_keywords_attach_expected_tools(text: str, tool: str) -> None:
    assert tool in {s["function"]["name"] for s in select_schemas(text)}


def test_read_only_tools_dont_mutate_by_name() -> None:
    mutating_prefixes = ("create_", "delete_", "set_", "remove_", "add_", "ban", "kick", "purge")
    assert not [t for t in READ_ONLY_TOOLS if t.startswith(mutating_prefixes)]


def test_prompt_index_is_compact() -> None:
    # Names only — descriptions travel with the attached schemas
    assert len(render_prompt_index()) < 8_000
