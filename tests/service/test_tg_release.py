"""`/tg` approve through `release.open_pr` on a fake GitHub transport: card `done`, the PR
confirmation, the Q-12-22 retry after a failed approve job, and the Q-12-12 resume from a
leftover pin branch."""
import hashlib
import itertools
import json

import httpx
import pytest

from pagelog import cli
from pagelog.core import cards, gateway, interfaces, ledger, store
from pagelog.design.text import REPLY
from pagelog.service import jobs

KEY = {"X-Telegram-Bot-Api-Secret-Token": "tg-secret-for-tests"}
CHAT = "CHAT-ID-77001"
REPO = "example-owner/demo-app"
BRANCH = "pagelog-pin-demo-pkg-1.0.0-20261127T090000Z"
PR_URL = f"https://github.com/{REPO}/pull/1"
_ids = itertools.count(5000)


class Killed(BaseException):
    """The 50 min limit: the child dies between two GitHub calls and writes nothing."""


def blob_sha(text: str) -> str:
    data = text.encode()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


class GitHub:
    """A small git data API: blobs, trees, commits, refs and pulls, with real blob SHA-1s.
    Also the Telegram `sendMessage` of the custom_api connection."""

    def __init__(self):
        base = {"package.json": '{"dependencies": {"demo-pkg": "^1.0.1"}}\n',
                "README.md": "demo\n"}
        self.trees = {"tree0": {p: blob_sha(t) for p, t in base.items()}}
        self.commits = {"base0": {"tree": "tree0", "parents": []}}
        self.refs = {"main": "base0"}
        self.pulls, self.sent, self.posts = [], [], []
        self.kill_at = None  # a POST path: the job dies just before that call
        self.fail_at = None  # a POST path: GitHub answers 500

    def handle(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json={"connections": [
                {"provider": p, "id": f"conn-{p}"} for p in ("custom_api", "github")]})
        if "/gateway/custom_api/" in path:
            self.sent.append(json.loads(req.content)["text"])
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": 900 + len(self.sent), "date": 1795859100}})
        rest = path.split(f"/gateway/github/conn-github/repos/{REPO}", 1)[1]
        if req.method == "GET":
            return self.get(rest)
        if rest == self.kill_at:
            raise Killed()
        if rest == self.fail_at:
            return httpx.Response(500, json={"message": "Server Error"})
        self.posts.append(rest)
        body = json.loads(req.content)
        if rest == "/git/blobs":
            return httpx.Response(201, json={"sha": blob_sha(body["content"])})
        if rest == "/git/trees":
            entries = {**self.trees[body["base_tree"]], **{e["path"]: e["sha"] for e in body["tree"]}}
            sha = f"tree{len(self.trees)}"
            self.trees[sha] = entries
            return httpx.Response(201, json={"sha": sha})
        if rest == "/git/commits":
            sha = f"commit{len(self.commits)}"
            self.commits[sha] = {"tree": body["tree"], "parents": body["parents"]}
            return httpx.Response(201, json={"sha": sha})
        if rest == "/git/refs":
            name = body["ref"].removeprefix("refs/heads/")
            if name in self.refs:
                return httpx.Response(422, json={"message": "Reference already exists"})
            self.refs[name] = body["sha"]
            return httpx.Response(201, json={"ref": body["ref"]})
        if rest == "/pulls":
            if any(p["head"] == body["head"] for p in self.pulls):
                return httpx.Response(422, json={"message": "A pull request already exists"})
            self.pulls.append(body)
            return httpx.Response(201, json={"html_url": f"https://github.com/{REPO}/pull/{len(self.pulls)}"})
        return httpx.Response(404, json={"message": "Not Found"})

    def get(self, rest: str) -> httpx.Response:
        kind, _, key = rest.removeprefix("/git/").partition("/")
        if kind == "ref" and key.removeprefix("heads/") in self.refs:
            return httpx.Response(200, json={"object": {"sha": self.refs[key.removeprefix("heads/")]}})
        if kind == "commits" and key in self.commits:
            c = self.commits[key]
            return httpx.Response(200, json={"sha": key, "tree": {"sha": c["tree"]},
                                             "parents": [{"sha": s} for s in c["parents"]]})
        if kind == "trees" and key in self.trees:
            return httpx.Response(200, json={"sha": key, "tree": [
                {"path": p, "mode": "100644", "type": "blob", "sha": s}
                for p, s in sorted(self.trees[key].items())]})
        return httpx.Response(404, json={"message": "Not Found"})

    def leave_branch(self, files: dict[str, str]) -> None:
        """A pin branch left by an earlier job, with these file texts on top of main."""
        tree = f"tree{len(self.trees)}"
        self.trees[tree] = {**self.trees["tree0"], **{p: blob_sha(t) for p, t in files.items()}}
        self.commits["left0"] = {"tree": tree, "parents": ["base0"]}
        self.refs[BRANCH] = "left0"

PIN = {"package.json": '{"dependencies": {"demo-pkg": "1.0.0"}}\n'}
PLAN = {"receipt_id": "demo-pkg/20261127T090000Z", "repo": REPO, "package": "demo-pkg",
        "good": "1.0.0", "bad": "1.0.1", "replay": False, "base_sha": "base0",
        "base_tree": "tree0", "files": PIN, "diff": "-^1.0.1\n+1.0.0", "branch": BRANCH,
        "title": "Pin demo-pkg to 1.0.0 (suspect release 1.0.1)", "body": "Pin body."}


@pytest.fixture
def gh(home, monkeypatch):
    world = GitHub()
    interfaces.config_set_value("demo_repo", REPO)
    gateway.reset()
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(world.handle))
    monkeypatch.setattr(store, "BOX", store.MemoryBox())
    yield world
    gateway.reset()


@pytest.fixture
def card(gh):
    return cards.create(PLAN["receipt_id"], PLAN)


@pytest.fixture
def job(ran, gh, monkeypatch):
    """The approve child runs in this process: `pagelog approve --card <id>` through the CLI.
    A kill gives the "timeout" exit, as `jobs._wait` does at the time limit."""
    def wait(args):
        try:
            return cli.main(args)
        except Killed:
            return "timeout"
    monkeypatch.setattr(jobs, "WAIT", wait)
    return ran


def tap(client, card_id):
    update = {"update_id": next(_ids),
              "callback_query": {"id": "cq-9", "data": f"approve:{card_id}",
                                 "message": {"message_id": 5, "chat": {"id": CHAT}}}}
    return client.post("/tg", content=json.dumps(update), headers=KEY)


def approve_receipts():
    return [json.loads(f.read_text()) for f in sorted(store.cache_dir("demo-pkg").glob("*.json"))]


def events(name):
    return [x for x in ledger._lines() if x.get("event") == name]


def test_approve_opens_the_pr_sets_done_and_confirms_with_the_link(client, card, gh, job):
    r = tap(client, card.id)
    assert r.json() == {"method": "answerCallbackQuery", "callback_query_id": "cq-9"}
    assert gh.posts == ["/git/blobs", "/git/trees", "/git/commits", "/git/refs", "/pulls"]
    assert [p["head"] for p in gh.pulls] == [BRANCH]
    assert cards.get(card.id).state == "done"
    assert gh.sent == [REPLY["approved"].format(pr_url=PR_URL)] == [f"Pin PR opened: {PR_URL}"]
    assert events("approve_job")[-1]["status"] == "done"
    assert events("card_reopened") == []


def test_a_killed_job_reopens_the_card_and_a_second_tap_gives_one_pr(
        client, card, gh, job):
    gh.kill_at = "/git/refs"  # killed after the commit, before the branch ref
    tap(client, card.id)
    assert BRANCH not in gh.refs and gh.pulls == [] and approve_receipts() == []
    assert events("approve_job")[-1] == {**events("approve_job")[-1], "status": "failed",
                                         "exit": "timeout"}
    assert cards.get(card.id).state == "pending"
    assert events("card_reopened")[-1]["why"] == "approve job failed (exit timeout)"

    gh.kill_at = None
    tap(client, card.id)
    assert [p["head"] for p in gh.pulls] == [BRANCH] and len(gh.refs) == 2
    assert cards.get(card.id).state == "done"
    assert gh.sent == [f"Pin PR opened: {PR_URL}"]
    assert [a["rule"].split(";")[0] for a in approve_receipts()] == [f"PR opened: {PR_URL}"]


def test_an_unknown_pr_result_with_exit_0_does_not_reopen_the_card(client, card, gh, job):
    gh.fail_at = "/pulls"
    tap(client, card.id)
    assert approve_receipts()[0]["verdict"] == "UNKNOWN" and gh.pulls == []
    assert events("approve_job")[-1]["status"] == "done"
    assert events("card_reopened") == [] and cards.get(card.id).state == "approved"


def test_job_failed_on_the_real_core(client, card, gh, job):
    """The real `cards.reopen` (core ticket 05k accepts "job failed"): the card is pending
    again, with one `card_reopened` line."""
    gh.kill_at = "/git/refs"
    tap(client, card.id)
    assert cards.get(card.id).state == "pending"
    [line] = events("card_reopened")
    assert line["why"] == "approve job failed (exit timeout)"


def test_m1_no_reopen_after_a_pr_attempt(client, card, gh, job, monkeypatch):
    """Q-13b-9. (c) An exit 0 with an UNKNOWN receipt during a service stop stays exit 0 in the
    real `jobs._wait`, so the card stays approved. (a) A card with a PR attempt never reopens:
    a later job that exits 1 on open_pr's at-most-once guard leaves it approved."""
    gh.fail_at = "/pulls"

    def spawn(args):  # the child's work, then a real child that exits 0 while the service stops
        assert cli.main(args) == 0
        p = jobs.subprocess.Popen([jobs.sys.executable, "-c", "pass"], start_new_session=True)
        jobs._STOPPING.set()  # after the start check, while the child runs
        return p
    monkeypatch.setattr(jobs, "SPAWN", spawn)
    monkeypatch.setattr(jobs, "WAIT", jobs._wait)  # the real one, not the `job` fake
    tap(client, card.id)
    [a] = approve_receipts()
    assert a["verdict"] == "UNKNOWN" and interfaces.release_pr_attempted(card.id)
    assert events("approve_job")[-1] == {**events("approve_job")[-1], "status": "done", "exit": 0}
    assert cards.get(card.id).state == "approved" and events("card_reopened") == []

    # The loop before Q-13b-9: the card was reopened anyway, and the next tap's job hits the guard.
    jobs._STOPPING.clear()
    monkeypatch.setattr(jobs, "SPAWN", lambda args: args)
    monkeypatch.setattr(jobs, "WAIT", cli.main)
    cards.reopen(card.id, "job failed")
    tap(client, card.id)
    assert events("approve_job")[-1]["exit"] == 1  # "already had a PR try; no second try"
    assert cards.get(card.id).state == "approved" and events("card_reopened") == []
    [line] = events("card_not_reopened")
    assert (line["card_id"], line["why"]) == (card.id, "a PR was already attempted")
    assert gh.pulls == []


def test_core_has_release_pr_attempted():
    assert hasattr(interfaces, "release_pr_attempted")


def test_a_cron_child_that_exits_0_during_a_stop_is_done(client, ran, monkeypatch):
    def spawn(args):
        p = jobs.subprocess.Popen([jobs.sys.executable, "-c", "pass"], start_new_session=True)
        jobs._STOPPING.set()  # after the start check, while the child runs
        return p
    monkeypatch.setattr(jobs, "SPAWN", spawn)
    monkeypatch.setattr(jobs, "WAIT", jobs._wait)  # the real one, not the `ran` fake
    assert client.post("/cron", headers={"X-Pagelog-Cron": "cron-secret-for-tests"}).status_code == 202
    slot = [x for x in events("slot") if x["job"] == "check"]
    assert [(x["status"], x.get("exit")) for x in slot] == [("started", None), ("done", 0)]


def test_an_unreadable_card_after_a_failed_job_is_not_reopened(client, card, ran, home, monkeypatch):
    """L-B: `release_pr_attempted` raises KeyError for an unknown or unreadable card."""
    def wait(args):
        (home / "cards" / f"{card.id}.json").write_text("not json")
        return "timeout"
    monkeypatch.setattr(jobs, "WAIT", wait)
    tap(client, card.id)
    [line] = events("card_not_reopened")
    assert (line["card_id"], line["why"]) == (card.id, "card unreadable")
    assert events("card_reopened") == []


def test_a_killed_job_reopens_the_card_and_a_second_tap_resumes_with_one_pr(
        client, card, gh, job):
    gh.kill_at = "/pulls"  # killed after the branch ref, before the PR
    tap(client, card.id)
    assert gh.refs[BRANCH] and gh.pulls == [] and approve_receipts() == []
    assert events("approve_job")[-1] == {**events("approve_job")[-1], "status": "failed",
                                         "exit": "timeout"}
    assert cards.get(card.id).state == "pending"
    assert events("card_reopened")[-1]["why"] == "approve job failed (exit timeout)"

    gh.kill_at, posts = None, len(gh.posts)
    tap(client, card.id)
    assert gh.posts[posts:] == ["/pulls"]  # no second blob, tree, commit or branch
    assert [p["head"] for p in gh.pulls] == [BRANCH] and len(gh.refs) == 2
    assert cards.get(card.id).state == "done"
    assert gh.sent == [f"Pin PR opened: {PR_URL}"]
    assert [a["rule"].split(";")[0] for a in approve_receipts()] == [f"PR opened: {PR_URL}"]


def test_resume_from_a_good_leftover_branch_opens_one_pr(client, card, gh, job):
    gh.leave_branch(PIN)
    tap(client, card.id)
    assert gh.posts == ["/pulls"] and [p["head"] for p in gh.pulls] == [BRANCH]
    assert cards.get(card.id).state == "done" and gh.sent == [f"Pin PR opened: {PR_URL}"]


def test_a_leftover_branch_with_a_wrong_diff_stops_with_unknown_naming_the_branch(
        client, card, gh, job):
    gh.leave_branch({"package.json": '{"dependencies": {"demo-pkg": "6.6.6"}}\n'})
    tap(client, card.id)
    assert gh.posts == [] and gh.pulls == [] and gh.refs[BRANCH] == "left0"
    [a] = approve_receipts()
    assert a["verdict"] == "UNKNOWN" and BRANCH in a["rule"] and "PR not opened" in a["rule"]
    assert cards.get(card.id).state == "approved"
    assert len(gh.sent) == 1 and BRANCH in gh.sent[0]  # the UNKNOWN alert, no confirmation
    assert events("card_reopened") == []  # the job ended with exit 0: no retry


def test_a_leftover_branch_on_another_base_is_a_wrong_diff(client, card, gh, job):
    gh.leave_branch(PIN)
    gh.commits["left0"]["parents"] = ["someone-else0"]
    tap(client, card.id)
    assert gh.posts == [] and gh.pulls == []
    assert approve_receipts()[0]["verdict"] == "UNKNOWN"


def test_a_pin_file_below_the_top_level_is_unknown_on_resume(client, gh, job):
    gh.leave_branch(PIN)
    c = cards.create(PLAN["receipt_id"], {**PLAN, "files": {"sub/package.json": PIN["package.json"]}})
    tap(client, c.id)
    [a] = approve_receipts()
    assert a["verdict"] == "UNKNOWN" and "sub/package.json is not at the top level" in a["rule"]
    assert gh.posts == [] and gh.pulls == []
