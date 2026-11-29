import json
from pathlib import Path

from utm.allowlist import AllowList, default_path

U1 = "F1864746-5089-4518-B5CE-E1AF819E726C"
U2 = "1C7E4E23-DA82-45A5-AF98-51EA434F1E0C"


def test_missing_file_allows_nothing(tmp_path):
    al = AllowList(tmp_path / "nope.json")
    assert al.uuids() == set()
    assert not al.is_allowed(U1)


def test_save_then_read_round_trip(tmp_path):
    p = tmp_path / "sub" / "allowlist.json"
    al = AllowList(p)
    al.save([(U1, "macOS 27"), (U2, "macOS 26")])
    assert json.loads(p.read_text()) == {"allowed": [{"uuid": U1, "name": "macOS 27"}, {"uuid": U2, "name": "macOS 26"}]}
    assert al.uuids() == {U1, U2}


def test_corrupt_file_allows_nothing(tmp_path):
    p = tmp_path / "a.json"
    p.write_text("{not json")
    assert AllowList(p).uuids() == set()


def test_wrong_shape_allows_nothing(tmp_path):
    p = tmp_path / "a.json"
    p.write_text(json.dumps({"allowed": "everything"}))
    assert AllowList(p).uuids() == set()


def test_uuid_match_is_case_insensitive(tmp_path):
    al = AllowList(tmp_path / "a.json")
    al.save([(U1, "macOS 27")])
    assert al.is_allowed(U1.lower())


def test_rereads_file_on_every_call(tmp_path):
    p = tmp_path / "a.json"
    al = AllowList(p)
    assert not al.is_allowed(U1)
    AllowList(p).save([(U1, "macOS 27")])
    assert al.is_allowed(U1)


def test_save_is_atomic_no_temp_left(tmp_path):
    al = AllowList(tmp_path / "a.json")
    al.save([(U1, "x")])
    assert sorted(f.name for f in tmp_path.iterdir()) == ["a.json"]


def test_default_path_env(monkeypatch, tmp_path):
    monkeypatch.setenv("UTM_ALLOWLIST", str(tmp_path / "x.json"))
    assert default_path() == tmp_path / "x.json"


def test_default_path_fallback(monkeypatch):
    monkeypatch.delenv("UTM_ALLOWLIST", raising=False)
    assert default_path() == Path.home() / ".claude/plugins/data/utm-cc-utm/allowlist.json"


def test_default_path_ignores_unexpanded_placeholder(monkeypatch):
    # if Claude Code does not expand ${CLAUDE_PLUGIN_DATA} in .mcp.json, fall back
    monkeypatch.setenv("UTM_ALLOWLIST", "${CLAUDE_PLUGIN_DATA}/allowlist.json")
    assert default_path() == Path.home() / ".claude/plugins/data/utm-cc-utm/allowlist.json"
