"""`/cron`: secret hash, one call per job per 5 minutes, slot records, Task hold, child job (G3, G4)."""
from pagelog.core import interfaces

KEY = {"X-Pagelog-Cron": "cron-secret-for-tests"}  # the conftest stores its SHA-256 as "cron"
DAY = "2026-11-27"


def _slots():
    return [(x["job"], x["status"]) for x in interfaces.ledger_read(DAY) if x["event"] == "slot"]


def test_no_or_wrong_secret_is_401_and_starts_nothing(client, ran):
    assert client.post("/cron").status_code == 401
    assert client.post("/cron", headers={"X-Pagelog-Cron": "wrong"}).status_code == 401
    assert client.get("/cron").status_code == 405
    assert ran["args"] == [] and _slots() == []


def test_check_job_runs_under_a_task_hold(client, ran, no_paid):
    r = client.post("/cron", headers=KEY)
    assert r.status_code == 202
    assert ran["args"] == [["check", "--all"]]
    assert ran["holds"] == ran["released"] == ["pagelog-check-20261127t100030z"]
    assert _slots() == [("check", "started"), ("check", "done")]


def test_summary_job(client, ran):
    assert client.post("/cron?job=summary", headers=KEY).status_code == 202
    assert ran["args"] == [["summary"]]


def test_unknown_job_is_400(client, ran):
    assert client.post("/cron?job=rm", headers=KEY).status_code == 400
    assert ran["args"] == []


def test_one_call_per_job_per_5_minutes(client, ran, monkeypatch):
    assert client.post("/cron", headers=KEY).status_code == 202
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:05:29+00:00")  # 4 min 59 s later
    assert client.post("/cron", headers=KEY).status_code == 429
    assert client.post("/cron?job=summary", headers=KEY).status_code == 202  # its own window
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:05:31+00:00")
    assert client.post("/cron", headers=KEY).status_code == 202
    assert ran["args"] == [["check", "--all"], ["summary"], ["check", "--all"]]
    assert ("check", "doubled") in _slots()


def test_task_hold_failure_is_a_missed_slot_and_no_job(client, ran):
    ran["hold_fails"] = True
    assert client.post("/cron", headers=KEY).status_code == 202
    assert ran["args"] == []
    assert _slots() == [("check", "started"), ("check", "missed")]


def test_a_slot_with_no_end_is_recovered_by_the_next_call(client, ran, monkeypatch):
    interfaces.ledger_append({"event": "slot", "job": "check", "status": "started"})
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:06:00+00:00")
    assert client.post("/cron", headers=KEY).status_code == 202
    assert _slots() == [("check", "started"), ("check", "recovered"), ("check", "started"),
                        ("check", "done")]


def test_a_running_job_makes_the_next_call_busy_not_recovered(client, ran, monkeypatch):
    from pagelog.service import app as service_app
    interfaces.ledger_append({"event": "slot", "job": "check", "status": "started"})
    monkeypatch.setattr(service_app, "_RUNNING", {"check"})
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:06:00+00:00")
    assert client.post("/cron", headers=KEY).status_code == 429
    assert _slots() == [("check", "started"), ("check", "busy")]
    assert ran["args"] == []


def test_the_running_mark_clears_after_the_job(client, ran, monkeypatch):
    from pagelog.service import app as service_app
    assert client.post("/cron", headers=KEY).status_code == 202
    assert service_app._RUNNING == set()


def test_a_failed_slot_is_an_end_so_no_recovered(client, ran, monkeypatch):
    from pagelog.service import jobs
    monkeypatch.setattr(jobs, "WAIT", lambda proc: 1)
    assert client.post("/cron", headers=KEY).status_code == 202
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:06:00+00:00")
    assert client.post("/cron", headers=KEY).status_code == 202
    assert _slots() == [("check", "started"), ("check", "failed"),
                        ("check", "started"), ("check", "failed")]
