#!/usr/bin/env python3
"""The one verify helper for Pagelog. Python 3.8+ stdlib only.

Usage: verify.py {doctor|unit|budget|scene <name>|live <name> --live|cleanup} [--evidence DIR]

A scene with no driver FAILS with "no driver yet".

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
import urllib.error
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
LOCK = os.path.join(ROOT, "uv.lock")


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
    text = re.sub(r'("chat_id"\s*:\s*)("-?\d+"|-?\d+)', r'\1"<masked>"', text)
    text = re.sub(r"(X-Pagelog-Cron:\s*\"?)[^\s\",]+", r"\1<masked>", text, flags=re.I)
    key = os.environ.get("PAGELOG_CRON_KEY")
    if key and len(key) >= 16:  # a short key would also hide common words
        text = text.replace(key, "<masked>")
    return text


def evidence_dir(args):
    d = args.evidence or os.environ.get("PAGELOG_EVIDENCE")
    if not d:
        sys.exit("No evidence folder. Pass --evidence DIR or set PAGELOG_EVIDENCE.")
    d = os.path.realpath(d)
    top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=ROOT, capture_output=True,
                         text=True).stdout.strip()
    if top and os.path.commonpath([d, os.path.realpath(top)]) == os.path.realpath(top):
        sys.exit("Refused: the evidence folder is inside the repo. Use a folder outside it.")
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
    line = mask('{"chat_id": 12345, "x": 1}')
    assert json.loads(line) == {"chat_id": "<masked>", "x": 1}, "chat id mask keeps JSON valid"
    assert mask('"chat_id": "-100123"') == '"chat_id": "<masked>"'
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


def require_offline():
    """Stop before any real call: the gateway transport and the Box must be the fakes. A run
    outside pytest has no network guard, so this check is the guard (Q-04b-6)."""
    from pagelog.core import gateway, store
    if gateway.TRANSPORT is None or store.BOX is None:
        raise RuntimeError("offline drive: gateway.TRANSPORT or store.BOX is not a fake; "
                           "refusing to reach pagelog.watch")


def drive_page_loop():
    """Runs under the project Python. Drives the ticket 15 chain (`pagelog.watch.job`, the code
    behind `pagelog check --watch`) in a throwaway home. FAKED here: Apify and Telegram (one mock
    gateway transport), the scorer, the Box (MemoryBox), the clock and the scan. REAL here: the
    fetch, clean, diff and verdict rules, the receipt, the alert text, the ledger and the budget."""
    added = [ROOT, os.path.join(ROOT, "tests", "integration", "page_loop")]
    for d in added:
        sys.path.insert(0, d)
    patch = None
    try:
        from pathlib import Path
        from pagelog import watch
        from page_world import PAGE_A, Patch, World

        print("  faked: Apify, Telegram, scorer, Box, clock, scan. real: watch.job chain, rules, alert text.")
        patch = Patch()
        return _drive_page_loop(patch, World, PAGE_A, Path(os.environ["HOME"]) / "pagelog-home", watch)
    finally:
        if patch:
            patch.undo()  # the drive may run inside a larger process: leave no fake or env behind
        for d in added:
            sys.path.remove(d)


def _drive_page_loop(patch, World, PAGE_A, home, watch):
    world = World(patch, home).install()
    require_offline()
    results = []

    def step(name, page, at, verdict_want, sent, scored):
        world.at(at)
        world.page(page)
        (r,) = watch.check("demo")
        got = (r["verdict"], len(world.telegram), len(world.score_calls))
        want = (verdict_want, sent, scored)
        results.append((name, got == want, f"{got} want {want}"))
        return r

    step("baseline copy", PAGE_A, "2026-11-27T08:00:00+00:00", "FIRST COPY", 0, 0)
    step("cosmetic edit is silent", PAGE_A.replace("Price:", "**Price:**").replace("# Plans\n", "# Plans\n\n\n"),
         "2026-11-27T09:00:00+00:00", "NO CHANGE", 0, 0)
    reword = PAGE_A.replace("shared inbox", "team inbox")
    world.score = 0
    step("wording edit, scorer says 0: IGNORED and silent", reword, "2026-11-27T09:30:00+00:00",
         "IGNORED", 0, 1)
    world.score = 2
    r = step("price edit", reword.replace("$20", "$30"), "2026-11-27T10:00:00+00:00", "ALERT", 1, 2)
    text = world.messages()[0]
    results.append(("alert shows the change and the cost line",
                    all(t in text for t in ("$20", "$30", "Cost: USD")) and r["alert"]["message_id"],
                    text.splitlines()[0]))
    r = step("failed fetch (empty page)", "", "2026-11-27T11:00:00+00:00", "UNKNOWN", 2, 2)
    last = world.messages()[-1]
    results.append(("UNKNOWN names the reason, has no copy and made no new score call",
                    last.startswith("Pagelog UNKNOWN: demo") and "Why:" in last and "Hash: none, no copy saved." in last
                    and r["kind"] == "unknown" and len(world.score_calls) == 2, last.splitlines()[0]))
    for name, good, detail in results:
        print(f"  drive [{'ok' if good else 'FAIL'}] {name} {detail}")
    return 0 if all(r[1] for r in results) else 1


def drive_axios_replay():
    """Runs under the project Python. Replays the saved axios record through the shipped
    release.dispatch (the `pagelog` command path for a replay). FAKED here: the transport (Apify,
    GitHub, OSV, the model), the Box, the clock and the alert module. REAL here: the suspect rules,
    the agent loop and budget hook, the pin diff check, the receipt, the ledger and the cost sums.
    It checks the receipt and the files left on disk, not only call counts."""
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "tests", "release"))
    from pathlib import Path
    from release_world import REPLAY, World, axios_script
    from run_replay import _Patch
    from pagelog import release
    from pagelog.core import clock, ledger
    from pagelog.core.interfaces import WatchConfig

    print("  faked: transport (Apify, GitHub, OSV, model), Box, clock, alert module. "
          "real: suspect rules, agent loop, receipt, ledger.")
    home = Path(os.environ["HOME"]) / "pagelog-home"
    world = World(_Patch(), home)
    world.script = axios_script()
    r = release.dispatch(WatchConfig(slug="axios", kind="npm", npm_package="axios"),
                         replay=str(REPLAY))
    day = ledger.read(clock.lagos_day())
    settled = round(sum(e["actual_usd"] for e in day if e["event"] == "settle"), 8)
    p = r["package"]
    checks = [
        ("receipt kind is package, replay is true", (r["kind"], r["replay"]) == ("package", True)),
        ("verdict is ALERT", r["verdict"] == "ALERT"),
        ("rule line says replay and names the rules fired",
         r["rule"] == "Replay of a saved record: suspect rules fired: "
                      "new_dependency, no_matching_tag, trusted_publisher_dropped"),
        ("rules fired match the record",
         p["rules_fired"] == ["new_dependency", "no_matching_tag", "trusted_publisher_dropped"]),
        ("bad 1.14.1, good 1.14.0", (p["name"], p["bad"], p["good"]) == ("axios", "1.14.1", "1.14.0")),
        ("receipt cost total is above 0 and equals the ledger settles",
         r["cost"]["total"] > 0 and r["cost"]["total"] == settled),
        ("no seen-pointer written", not (home / "release" / "axios.json").exists()),
        ("zero Telegram sends through the transport",
         world.telegram == [] and not [c for c in world.calls if "/gateway/custom_api/" in c]),
        ("one fix card on the fixture alert module", len(world.cards) == 1),
    ]
    print(f"  receipt {r['id']}: verdict {r['verdict']}, cost total {r['cost']['total']}, "
          f"ledger settles {settled}")
    for name, good in checks:
        print(f"  drive [{'ok' if good else 'FAIL'}] {name}")
    return 0 if all(c[1] for c in checks) else 1


ROUTE = {"page-loop": "watch.job chain, "}  # names the code route in the PASS line
DRIVERS = {}  # scene name -> default-mode driver; a scene without one FAILS


class Tee:
    """Print to the screen and keep the text so it can be saved as evidence."""

    def __init__(self):
        self.buf, self.out = [], sys.stdout

    def write(self, t):
        self.buf.append(t)
        return self.out.write(t)

    def flush(self):
        self.out.flush()


def run_default_scene(args, drive, note):
    """Doctor, unit tests, `pagelog budget`, then the fixture drive `drive` in a throwaway HOME."""
    code = 0
    print("-- doctor")
    if doctor(args):
        print("doctor FAILED: stopping before unit, budget and drive")
        return 1
    for name, fn in (("unit", unit), ("budget", budget)):
        print(f"-- {name}")
        code |= fn(args)
    print("-- drive (fixtures, real code)")
    home = tempfile.mkdtemp(prefix="pagelog-verify-home-")
    try:
        r = run(["uv", "run", "python", os.path.abspath(__file__), drive], env=uv_env(home))
    finally:
        shutil.rmtree(home, ignore_errors=True)
    print(mask(r.stdout + r.stderr).rstrip())
    print(note)
    return code | r.returncode


def scene_page_loop(args):
    return run_default_scene(args, "_drive", "telegram screenshot: not taken (default mode); "
                             "no message went to a real chat")


def scene_axios_replay(args):
    return run_default_scene(args, "_drive_axios", "telegram screenshot: not taken (default mode); "
                             "no message went to a real chat")


DRIVERS["page-loop"] = scene_page_loop
DRIVERS["axios-replay"] = scene_axios_replay


def scene(args):
    ev = evidence_dir(args)
    if args.name not in DRIVERS:
        print(f"FAIL {args.name}: no driver yet; see features/README.md")
        return 1
    tee, real = Tee(), sys.stdout
    sys.stdout = tee
    try:
        print(f"== verify scene {args.name} (default mode: fixtures and free paths)")
        code = DRIVERS[args.name](args)
        cleanup()
    finally:
        sys.stdout = real
    if code == 0:
        result = f"PASS {args.name} ({ROUTE.get(args.name, '')}default mode)"
    else:  # name the first step that failed
        bad = next((l.strip() for l in "".join(tee.buf).splitlines()
                    if "[FAIL]" in l or l.startswith("doctor [FAIL")), "see the lines above")
        result = f"FAIL {args.name}: {bad}"
    path = os.path.join(ev, f"{args.name}-default-run.txt")
    with open(path, "w") as fh:
        fh.write(mask("".join(tee.buf)) + result + "\n")
    if not os.path.exists(path):
        result, code = f"FAIL {args.name}: evidence file missing", 1
    print(result)
    print(f"evidence kept: {path}")
    return code


def cleanup(_args=None):
    # A uv.lock written by this run is removed in main(). Nothing else is left running.
    print("cleanup: evidence kept; no background process was started; throwaway HOME removed")
    return 0


# ---------- live mode (the builder starts it) ----------

def live_cmd(prefix, slug):
    """The prefix already ends in the pagelog runner (Q-04b-2); only the check args are added."""
    return prefix + ["check", "--watch", slug]


def live_check(prefix, slug, run=subprocess.run):
    return run(live_cmd(prefix, slug), capture_output=True, text=True)


def last_receipt(stdout, slug):
    """`check --watch` prints a JSON list of receipts; take the last one of this watch (Q-04b-1).
    The JSON starts at the last line that begins with `[`: a login banner before it is ignored."""
    lines = stdout.splitlines(keepends=True)
    starts = [i for i, l in enumerate(lines) if l.startswith("[")]
    if not starts:
        return {}
    try:
        recs, _ = json.JSONDecoder().raw_decode("".join(lines[starts[-1]:]))
    except ValueError:
        return {}
    recs = [x for x in recs if isinstance(x, dict) and x.get("watch") == slug]
    return recs[-1] if recs else {}


RECEIPT_ID = re.compile(r"[a-z0-9-]+/\d{8}T\d{6}Z")  # pagelog/service/app.py:39
PASS_WORD = '<div class="code">PASS</div>'  # pagelog/service/pages.py:226, the result box
# The config rule, copied because the helper does not import pagelog (pagelog/core/config.py):
#   24: PUBLIC_URL = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?(/[A-Za-z0-9._~-]+)*")
#   36: if not isinstance(url, str) or (url and (len(url) > 200 or not PUBLIC_URL.fullmatch(url))):
# Here the path part is dropped: the base is a host only, so no userinfo, ?, #, \ or path.
BASE_URL = re.compile(r"https://[A-Za-z0-9.-]+(:[0-9]{1,5})?")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **kw):
        return None  # a 3xx comes back as an HTTPError with its status; nothing is followed


def http_get(url):
    """One plain GET with no secret header, cookie or body. It never follows a redirect. An HTTP
    error or a 3xx is a status, not an exception."""
    opener = urllib.request.build_opener(NoRedirect)
    try:
        with opener.open(urllib.request.Request(url, method="GET"), timeout=20) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")


def live_pages(args):
    """Read only and free: GET / and GET /verify/<receipt> through the public URL. No route it
    calls makes a paid call (pagelog/service/app.py:6)."""
    ev = evidence_dir(args)
    base = os.environ.get("PAGELOG_PUBLIC_URL", "")
    rid = os.environ.get("PAGELOG_LIVE_RECEIPT", "")
    if not (len(base) <= 200 and BASE_URL.fullmatch(base) and RECEIPT_ID.fullmatch(rid)):
        print("Set PAGELOG_PUBLIC_URL (the config public_url: https:// and a host, no path) and "
              "PAGELOG_LIVE_RECEIPT (a receipt id <watch>/<YYYYMMDDTHHMMSSZ> whose re-check is PASS).")
        return 2
    log, checks = [], []
    for name, path, want_pass in (("home", "/", False), ("verify", f"/verify/{rid}", True)):
        status, body = http_get(base + path)
        log.append(f"GET {path} -> {status}\n")
        with open(os.path.join(ev, f"pages-live-{name}.html"), "w") as fh:
            fh.write(mask(body))
        if 300 <= status < 400:
            checks.append((f"redirect {status}", False, path))
            break
        checks.append((f"GET {path} is 200", status == 200, str(status)))
        if want_pass:
            checks.append((f"GET {path} shows the PASS word", PASS_WORD in body,
                           "found" if PASS_WORD in body else "missing"))
    for name, good, detail in checks:
        log.append(f"  live [{'ok' if good else 'FAIL'}] {name}: {detail}\n")
    bad = next((n for n, good, _ in checks if not good), None)
    result = f"PASS pages (live): {rid}" if bad is None else f"FAIL pages (live): {bad}"
    with open(os.path.join(ev, "pages-live-log.txt"), "w") as fh:
        fh.write("".join(log) + result + "\n")
    print("".join(log) + result)
    return 0 if bad is None else 1


def live(args):
    if not (args.live and os.environ.get("PAGELOG_LIVE") == "1"):
        print("REFUSED: live mode makes paid calls and sends a real Telegram message.\n"
              "The builder starts it with `--live` and PAGELOG_LIVE=1. Use default mode instead.")
        return 3
    if args.name == "pages":
        return live_pages(args)
    if args.name != "page-loop":
        print(f"FAIL {args.name}: no live driver yet")
        return 1
    ev = evidence_dir(args)
    prefix = shlex.split(os.environ.get("PAGELOG_LIVE_CMD", ""))  # command prefix that runs on the Sprite
    slug = os.environ.get("PAGELOG_LIVE_SLUG")
    crop = os.environ.get("PAGELOG_CROP")
    if not (prefix and slug and crop):
        print("Set PAGELOG_LIVE_CMD (a prefix that ends in the pagelog runner on the Sprite), "
              "PAGELOG_LIVE_SLUG and PAGELOG_CROP (x,y,w,h of the chat area, names outside the box).\n"
              "The slug must already have a baseline copy, or the first check is FIRST COPY and "
              "sends no alert. Run one check first, change the page, then run this.")
        return 2
    r = live_check(prefix, slug)
    out = mask(r.stdout + r.stderr)
    with open(os.path.join(ev, "page-loop-live-log.txt"), "w") as fh:
        fh.write(out)
    rec = last_receipt(mask(r.stdout), slug)
    verdict = rec.get("verdict")
    msg = (rec.get("alert") or {}).get("message_id")
    print(f"receipt {rec.get('id')}: cost total {(rec.get('cost') or {}).get('total')}")
    shot, cropped = os.path.join(ev, "telegram-full.png"), os.path.join(ev, "telegram-cropped.png")
    shot_ok = False
    try:
        subprocess.run(["screencapture", "-x", shot], check=True)
        x, y, w, h = (int(v) for v in crop.split(","))
        subprocess.run(["sips", "--cropToHeightWidth", str(h), str(w), "--cropOffset", str(y),
                        str(x), shot, "--out", cropped], check=True, capture_output=True)
        shot_ok = os.path.exists(cropped)
    except (subprocess.CalledProcessError, ValueError, OSError) as e:
        print("screenshot step failed:", type(e).__name__)
    finally:
        if os.path.exists(shot):
            os.remove(shot)  # the uncropped screen may show names
    ok = verdict == "ALERT" and bool(msg) and shot_ok
    print(f"{'PASS' if ok else 'FAIL'} page-loop (live): verdict {verdict}, message id {msg}, "
          f"screenshot {cropped if shot_ok else 'missing'}")
    return 0 if ok else 1


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("cmd", choices=["doctor", "unit", "budget", "scene", "live", "cleanup", "_drive", "_drive_axios"])
    p.add_argument("name", nargs="?")
    p.add_argument("--evidence")
    p.add_argument("--live", action="store_true")
    a = p.parse_args()
    if a.cmd in ("scene", "live") and not a.name:
        p.error(f"{a.cmd} needs a scene name")
    fn = {"doctor": doctor, "unit": unit, "budget": budget, "scene": scene, "live": live,
          "cleanup": cleanup, "_drive": lambda _a: drive_page_loop(),
          "_drive_axios": lambda _a: drive_axios_replay()}[a.cmd]
    had_lock = os.path.exists(LOCK)
    try:
        code = fn(a)
    finally:
        if not had_lock and os.path.exists(LOCK):
            os.remove(LOCK)  # another ticket owns uv.lock: never leave ours behind
            print("cleanup: removed the uv.lock this run wrote")
    sys.exit(code)


if __name__ == "__main__":
    main()
