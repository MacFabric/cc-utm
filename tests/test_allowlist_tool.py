import pytest
from mcp import Client
from mcp_types import ElicitResult

from conftest import ALLOWED, OTHER, FakeAwake, FakeUTM
from utm.allowlist import AllowList
from utm.app import build_server

pytestmark = pytest.mark.anyio


@pytest.fixture
def env(tmp_path):
    utm = FakeUTM()
    allow = AllowList(tmp_path / "allow.json")
    allow.save([(ALLOWED, "macOS 27")])
    return utm, allow, build_server(utm, allow, FakeAwake(), sleep=lambda s: None, tmpdir=tmp_path)


def text(r):
    return "\n".join(b.text for b in r.content if b.type == "text")


def field_for(schema, name):
    """Field key whose title is the VM name."""
    return next(k for k, v in schema["properties"].items() if v.get("title") == name)


async def test_accept_saves_exactly_ticked_vms(env):
    utm, allow, server = env
    seen = {}

    async def cb(ctx, params):
        seen["schema"] = params.requested_schema
        s = params.requested_schema
        return ElicitResult(action="accept", content={field_for(s, "macOS 27"): True, field_for(s, "macOS 26"): True})

    async with Client(server, elicitation_callback=cb) as c:
        r = await c.call_tool("manage_allowlist", {})
    assert not r.is_error
    assert allow.uuids() == {ALLOWED, OTHER}
    assert "macOS 27" in text(r) and "macOS 26" in text(r)
    for prop in seen["schema"]["properties"].values():
        assert prop["type"] == "boolean"


async def test_defaults_reflect_current_file(env):
    utm, allow, server = env
    seen = {}

    async def cb(ctx, params):
        seen["schema"] = params.requested_schema
        return ElicitResult(action="decline")

    async with Client(server, elicitation_callback=cb) as c:
        await c.call_tool("manage_allowlist", {})
    s = seen["schema"]
    assert s["properties"][field_for(s, "macOS 27")]["default"] is True
    assert s["properties"][field_for(s, "macOS 26")]["default"] is False


async def test_untick_all_allows_none(env):
    utm, allow, server = env

    async def cb(ctx, params):
        return ElicitResult(action="accept", content={k: False for k in params.requested_schema["properties"]})

    async with Client(server, elicitation_callback=cb) as c:
        r = await c.call_tool("manage_allowlist", {})
    assert allow.uuids() == set() and "none" in text(r)


@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_decline_or_cancel_leaves_file_unchanged(env, action):
    utm, allow, server = env

    async def cb(ctx, params):
        return ElicitResult(action=action)

    async with Client(server, elicitation_callback=cb) as c:
        r = await c.call_tool("manage_allowlist", {})
    assert allow.uuids() == {ALLOWED}
    assert "unchanged" in text(r).lower()


async def test_no_dialog_support_leaves_file_unchanged(env):
    utm, allow, server = env
    async with Client(server) as c:
        r = await c.call_tool("manage_allowlist", {})
    assert allow.uuids() == {ALLOWED}
    assert "cannot show the selection dialog" in text(r)


async def test_result_does_not_echo_uuids(env):
    utm, allow, server = env

    async def cb(ctx, params):
        return ElicitResult(action="accept", content={field_for(params.requested_schema, "macOS 27"): True})

    async with Client(server, elicitation_callback=cb) as c:
        r = await c.call_tool("manage_allowlist", {})
    assert text(r) == "Allowed: macOS 27"
