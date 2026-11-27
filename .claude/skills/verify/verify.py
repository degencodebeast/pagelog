#!/usr/bin/env python3
"""The one verify helper for Pagelog. Python 3.8+ stdlib only.

Usage: verify.py {doctor|unit|budget|scene <name>|live <name> --live|cleanup} [--evidence DIR]

Default mode is offline and free: Doctor, unit tests, `pagelog budget`, and a fixture
drive of the page-loop scene. Live mode (paid calls, a real Telegram message, a Sprite)
refuses to start unless `--live` and PAGELOG_LIVE=1 are both set. The builder starts it.
The evidence folder comes from --evidence or the PAGELOG_EVIDENCE env var.
"""
import argparse
import ctypes
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SCENES = ["page-loop"]  # scenes with code today; the rest are in features/README.md
LOCK = os.path.join(ROOT, "uv.lock")
TMP_MARK = os.path.join(tempfile.gettempdir(), "pagelog-verify-home")


def uv_env(home=None):
    env = dict(os.environ)
    env.pop("VIRTUAL_ENV", None)
    env["UV_OFFLINE"] = "1"
    if home:  # keep the real uv cache, but give pagelog a throwaway HOME
        cache = subprocess.run(["uv", "cache", "dir"], capture_output=True, text=True,
                               env=env).stdout.strip()
        env.update(HOME=home, UV_CACHE_DIR=cache)
    return env


def mask(text):
    """Hide gateway connection ids and chat ids before any text is saved."""
    text = re.sub(r"(/v1/gateway/[a-z_]+/)[A-Za-z0-9_-]+", r"\1<masked>", text)
    text = re.sub(r"(\"chat_id\"\s*:\s*)\"?-?\d+\"?", r"\1\"<masked>\"", text)
    return text


def evidence_dir(args):
    d = args.evidence or os.environ.get("PAGELOG_EVIDENCE")
    if not d:
        sys.exit("No evidence folder. Pass --evidence DIR or set PAGELOG_EVIDENCE.")
    os.makedirs(d, exist_ok=True)
    return d


def run(cmd, **kw):
    return subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True, **kw)


# ---------- Doctor ----------

def screen_recording_granted():
    """CGPreflightScreenCaptureAccess reads the grant and never shows a dialog."""
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        return bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:
        return None


def doctor(args=None):
    checks = []
    ev = (getattr(args, "evidence", None) or os.environ.get("PAGELOG_EVIDENCE"))

    def add(name, ok, detail, needed_for="default"):
        checks.append((name, ok, detail, needed_for))

    add("macOS", sys.platform == "darwin", sys.platform)
    r = run(["uv", "--version"]) if shutil.which("uv") else None
    add("uv installed", bool(r and r.returncode == 0), r.stdout.strip() if r else "not found")
    pin = open(os.path.join(ROOT, ".python-version")).read().strip() if os.path.exists(
        os.path.join(ROOT, ".python-version")) else "?"
    r = run(["uv", "python", "find", pin], env=uv_env()) if shutil.which("uv") else None
    add("Python " + pin + " available offline", bool(r and r.returncode == 0),
        "found" if r and r.returncode == 0 else "uv python find failed")
    add("package source present", os.path.exists(os.path.join(ROOT, "pagelog", "check.py")),
        "pagelog/check.py")
    add("fullloop tests present", os.path.isdir(os.path.join(ROOT, "tests", "fullloop")),
        "tests/fullloop")
    venv = os.path.exists(os.path.join(ROOT, ".venv", "bin", "pagelog"))
    add("pagelog command installed (.venv)", venv,
        "yes" if venv else "not yet: the first `uv run` installs it offline", "info")
    add("evidence folder given (--evidence or PAGELOG_EVIDENCE)", bool(ev),
        "set" if ev else "missing")
    sr = screen_recording_granted()
    add("screen-recording permission (read only, no dialog)", sr is True,
        {True: "granted", False: "not granted", None: "cannot be read"}[sr], "live")
    tg = any(os.path.isdir(p) for p in ("/Applications/Telegram.app",
                                        os.path.expanduser("~/Applications/Telegram.app")))
    add("Telegram Desktop installed", tg, "found" if tg else "not found", "live")
    for tool in ("screencapture", "sips"):
        add(tool + " available", bool(shutil.which(tool)), shutil.which(tool) or "missing", "live")
    add("sprite CLI on PATH (not run)", bool(shutil.which("sprite")),
        "found" if shutil.which("sprite") else "missing", "live")
    add("live gate closed (PAGELOG_LIVE unset)", os.environ.get("PAGELOG_LIVE") != "1",
        "closed" if os.environ.get("PAGELOG_LIVE") != "1" else "OPEN: live mode allowed",
        "info")
    bad = False
    for name, ok, detail, needed in checks:
        tag = "ok  " if ok else {"default": "FAIL", "live": "warn", "info": "info"}[needed]
        bad |= (not ok and needed == "default")
        print(f"doctor [{tag}] {name}: {detail}")
    print("doctor: " + ("FAIL" if bad else "ok (warnings only matter for live mode)"))
    return 0 if not bad else 1


# ---------- default-mode steps ----------

def unit(_args=None):
    r = run(["uv", "run", "pytest", "-q", "tests"], env=uv_env())
    lines = [l for l in (r.stdout + r.stderr).splitlines() if " passed" in l or " failed" in l]
    print("unit:", lines[-1] if lines else "no pytest summary")
    assert mask("https://api.sprites.dev/v1/gateway/box/AbC_123-x/2.0/folders") == \
        "https://api.sprites.dev/v1/gateway/box/<masked>/2.0/folders", "mask self-test"
    print("unit: mask self-test ok")
    return r.returncode


def budget(_args=None):
    home = tempfile.mkdtemp(prefix="pagelog-verify-home-")
    try:
        r = run(["uv", "run", "pagelog", "budget"], env=uv_env(home))
        print("budget:", mask(r.stdout.strip() or r.stderr.strip()))
        ok = r.returncode == 0 and json.loads(r.stdout)["spent_usd"] == 0.0
        print("budget: spent 0.0 on a fresh home" if ok else "budget: FAIL")
        return 0 if ok else 1
    finally:
        shutil.rmtree(home, ignore_errors=True)


def drive_page_loop():
    """Runs under the project Python. Fixture IO plays only the page, Apify and the scorer;
    the check code and its verdict rules run as shipped."""
    sys.path.insert(0, ROOT)
    from pagelog import check

    base = ("# Pagelog test page\nThis is a test page for the Pagelog demo. The plans and prices "
            "on it are made up. No real company sells these plans.\n## Plans\n"
            "* Starter plan: $20 per month\n* Team plan: $45 per month\n"
            "Prices valid from: 2026-12-01\nFooter: served for a Pagelog test.\n")

    class FixtureIO:
        def __init__(self, page, status=200, score=0):
            self.page, self.status, self.score_value = page, status, score
            self.sent, self.scored, self.saved = [], 0, 0

        def fetch(self, url):
            return {"id": "run1", "defaultDatasetId": "ds1", "status": "SUCCEEDED",
                    "chargedEventCounts": {"apify-actor-start": 1}, "usageTotalUsd": 0.00005}

        def items(self, run):
            return [{"markdown": self.page, "fetch": {"httpStatusCode": self.status,
                                                      "loadedUrl": "fixture"}}]

        def save(self, slug, url, run, item, md, status):
            import hashlib
            self.saved += 1
            h = hashlib.sha256(md.encode()).hexdigest()
            return {"box_path": f"fixture/{slug}/{self.saved}.md", "box_file_id": "f", "version": 2,
                    "file_bytes": len(md), "receipt_box_file_id": "r",
                    "hashes": {"body_sha256": {"value": h}, "file_sha256": {"value": h},
                               "box_sha1": {"value": "s", "matches_local": True}}}

        def score(self, url, removed, added):
            self.scored += 1
            return {"score": self.score_value, "reason": "fixture", "model": "m",
                    "cost_usd": 0.00005}

        def send(self, text):
            self.sent.append(text)
            return 1000 + len(self.sent)

    results, prev, spent = [], None, check.Budget(0.0)

    def step(name, io, expect, sent, scored, saved):
        nonlocal prev
        verdict, new_prev = check.check_once("fixture", "https://example.invalid/p", prev, spent,
                                             io, lambda *a, **k: None)
        prev = new_prev
        got = (verdict, len(io.sent), io.scored, io.saved)
        want = (expect, sent, scored, saved)
        results.append((name, got == want, f"{got} want {want}"))
        return io

    step("baseline copy", FixtureIO(base), "FIRST COPY", 0, 0, 1)
    step("cosmetic footer edit", FixtureIO(base.replace("Pagelog test.", "a new footer."), score=0),
         "IGNORED", 0, 1, 1)
    io = step("price edit", FixtureIO(base.replace("$20", "$30"), score=0), "ALERT", 1, 1, 1)
    alert_ok = "Cost of this check: USD" in io.sent[0] and "$20" in io.sent[0]
    results.append(("alert text shows the change and the cost", alert_ok, io.sent[0].splitlines()[0]))
    io = step("failed fetch (empty 302)", FixtureIO("", status=302), "UNKNOWN", 1, 0, 0)
    results.append(("UNKNOWN says it is not a change", "not a change" in io.sent[0].lower(), ""))
    ok = all(r[1] for r in results)
    for name, good, detail in results:
        print(f"  drive [{'ok' if good else 'FAIL'}] {name} {detail}")
    return 0 if ok else 1


def scene(args):
    if args.name not in SCENES:
        print(f"scene {args.name}: NOT BUILT. Only {SCENES} have code; see features/README.md.")
        return 2
    ev = evidence_dir(args)
    had_lock = os.path.exists(LOCK)
    log = os.path.join(ev, f"{args.name}-default-run.txt")
    code = 0
    try:
        print(f"== verify scene {args.name} (default mode: fixtures and free paths)")
        for name, fn in (("doctor", doctor), ("unit", unit), ("budget", budget)):
            print(f"-- {name}")
            code |= fn(args)
        print("-- drive (fixture page, real check code)")
        r = run(["uv", "run", "python", os.path.abspath(__file__), "_drive"], env=uv_env())
        print(mask(r.stdout + r.stderr).rstrip())
        code |= r.returncode
    finally:
        cleanup(had_lock)
    print("telegram screenshot: not taken (default mode); Bot API message id: none (fixture ids)")
    print(f"{'PASS' if code == 0 else 'FAIL'} {args.name} (default mode)")
    return code


def cleanup(had_lock=None):
    if had_lock is False and os.path.exists(LOCK):
        os.remove(LOCK)
        print("cleanup: removed uv.lock this run wrote")
    print("cleanup: evidence kept; no processes left (every step ran to completion)")
    return 0


# ---------- live mode (the builder starts it) ----------

def live(args):
    if not (args.live and os.environ.get("PAGELOG_LIVE") == "1"):
        print("REFUSED: live mode makes paid calls and sends a real Telegram message.\n"
              "The builder starts it with `--live` and PAGELOG_LIVE=1. Use default mode instead.")
        return 3
    if args.name != "page-loop":
        print(f"live {args.name}: NOT BUILT; no live driver yet.")
        return 2
    ev = evidence_dir(args)
    prefix = shlex.split(os.environ.get("PAGELOG_LIVE_CMD", ""))  # e.g. the Sprite exec prefix
    url, crop = os.environ.get("PAGELOG_LIVE_URL"), os.environ.get("PAGELOG_CROP")
    if not (prefix and url and crop):
        print("Set PAGELOG_LIVE_CMD (command prefix that runs on the Sprite), PAGELOG_LIVE_URL "
              "and PAGELOG_CROP (x,y,w,h of the Telegram chat area without names).")
        return 2
    r = subprocess.run(prefix + ["pagelog", "check", "page-loop", url], capture_output=True, text=True)
    out = mask(r.stdout + r.stderr)
    open(os.path.join(ev, "page-loop-live-log.txt"), "w").write(out)
    ids = [json.loads(l).get("telegram_message_id") for l in out.splitlines()
           if l.startswith("{") and '"step": "alert"' in l]
    shot, cropped = os.path.join(ev, "telegram-full.png"), os.path.join(ev, "telegram-cropped.png")
    subprocess.run(["screencapture", "-x", shot], check=True)
    x, y, w, h = (int(v) for v in crop.split(","))
    subprocess.run(["sips", "--cropToHeightWidth", str(h), str(w), "--cropOffset", str(y), str(x),
                    shot, "--out", cropped], check=True, capture_output=True)
    os.remove(shot)  # the uncropped screen may show names
    msg = next((i for i in ids if i), None)
    print(f"{'PASS' if msg and os.path.exists(cropped) else 'FAIL'} page-loop (live): "
          f"message id {msg}, screenshot {cropped}")
    return 0 if msg else 1


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("cmd", choices=["doctor", "unit", "budget", "scene", "live", "cleanup", "_drive"])
    p.add_argument("name", nargs="?", default="page-loop")
    p.add_argument("--evidence")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    fn = {"doctor": doctor, "unit": unit, "budget": budget, "scene": scene, "live": live,
          "cleanup": lambda _a: cleanup(), "_drive": lambda _a: drive_page_loop()}[a.cmd]
    sys.exit(fn(a))


if __name__ == "__main__":
    main()
