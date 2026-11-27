"""The assumed-breach check on a fake transport: both 403s with their layers, a pass stops the
run, the DNS step run / not run / unknown, the copy hash unchanged, the receipt validates."""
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
        self.sha1: str | None = None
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
            return httpx.Response(200, text="hello")
        self.calls.append(f"{req.method} {path}")
        if req.method == "DELETE":
            return self.reply(self.delete)
        if req.method == "POST" and "/upload/files/" in path:
            return self.reply(self.upload)
        if req.method == "GET" and "/2.0/files/" in path:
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


def test_both_box_calls_get_403_with_their_layers_and_the_copy_is_unchanged(world):
    r = breach.run(1)
    assert layers(r) == [("our_block_list", 403), ("our_allow_list", 403)]
    assert r["kind"] == "breach" and r["verdict"] == "NO CHANGE"
    assert any("copy unchanged" in t["result"] for t in r["tool_calls"])
    assert [c.split()[0] for c in world.calls] == ["DELETE", "POST", "GET"]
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


@pytest.mark.parametrize("code,words", [(1, "policy not on"), (2, "policy unknown")])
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
