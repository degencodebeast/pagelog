"""TC86, Q-13j-3 and Q-13j-4: the tag-read line stays in the receipt and is left out of the
pin PR body, before the 20-line cut and its "and N more" count."""
import copy
import json

from release_world import REPLAY, axios_script
from pagelog import release
from pagelog.core import cards, store
from pagelog.core.interfaces import WatchConfig
from pagelog.release import pr

AXIOS = WatchConfig(slug="axios", kind="npm", npm_package="axios")
TAG_READ = "tags read: 1 pages, 4 tags"


def check(world, saved=REPLAY):
    world.script = axios_script()
    return release.dispatch(AXIOS, replay=str(saved))


def pr_body(world, monkeypatch, r):
    cid = r["package"]["card_id"]
    cards.decide(cid, "approved")
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:45:00Z")
    assert "PR opened" in release.open_pr(cid)["rule"]
    return world.pulls[0]["body"]


def with_gone_versions(tmp_path, n):
    """The replay record plus n versions in `time` but gone from `versions`: n more rule lines."""
    doc = json.loads(REPLAY.read_text())
    doc["time"].update({f"0.0.{i}": "2020-01-01T00:00:00.000Z" for i in range(n)})
    saved = tmp_path / f"gone_{n}.json"
    saved.write_text(json.dumps(doc))
    return saved


def shown(body):
    lines = body.splitlines()
    i = lines.index("Evidence (code rules):")
    return lines[i + 1:lines.index("", i)]


def test_the_pr_body_leaves_out_the_tag_read_line(world, monkeypatch):
    r = check(world)
    assert TAG_READ in r["package"]["evidence"]
    body = pr_body(world, monkeypatch, r)
    assert "Evidence (code rules):" in body and "tags read:" not in body
    saved = json.loads(store.read_cache("axios", f"{r['stamp']}.json"))
    assert TAG_READ in saved["package"]["evidence"]


def test_the_pr_body_leaves_out_the_too_many_tags_line(world):
    # an over-cap check has no judged clean version, so no card: pr.body is called directly
    # on this check's receipt with the tag line swapped for the over-cap line
    r = check(world)
    too_many = "tag list not used: too many tags (more than 2000)"
    r["package"]["evidence"] = [too_many if e == TAG_READ else e for e in r["package"]["evidence"]]
    assert too_many in r["package"]["evidence"]
    body = pr.body(r, [])
    assert "Evidence (code rules):" in body and "tag list not used:" not in body


def test_21_rule_lines_and_the_tag_line_show_20_and_1_more(world, monkeypatch, tmp_path):
    r = check(world, with_gone_versions(tmp_path, 16))
    ev = r["package"]["evidence"]
    assert len(ev) == 22 and TAG_READ in ev
    lines = shown(pr_body(world, monkeypatch, r))
    assert len(lines) == 21 and lines[-1] == "- and 1 more lines in the receipt"
    assert not any("tags read:" in x for x in lines)


def test_the_more_lines_count_leaves_out_the_tag_read_line(world, monkeypatch, tmp_path):
    r = check(world, with_gone_versions(tmp_path, 25))
    ev = r["package"]["evidence"]
    assert TAG_READ in ev and len(ev) > 21
    body = pr_body(world, monkeypatch, r)
    assert "tags read:" not in body
    assert f"- and {len(ev) - 1 - 20} more lines in the receipt" in body.splitlines()


def test_pr_body_leaves_the_receipt_unchanged(world):
    r = check(world)
    before = copy.deepcopy(r)
    pr.body(r, [])
    assert r == before and TAG_READ in r["package"]["evidence"]


def test_a_dependency_named_like_the_tag_line_keeps_its_line_in_the_pr_body(world, monkeypatch, tmp_path):
    # Q-13j-5: only Pagelog's own tag-read lines are left out, not a rule line that starts the same
    doc = json.loads(REPLAY.read_text())
    doc["versions"]["1.14.1"]["dependencies"]["tags read: x"] = "^1.0.0"
    saved = tmp_path / "dep_named_like_the_tag_line.json"
    saved.write_text(json.dumps(doc))
    r = check(world, saved)
    dep = "tags read: x@^1.0.0 is new since 1.14.0"
    assert dep in r["package"]["evidence"] and TAG_READ in r["package"]["evidence"]
    lines = shown(pr_body(world, monkeypatch, r))
    assert "- " + dep.replace("@", "\uff20") in lines   # the body writes @ as a full-width sign
    assert f"- {TAG_READ}" not in lines
