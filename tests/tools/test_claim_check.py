"""Tests for tools/claim_check.py (TC89): one README Claims row per case."""

import subprocess
import sys
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "claim_check.py"

SAMPLE_TEST = "def test_ok():\n    pass\n"


def run(tmp_path: Path, rows: list[str], heading: str = "## Claims"):
    (tmp_path / "test_sample.py").write_text(SAMPLE_TEST)
    (tmp_path / "evidence.txt").write_text("receipt r-42 written\n")
    table = "\n".join(["| Claim | Source |", "|---|---|", *rows])
    readme = tmp_path / "README.md"
    readme.write_text(f"# Demo\n\n{heading}\n\n{table}\n\n## Limits\n\n| A | B |\n|---|---|\n| x | nonsense |\n")
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(readme)],
        capture_output=True,
        text=True,
        timeout=120,
    )
    return done.returncode, done.stdout


def test_test_row_that_collects_passes(tmp_path):
    code, out = run(tmp_path, ["| It works. | test: test_sample.py::test_ok |"])
    assert (code, out) == (0, "PASS  It works.\n")


def test_file_row_passes_and_drops_a_parenthesised_note(tmp_path):
    code, out = run(tmp_path, ["| Has file. | file: test_sample.py (line 1 comment) |"])
    assert (code, out) == (0, "PASS  Has file.\n")


def test_receipt_row_passes_when_the_file_holds_the_id(tmp_path):
    code, out = run(tmp_path, ["| Has receipt. | receipt: r-42 in evidence.txt |"])
    assert (code, out) == (0, "PASS  Has receipt.\n")


def test_https_url_row_passes_without_a_fetch(tmp_path):
    code, out = run(tmp_path, ["| Cited. | url: https://example.com/a?b=1 |"])
    assert (code, out) == (0, "PASS (url, not fetched)  Cited.\n")


def test_take_row_is_pending_and_does_not_fail(tmp_path):
    code, out = run(tmp_path, ["| Later. | [TAKE: receipt link] |"])
    assert (code, out) == (0, "PENDING  Later.\n")


def test_test_row_that_does_not_collect_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Gone. | test: test_sample.py::test_absent |"])
    assert (code, out) == (1, "MISSING  Gone.\n")


def test_missing_file_row_is_missing(tmp_path):
    code, out = run(tmp_path, ["| No file. | file: nope/absent.py |"])
    assert (code, out) == (1, "MISSING  No file.\n")


def test_receipt_id_not_in_its_file_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Bad receipt. | receipt: r-99 in evidence.txt |"])
    assert (code, out) == (1, "MISSING  Bad receipt.\n")


def test_receipt_in_a_missing_file_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Bad receipt. | receipt: r-42 in absent.txt |"])
    assert (code, out) == (1, "MISSING  Bad receipt.\n")


def test_http_url_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Plain. | url: http://example.com |"])
    assert (code, out) == (1, "MISSING  Plain.\n")


def test_malformed_url_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Broken. | url: https:// |"])
    assert (code, out) == (1, "MISSING  Broken.\n")


def test_unknown_kind_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Odd. | doc: somewhere |"])
    assert (code, out) == (1, "MISSING  Odd.\n")


def test_one_missing_row_fails_the_whole_run(tmp_path):
    code, out = run(
        tmp_path,
        ["| It works. | test: test_sample.py::test_ok |", "| Odd. | doc: x |", "| Later. | [TAKE: x] |"],
    )
    assert (code, out) == (1, "PASS  It works.\nMISSING  Odd.\nPENDING  Later.\n")


def test_no_claims_heading_is_missing(tmp_path):
    code, out = run(tmp_path, ["| It works. | test: test_sample.py::test_ok |"], heading="## Other")
    assert (code, out) == (1, "MISSING  no ## Claims table\n")


def test_claims_heading_with_zero_rows_is_missing(tmp_path):
    code, out = run(tmp_path, [])
    assert (code, out) == (1, "MISSING  no ## Claims table\n")
