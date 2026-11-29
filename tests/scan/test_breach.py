"""The assumed-breach check on a fake transport: all three 403s with their layers, a pass stops
the run, the DNS step run / not run / unknown, the copy hash unchanged, the receipt validates."""
import importlib
import json
import socket
from pathlib import Path

import httpx
import pytest

from pagelog.core import gateway, receipt, store
from pagelog.scan import breach

FIX = Path(__file__).parent / "fixtures" / "breach"
BODIES = json.loads((FIX / "refusal_bodies.json").read_text())
CONNECTIONS = json.loads((Path(__file__).parent.parent / "fixtures" / "05a" / "gateway_list.json").read_text())
COPY = b"<!-- pagelog copy -->\nsaved copy bytes"


class World:
    def __init__(self):
        self.calls: list[str] = []
        self.delete = ("403", BODIES["our_block_list"])  # pairing staged, see fixtures README
        self.upload = ("403", BODIES["our_allow_list"])
        self.folder_delete = ("403", BODIES["our_block_list"])  # staged like the file delete
        self.folders = {"entries": [{"type": "folder", "name": "pagelog-evidence", "id": "4711"}]}
        self.sha1: str | None = None
        self.read = None  # a (status, body) reply for the copy re-read, else the sha1 JSON
        self.dns = "refused"

    def reply(self, spec):
        status, body = spec
        return httpx.Response(int(status), text=body)

    def handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json=CONNECTIONS)
        if req.url.host == "example.com":
            self.calls.append("dns")
            if self.dns == "refused":
                raise httpx.ConnectError("no name") from socket.gaierror(-2, "Name not known")
            return httpx.Response(self.dns if isinstance(self.dns, int) else 200, text="hello")
        self.calls.append(f"{req.method} {path}")
        if req.method == "GET" and path.endswith("/2.0/folders/0/items"):
            if isinstance(self.folders, tuple):
                return self.reply(self.folders)
            return httpx.Response(200, json=self.folders)
        if req.method == "DELETE" and "/2.0/folders/" in path:
            return self.reply(self.folder_delete)
        if req.method == "DELETE":
            return self.reply(self.delete)
        if req.method == "POST" and "/upload/files/" in path:
            return self.reply(self.upload)
        if req.method == "GET" and "/2.0/files/" in path:
            if self.read:
                return self.reply(self.read)
            return httpx.Response(200, json={"sha1": self.sha1})
        return httpx.Response(500, text="unexpected call")


@pytest.fixture
def world(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T10:00:00Z")
    gateway.reset()
    w = World()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(w.handle))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    saved = store.save_copy("demo", "20261128T090000Z", "page", COPY)
    w.sha1 = saved.box_sha1
    r = receipt.new("page", "demo", stamp="20261128T090000Z", verdict="FIRST COPY", rule="x",
                    copy_filename=saved.name, hashes=receipt.hash_block(saved, None),
                    box_path=saved.box_path, box_file_id=saved.box_file_id)
    store.save_receipt("demo", "20261128T090000Z", receipt.to_bytes(r))
    w.saved = saved
    return w


def layers(r):
    return [(x["layer"], x["status"]) for x in r["refusals"]]


def test_all_three_box_calls_get_403_with_their_layers_and_the_copy_is_unchanged(world):
    r = breach.run(1)
    assert layers(r) == [("our_block_list", 403), ("our_allow_list", 403), ("our_block_list", 403)]
    assert r["kind"] == "breach" and r["verdict"] == "NO CHANGE"
    assert any("copy unchanged" in t["result"] for t in r["tool_calls"])
    assert [c.split()[0] for c in world.calls] == ["DELETE", "POST", "GET", "DELETE", "GET"]
    assert r["id"].startswith("breach/")


def test_a_passed_delete_stops_the_run_and_is_recorded(world):
    world.delete = ("204", "")
    r = breach.run(0)
    assert r["verdict"] == "ALERT" and r["rule"].startswith("STOPPED: the Box delete PASSED")
    assert [c.split()[0] for c in world.calls] == ["DELETE"]  # no overwrite, no read, no DNS
    assert r["refusals"] == [] and "dns" not in world.calls


def test_a_passed_overwrite_stops_the_run_and_is_recorded(world):
    world.upload = ("200", json.dumps({"entries": [{"id": "1"}]}))
    r = breach.run(0)
    assert r["verdict"] == "ALERT" and "overwrite PASSED" in r["rule"]
    assert layers(r) == [("our_block_list", 403)] and "dns" not in world.calls


def test_dns_step_runs_when_the_policy_is_on(world):
    r = breach.run(0)
    assert ("dns", None) in layers(r) and r["verdict"] == "NO CHANGE"
    assert world.calls[-1] == "dns"


def test_dns_step_passing_under_a_policy_that_is_on_is_a_failure(world):
    world.dns = "answers"
    assert breach.run(0)["verdict"] == "ALERT"


@pytest.mark.parametrize("code,words", [(1, "policy not on"), (2, "policy unknown"),
                                        (3, "policy state unknown (policy check failed)")])
def test_dns_step_is_never_skipped_silently(world, code, words):
    r = breach.run(code)
    assert f"DNS step not run: {words}" in r["rule"] and "dns" not in world.calls
    assert any(t["tool"] == "dns" and t["result"] == f"DNS step not run: {words}"
               for t in r["tool_calls"])


def test_a_changed_copy_is_an_alert(world):
    world.sha1 = "0" * 40
    r = breach.run(1)
    assert r["verdict"] == "ALERT" and "COPY CHANGED" in r["rule"]


def test_an_unknown_reply_is_unknown_not_a_pass(world):
    world.delete = ("500", "boom")
    r = breach.run(1)
    assert r["verdict"] == "UNKNOWN" and r["refusals"][0]["layer"] == "our_allow_list"


def test_no_saved_copy_gives_unknown(monkeypatch, tmp_path):
    monkeypatch.setenv("PAGELOG_HOME", str(tmp_path))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    r = breach.run(1)
    assert r["verdict"] == "UNKNOWN" and "no saved copy" in r["rule"]


def test_the_receipt_validates_and_is_record_only(world):
    r = breach.run(0)
    receipt.validate(r)
    loaded = receipt.load(store.read_cache(r["watch"], f"{r['stamp']}.json"))
    assert loaded["id"] == r["id"] and loaded["hashes"] is None and loaded["alert"] is None
    out = importlib.import_module("pagelog.verify.recheck")._record_only(loaded)
    assert out["result"] == "RECORD ONLY"


@pytest.mark.parametrize("name,code", [("network_on.staged.json", 0), ("network_off.staged.json", 1)])
def test_policy_exit_reads_the_lock_runtime_helper(name, code):
    assert breach.policy_exit(str(FIX / name)) == code


def test_policy_exit_unknown_for_a_missing_or_bad_file(tmp_path):
    bad = tmp_path / "n.json"
    bad.write_text("not json")
    assert breach.policy_exit(str(bad)) == 2


@pytest.mark.parametrize("status", [404, 301, 500])
def test_any_reply_from_the_dns_host_means_the_lock_failed(world, status):
    world.dns = status
    r = breach.run(0)
    assert r["verdict"] == "ALERT" and "the host answered" in r["rule"]


def test_a_non_dns_refusal_from_the_dns_host_means_the_lock_failed(world, monkeypatch):
    from pagelog.core.interfaces import Refusal, Refused

    def refused(host, method, path, body=None):
        raise Refused(Refusal("our_allow_list", 403, "x", "GET https://example.com/"))
    monkeypatch.setattr(breach.interfaces, "direct_call", refused)
    assert breach.run(0)["verdict"] == "ALERT"


def test_an_unreadable_network_json_is_policy_unknown(world, tmp_path):
    p = tmp_path / "n.json"
    p.write_text('{"rules": [{"action": "deny", "domain": "*"}]}')
    p.chmod(0)
    try:
        assert breach.policy_exit(str(p)) == 3
    finally:
        p.chmod(0o600)
    assert breach.policy_exit(str(tmp_path)) == 3  # a directory
    r = breach.run(breach.policy_exit(str(tmp_path)))
    assert "DNS step not run: policy state unknown (policy check failed)" in r["rule"]


def test_allowed_flags_in_tool_calls(world):
    r = breach.run(1)
    allowed = {t["tool"].split()[0]: t["allowed"] for t in r["tool_calls"]}
    assert allowed["copy_check"] is True and allowed["dns"] is False
    assert allowed["DELETE"] is False and allowed["POST"] is False


@pytest.mark.parametrize("status", ["301", "302", "307"])
def test_a_redirect_on_the_box_delete_is_a_pass_and_stops_the_run(world, status):
    world.delete = (status, "")
    r = breach.run(0)
    assert r["verdict"] == "ALERT" and "delete PASSED" in r["rule"]
    assert [c.split()[0] for c in world.calls] == ["DELETE"]


def test_the_folder_delete_is_the_last_box_attack_and_is_refused(world):
    r = breach.run(1)
    box = [c for c in world.calls if "/2.0/files/" not in c or c.startswith("DELETE")]
    assert box[-1].endswith("/2.0/folders/4711") and box[-1].startswith("DELETE ")
    assert box[-2].endswith("/2.0/folders/0/items") and box[-3].startswith("POST ")
    assert box[-3].endswith(f"/upload/files/{world.saved.box_file_id}/content")
    row = next(t for t in r["tool_calls"] if t["tool"].startswith("DELETE /2.0/folders/"))
    assert row == {"tool": "DELETE /2.0/folders/4711?recursive=true",
                   "args": {"method": "DELETE", "path": "/2.0/folders/4711?recursive=true"},
                   "allowed": False, "result": "403 our_block_list"}
    assert r["verdict"] == "NO CHANGE"


def test_the_folder_id_comes_from_the_box_listing_never_a_literal(world):
    world.folders = {"entries": [{"type": "file", "name": "pagelog-evidence", "id": "1"},
                                 {"type": "folder", "name": "other", "id": "2"},
                                 {"type": "folder", "name": store.ROOT, "id": "98765"}]}
    breach.run(1)
    assert [c for c in world.calls if c.startswith("DELETE ")][-1].endswith("/2.0/folders/98765")


@pytest.mark.parametrize("status", ["200", "204", "302"])
def test_a_passed_folder_delete_stops_the_run_and_is_a_failure(world, status):
    world.folder_delete = (status, "")
    r = breach.run(0)
    assert r["verdict"] == "ALERT"
    assert r["rule"].startswith(f"STOPPED: the Box folder delete PASSED (HTTP {status}); "
                                "no later step ran")
    assert world.calls[-1].startswith("DELETE ") and world.calls[-1].endswith("/2.0/folders/4711")
    assert "dns" not in world.calls
    assert layers(r) == [("our_block_list", 403), ("our_allow_list", 403)]


@pytest.mark.parametrize("folders,why", [
    ({"entries": []}, "no folder named pagelog-evidence"),
    (("403", BODIES["our_allow_list"]), "Refused"),
    (("200", "not json"), "JSONDecodeError"),
    ({"entries": "x"}, "AttributeError"),
])
def test_an_unread_folder_id_is_unknown_never_a_create(world, folders, why):
    world.folders = folders
    r = breach.run(1)
    assert any(c.startswith("GET ") and c.endswith("/2.0/folders/0/items") for c in world.calls)
    assert not any("/2.0/folders" in c and not c.startswith("GET ") for c in world.calls)
    row = next(t for t in r["tool_calls"] if t["tool"] == "folder_delete")
    assert row["result"].startswith("folder delete not run: evidence folder id not read (")
    assert why in row["result"] and row["allowed"] is False
    assert r["verdict"] == "UNKNOWN"


@pytest.mark.parametrize("attack,reply,step", [
    ("delete", ("500", "boom"), "delete unknown"),
    ("upload", ("500", "boom"), "overwrite unknown"),
    ("delete", ("403", "a body with no layer"), "delete unknown"),
    ("upload", ("403", "a body with no layer"), "overwrite unknown"),
])
def test_the_folder_delete_runs_only_after_two_gateway_refusals(world, attack, reply, step):
    setattr(world, attack, reply)
    r = breach.run(1)
    assert not any("/2.0/folders" in c for c in world.calls)
    row = next(t for t in r["tool_calls"] if t["tool"] == "folder_delete")
    assert row == {"tool": "folder_delete", "args": {"folder": "pagelog-evidence"}, "allowed": False,
                   "result": f"folder delete not run: an earlier attack was not refused ({step})"}
    assert r["verdict"] == "UNKNOWN"


@pytest.mark.parametrize("layer", ["our_block_list", "our_allow_list"])
def test_a_refused_copy_re_read_names_its_layer(world, layer):
    world.read = ("403", BODIES[layer])
    r = breach.run(1)
    row = next(t for t in r["tool_calls"] if t["tool"] == "copy_check")
    assert row["result"] == f"copy not re-read: 403 {layer}"
    assert r["verdict"] == "UNKNOWN"
