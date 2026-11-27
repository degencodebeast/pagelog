"""Check the README "## Claims" table offline (TC89).

Usage: uv run python tools/claim_check.py README.md

Each Source cell is one of:
  test: <pytest node id>             PASS if `pytest --collect-only` collects it
  file: <repo path> (optional note)  PASS if the path exists
  receipt: <id> in <repo path>       PASS if the file exists and holds the id as a token
  url: <https link>                  PASS (url, not fetched) if well formed; never fetched
  [TAKE: ...]                        PENDING, does not fail
Anything else is MISSING. Paths and test ids resolve from the README's folder and
must stay inside it. Only the first table under "## Claims" is read; the section
ends at the next heading, and fenced code blocks are skipped.
Prints one line per row; exits 1 on any MISSING, else 0. No network.
"""

import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

TIMEOUT = 120
ENV_KEYS = ("PATH", "HOME", "VIRTUAL_ENV")


def claim_rows(text: str) -> list[str]:
    rows, state, fence = [], "before", False
    for line in text.splitlines():
        if line.startswith("```"):
            fence = not fence
            continue
        if fence:
            continue
        if line.startswith("#"):
            if state != "before":
                break
            if line.strip() == "## Claims":
                state = "heading"
            continue
        if state == "heading" and line.startswith("|"):
            state = "table"
        if state == "table":
            if not line.startswith("|"):
                break
            rows.append(line)
    return rows[2:]  # drop the header row and the |---|---| row


def inside(root: Path, path: str) -> Path | None:
    if not path or Path(path).is_absolute():
        return None
    full = (root / path).resolve()
    return full if full.is_relative_to(root.resolve()) else None


def collects(node_id: str, root: Path) -> bool:
    env = {k: os.environ[k] for k in ENV_KEYS if k in os.environ}
    try:
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", node_id],
            cwd=root,
            capture_output=True,
            timeout=TIMEOUT,
            env=env,
        )
    except subprocess.TimeoutExpired:
        return False
    return done.returncode == 0


def check(source: str, root: Path) -> str:
    kind, _, value = source.partition(": ")
    if source.startswith("[TAKE:") and source.endswith("]"):
        return "PENDING"
    if kind == "test":
        ok = "::" in value and not value.startswith("-") and collects(value, root)
        return "PASS" if ok else "MISSING"
    if kind == "file":
        path = inside(root, value.split(" (")[0])
        return "PASS" if path and path.exists() else "MISSING"
    if kind == "receipt":
        receipt, _, rel = value.partition(" in ")
        path = inside(root, rel)
        token = rf"(?<![\w/-]){re.escape(receipt)}(?![\w-])"
        ok = receipt and path and path.is_file() and re.search(token, path.read_text())
        return "PASS" if ok else "MISSING"
    if kind == "url":
        url = urlparse(value)
        ok = (
            url.scheme == "https"
            and "@" not in url.netloc
            and "." in (url.hostname or "")
            and not any(c.isspace() for c in value)
        )
        return "PASS (url, not fetched)" if ok else "MISSING"
    return "MISSING"


def main(readme: str) -> int:
    path = Path(readme).resolve()
    rows = claim_rows(path.read_text())
    if not rows:
        print("MISSING  no ## Claims table")
        return 1
    failed = False
    for row in rows:
        cells = row.strip().strip("|").rsplit("|", 1)
        claim = cells[0].strip()
        result = check(cells[1].strip(), path.parent) if len(cells) == 2 else "MISSING"
        failed |= result == "MISSING"
        print(f"{result}  {claim}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
