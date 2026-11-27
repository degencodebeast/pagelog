"""Check the README "## Claims" table offline (TC89).

Usage: uv run python tools/claim_check.py README.md

Each Source cell is one of:
  test: <pytest node id>             PASS if `pytest --collect-only` collects it
  file: <repo path> (optional note)  PASS if the path exists
  receipt: <id> in <repo path>       PASS if the file exists and holds the id text
  url: <https link>                  PASS (url, not fetched) if well formed; never fetched
  [TAKE: ...]                        PENDING, does not fail
Anything else is MISSING. Paths and test ids resolve from the README's folder.
Prints one line per row; exits 1 on any MISSING, else 0. No network.
"""

import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse


def claim_rows(text: str) -> list[tuple[str, str]]:
    rows, inside = [], False
    for line in text.splitlines():
        if line.startswith("## "):
            inside = line.strip() == "## Claims"
            continue
        if inside and line.startswith("|"):
            claim, source = line.strip().strip("|").rsplit("|", 1)
            rows.append((claim.strip(), source.strip()))
    return rows[2:]  # drop the header row and the |---|---| row


def check(source: str, root: Path) -> str:
    kind, _, value = source.partition(": ")
    if source.startswith("[TAKE:") and source.endswith("]"):
        return "PENDING"
    if kind == "test":
        done = subprocess.run(
            [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", value],
            cwd=root,
            capture_output=True,
        )
        return "PASS" if done.returncode == 0 else "MISSING"
    if kind == "file":
        return "PASS" if (root / value.split(" (")[0]).exists() else "MISSING"
    if kind == "receipt":
        receipt, _, path = value.partition(" in ")
        file = root / path
        return "PASS" if file.is_file() and receipt in file.read_text() else "MISSING"
    if kind == "url":
        url = urlparse(value)
        ok = url.scheme == "https" and url.netloc and " " not in value
        return "PASS (url, not fetched)" if ok else "MISSING"
    return "MISSING"


def main(readme: str) -> int:
    path = Path(readme).resolve()
    rows = claim_rows(path.read_text())
    if not rows:
        print("MISSING  no ## Claims table")
        return 1
    failed = False
    for claim, source in rows:
        result = check(source, path.parent)
        failed |= result == "MISSING"
        print(f"{result}  {claim}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
