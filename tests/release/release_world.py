"""Offline world for the release tests and the replay run: fake gateway transport (S1) with
Apify, GitHub, Anthropic and OSV replies from fixtures, in-memory Box (S2), fixed clock (S3),
fake npm runner (S7), and fake alert functions that return `CardSent`."""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any

import httpx

from pagelog.alert import SENT_AT_ONCE
from pagelog.core import gateway, interfaces, store
from pagelog.core.interfaces import CardSent
from pagelog.release import pin

FIX = Path(__file__).parent.parent / "fixtures" / "13a"
REPLAY = FIX / "axios_replay.json"
TESTPKG = FIX / "testpkg_record.synthetic.json"
DEMO = "example-owner/demo-app"
CONNECTIONS = {"connections": [{"provider": p, "id": f"conn-{p}"} for p in
                               ("anthropic", "apify", "box", "custom_api", "github", "openrouter")]}


def synthetic_dist(v: str) -> dict[str, str]:
    """The synthetic `dist` of a test package version, as in testpkg_record.synthetic.json."""
    return {"tarball": f"https://registry.npmjs.org/pagelog-test-package/-/pagelog-test-package-{v}.tgz",
            "integrity": f"sha512-synthetic-{v}"}


def synthetic_lock(v: str) -> dict[str, str]:
    """A fake lockfile entry of the test package at `v`, matching `synthetic_dist(v)`."""
    d = synthetic_dist(v)
    return {"version": v, "resolved": d["tarball"], "integrity": d["integrity"]}


def s7(which: str) -> dict[str, str]:
    return {n: (FIX / "s7" / which / n).read_text() for n in pin.FILES}


def tool_use(name: str, args: dict[str, Any], n: int) -> dict[str, Any]:
    return {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": [{"type": "tool_use", "id": f"toolu_{n}", "name": name, "input": args}],
            "stop_reason": "tool_use", "stop_sequence": None,
            "usage": {"input_tokens": 600 * n, "output_tokens": 60}}


def text(line: str, n: int) -> dict[str, Any]:
    return {"id": f"msg_{n}", "type": "message", "role": "assistant", "model": "claude-haiku-5-5",
            "content": [{"type": "text", "text": line}], "stop_reason": "end_turn",
            "stop_sequence": None, "usage": {"input_tokens": 600 * n, "output_tokens": 50}}


def axios_script() -> list[dict[str, Any]]:
    calls = [("npm_record", {"package": "axios", "version": "1.14.1"}),
             ("advisory", {"package": "axios", "version": "1.14.1"}),
             ("github_tags", {"repo": "axios/axios", "prefix": "v1.14"}),
             ("repos_using", {"package": "axios"}),
             ("release_page", {})]
    out = [tool_use(n, a, i + 1) for i, (n, a) in enumerate(calls)]
    out.append(text("1.14.1 adds plain-crypto-js and has no v1.14.1 tag; OSV lists "
                    "GHSA-fw8c-xr5c-95f9 (a malicious release); demo range allows 1.14.1; lockfile pins 1.14.0.",
                    len(calls) + 1))
    return out


class World:
    def __init__(self, monkeypatch, home: Path, record: Path = REPLAY):
        self.record = json.loads(record.read_text())
        self.script: list[dict[str, Any]] = []
        self.model_requests: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.refuse: dict[str, str] = {}     # path regex -> 403 body
        self.tags: list[str] = [t["name"] for t in
                                json.loads((FIX / "axios_tags.synthetic.json").read_text())["tags"]]
        self.demo = s7("before")
        self.runner_out = s7("after")
        self.cards: list[dict[str, Any]] = []
        self.alerts: list[dict[str, Any]] = []
        self.confirmed: list[str] = []
        self.pulls: list[dict[str, Any]] = []
        self.telegram: list[dict[str, Any]] = []
        self._runs: dict[str, tuple[str, str]] = {}
        self.apify_usd: float | None = None   # a real run cost on each Apify run reply (13l)
        monkeypatch.setenv("PAGELOG_HOME", str(home))
        monkeypatch.setenv("PAGELOG_NOW", "2026-11-28T09:40:00Z")
        interfaces.config_set_value("demo_repo", DEMO)
        gateway.reset()
        monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(self.handle))
        monkeypatch.setattr(store, "BOX", store.MemoryBox())
        monkeypatch.setattr(pin, "RUNNER", self.runner)
        monkeypatch.setattr(interfaces, "alert_fix_card", self.fix_card)
        monkeypatch.setattr(interfaces, "alert_send", self.alert_send)
        monkeypatch.setattr(interfaces, "alert_confirm_pr", self.confirmed.append)

    # ---- fakes for the alert module (ticket 08 is not merged) ----
    def fix_card(self, investigation: dict[str, Any]) -> CardSent:
        r = investigation["receipt"]
        snapshot = json.loads(json.dumps(r))
        card = interfaces.cards_create(r["id"], investigation["plan"])
        self.cards.append({"receipt": snapshot, "found": investigation["found"], "card": card,
                           "stop": investigation.get("stop")})
        return CardSent(card=card, message_id=4242, date=1795859000)

    def alert_send(self, r: dict[str, Any]) -> dict[str, Any]:
        if r.get("verdict") not in SENT_AT_ONCE:   # the gate of alert.send: REVIEW waits for the summary
            raise ValueError(f"{r.get('verdict')} is not sent at once")
        self.alerts.append(json.loads(json.dumps(r)))
        h = ((r.get("hashes") or {}).get("file_sha256") or {}).get("value")
        return {"message_id": 77, "date": 1795859001, "prefix": h[:16] if h else None,
                "prefix_of": "file_sha256" if h else None}

    def runner(self, package: str, good: str, files: dict[str, str]) -> dict[str, str]:
        self.calls.append(f"npm install {package}@{good}")
        return dict(self.runner_out)

    # ---- the fake transport ----
    def handle(self, req: httpx.Request) -> httpx.Response:
        url, path = str(req.url), req.url.path
        self.calls.append(f"{req.method} {url}")
        for pat, body in self.refuse.items():
            if re.search(pat, url):
                return httpx.Response(403, text=body)
        if path.endswith("/gateway/list"):
            return httpx.Response(200, json=CONNECTIONS)
        if "/gateway/anthropic/" in path:
            body = json.loads(req.content)
            self.model_requests.append({"headers": dict(req.headers), "body": body})
            if not self.script:
                return httpx.Response(500, text="no scripted reply")
            reply = self.script.pop(0)   # a reply, or a function of the request body (13l)
            return httpx.Response(200, json=reply(body) if callable(reply) else reply)
        if "/gateway/custom_api/" in path:  # Telegram Bot API, recorded reply shape
            self.telegram.append(json.loads(req.content))
            return httpx.Response(200, json={"ok": True, "result": {
                "message_id": 900 + len(self.telegram), "date": 1795859100}})
        if "/gateway/apify/" in path:
            return self.apify(req)
        if "/gateway/github/" in path:
            return self.github(req, path.split("/gateway/github/conn-github", 1)[1])
        if req.url.host == "api.osv.dev":
            return httpx.Response(200, content=(FIX / "osv_axios_1.14.1.synthetic.json").read_bytes())
        return httpx.Response(500, text="unexpected call")

    def apify(self, req: httpx.Request) -> httpx.Response:
        if req.method == "POST":
            body = json.loads(req.content)
            rid = f"run{len(self._runs) + 1}"
            self._runs[rid] = (body["url"], body["formats"][0])
            data = {"id": rid, "defaultDatasetId": f"ds-{rid}", "status": "SUCCEEDED"}
            if self.apify_usd is not None:   # the recorded shape of tests/fixtures/07/apify_run_ok.json
                data.update(chargedEventCounts={"apify-actor-start": 1, "fetch": 0},
                            usageTotalUsd=self.apify_usd)
            return httpx.Response(200, json={"data": data})
        rid = re.search(r"/datasets/ds-(\w+)/items", req.url.path).group(1)
        url, fmt = self._runs[rid]
        m = re.fullmatch(r"https://registry\.npmjs\.org/([^/]+)(?:/(.+))?", url)
        if m and m.group(2):
            content = json.dumps(self.record["versions"][m.group(2)])
        elif m:
            content = json.dumps(self.record)
        else:
            content = (FIX / "release_page.synthetic.md").read_text()
        return httpx.Response(200, json=[{fmt: content, "fetch": {"httpStatusCode": 200}}])

    def github(self, req: httpx.Request, path: str) -> httpx.Response:
        if path.endswith("/tags"):   # GitHub paging: page from 1, per_page default 30
            page = int(req.url.params.get("page", "1"))
            per = int(req.url.params.get("per_page", "30"))
            return httpx.Response(200, json=[{"name": t} for t in
                                             self.tags[(page - 1) * per:page * per]])
        repo = f"/repos/{DEMO}"
        if not path.startswith(repo):
            return httpx.Response(403, text="endpoint is not in allowed list")
        rest = path[len(repo):]
        if req.method == "GET":
            if rest == "/git/ref/heads/main":
                return httpx.Response(200, json={"object": {"sha": "c0ffee01"}})
            if rest == "/git/commits/c0ffee01":
                return httpx.Response(200, json={"tree": {"sha": "7ree0001"}})
            if rest == "/git/trees/7ree0001":
                return httpx.Response(200, json={"tree": [
                    {"path": n, "type": "blob", "sha": f"blob-{n}"} for n in self.demo]})
            m = re.fullmatch(r"/git/blobs/blob-(.+)", rest)
            if m:
                return httpx.Response(200, json={"content": base64.b64encode(
                    self.demo[m.group(1)].encode()).decode(), "encoding": "base64"})
            return httpx.Response(404, text="not found")
        body = json.loads(req.content)
        if rest == "/pulls":
            self.pulls.append(body)
            return httpx.Response(201, json={"html_url": "https://github.com/example/pull/2"})
        return httpx.Response(201, json={"sha": f"sha-{rest.rsplit('/', 1)[-1]}-{len(self.calls)}"})
