"""TC88: a non-final Apify run is finished by reads of the same run's dataset, never a second run."""
import pytest

from watch_helpers import FIX
from pagelog.core import config
from pagelog.watch import fetching

BASE = (FIX / "page_base.md").read_text()
READY = {"data": {"id": "R1", "defaultDatasetId": "D1", "status": "READY"}}
GOOD = {"markdown": BASE, "fetch": {"httpStatusCode": 200, "loadedUrl": "https://example.test/p"}}


@pytest.fixture
def slept(monkeypatch, world):
    s: list[float] = []
    monkeypatch.setattr(fetching, "SLEEP", s.append, raising=False)
    yield s
    assert sum(m == "POST" for m, _ in world.requests) == 1   # never a second run


def reads(world):
    return [u for m, u in world.requests if m == "GET"]


def test_post_waits_at_most_60_seconds(world, slept):
    config.set_value("watch.demo.render_wait_ms", "3000")
    world.page(BASE)
    world.run_check()
    post = [u for m, u in world.requests if m == "POST"]
    assert len(post) == 1 and "waitForFinish=60&" in post[0]


def test_ready_then_items_on_read_2_gives_the_normal_result(world, slept):
    world.run = READY
    world.reads = [[], [GOOD]]
    r = world.run_check()[0]
    assert r["verdict"] == "FIRST COPY"
    assert reads(world) == [reads(world)[0]] * 2 and reads(world)[0].endswith("/v2/datasets/D1/items")
    assert slept == [20]
    assert not any(e["event"] == "fetch_pending" for e in world.ledger())
    assert r["cost"]["total"] == 0.002          # one fetch charge: the hold


def test_empty_after_4_reads_is_unknown_with_ids(world, slept):
    world.run = READY
    world.reads = [[], [], [], []]
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and r["apify_run"] == "R1" and r["apify_dataset"] == "D1"
    assert len(reads(world)) == 4 and slept == [20, 20, 20]
    pending = [e for e in world.ledger() if e["event"] == "fetch_pending"]
    assert pending == [{**pending[0], "run_id": "R1", "dataset_id": "D1",
                        "what": "run not final after 4 dataset reads"}]


@pytest.mark.parametrize("status", [403, 500])
def test_a_refused_or_failed_read_stops_with_no_further_read(world, slept, status):
    world.run = READY
    world.reads = [[], status, [GOOD]]
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and len(reads(world)) == 2 and slept == [20]
    if status == 403:
        assert r["refusals"][0]["layer"] == "our_allow_list"
    assert not any(e["event"] == "fetch_pending" for e in world.ledger())


def test_an_item_that_fails_the_checks_is_unknown_with_no_further_read(world, slept):
    world.run = READY
    world.reads = [[{"markdown": "short", "fetch": {"httpStatusCode": 200}}], [GOOD]]
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and "page too short" in r["rule"]
    assert len(reads(world)) == 1 and slept == []


def test_a_final_failed_run_reads_no_dataset(world, slept):
    world.run = {"data": {"id": "R1", "defaultDatasetId": "D1", "status": "FAILED"}}
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and reads(world) == [] and slept == []


@pytest.mark.parametrize("reply", [{}, ""])
def test_a_non_list_read_is_a_shape_error_with_no_further_read(world, slept, reply):
    world.run = READY
    world.reads = [reply, [GOOD]]
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and "Apify reply has an unexpected shape" in r["rule"]
    assert len(reads(world)) == 1 and slept == []
    assert not any(e["event"] == "fetch_pending" for e in world.ledger())


@pytest.mark.parametrize("run", [{"id": "R1", "status": "READY"},
                                 {"id": "R1", "defaultDatasetId": None, "status": "READY"}])
def test_a_non_final_run_with_no_dataset_id_is_a_shape_error_with_no_read(world, slept, run):
    world.run = {"data": run}
    world.reads = [[GOOD]]
    r = world.run_check()[0]
    assert r["verdict"] == "UNKNOWN" and "Apify reply has an unexpected shape" in r["rule"]
    assert reads(world) == [] and slept == []
    assert not any(e["event"] == "fetch_pending" for e in world.ledger())
    assert any(e["event"] == "fetch_run" and e["run_id"] == "R1" for e in world.ledger())
