import json

from utm.provenance import CreatedSnapshots

VM = "F1864746-5089-4518-B5CE-E1AF819E726C"
OTHER_VM = "1C7E4E23-DA82-45A5-AF98-51EA434F1E0C"


def test_missing_file_means_nothing_created(tmp_path):
    assert not CreatedSnapshots(tmp_path / "c.json").contains(VM, "S1")


def test_add_then_contains(tmp_path):
    c = CreatedSnapshots(tmp_path / "sub" / "c.json")
    c.add(VM, "S1", "base")
    assert c.contains(VM, "S1")
    assert json.loads((tmp_path / "sub" / "c.json").read_text()) == {
        "snapshots": [{"vm": VM, "id": "S1", "name": "base"}]}


def test_scoped_to_vm(tmp_path):
    c = CreatedSnapshots(tmp_path / "c.json")
    c.add(VM, "S1", "base")
    assert not c.contains(OTHER_VM, "S1")


def test_case_insensitive_ids(tmp_path):
    c = CreatedSnapshots(tmp_path / "c.json")
    c.add(VM, "abc-def", "x")
    assert c.contains(VM.lower(), "ABC-DEF")


def test_remove(tmp_path):
    c = CreatedSnapshots(tmp_path / "c.json")
    c.add(VM, "S1", "a")
    c.add(VM, "S2", "b")
    c.remove(VM, "S1")
    assert not c.contains(VM, "S1") and c.contains(VM, "S2")


def test_corrupt_or_wrong_shape_means_nothing_created(tmp_path):
    p = tmp_path / "c.json"
    for bad in ["{nope", json.dumps({"snapshots": "all"}), json.dumps([1, 2]),
                json.dumps({"snapshots": [{"vm": VM}]})]:
        p.write_text(bad)
        assert not CreatedSnapshots(p).contains(VM, "S1")


def test_add_survives_corrupt_file(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{nope")
    CreatedSnapshots(p).add(VM, "S1", "a")
    assert CreatedSnapshots(p).contains(VM, "S1")


def test_atomic_no_temp_left(tmp_path):
    CreatedSnapshots(tmp_path / "c.json").add(VM, "S1", "a")
    assert sorted(f.name for f in tmp_path.iterdir()) == ["c.json"]
