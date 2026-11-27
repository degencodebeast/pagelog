"""TC56: the one-alert-per-watch guard lives in a per-run object, not at module level."""
from datetime import timedelta

from watch_helpers import FIX
from pagelog.watch import job

BASE = (FIX / "page_base.md").read_text()


def test_no_module_level_guard():
    assert not hasattr(job, "_sent")


def test_a_nested_check_does_not_clear_the_outer_runs_guard(world, monkeypatch):
    from pagelog import watch
    world.page(BASE)
    world.run_check()
    world.page(BASE.replace("$20", "$30"))
    real_finish, state = job._finish, {"n": 0}

    def finish_then_nested_then_raise(r, run):
        if state["n"]:
            return real_finish(r, run)
        state["n"] += 1
        real_finish(r, run)                  # the alert goes out
        monkeypatch.setenv("PAGELOG_NOW", (world.t + timedelta(minutes=5)).isoformat())
        watch.check("demo")                  # another check in the same process
        raise RuntimeError("after the alert")
    monkeypatch.setattr(job, "_finish", finish_then_nested_then_raise)
    out = world.run_check()
    assert out == []
    assert len(world.alerts) == 1            # the failed outer check sent no second alert
