"""Tests for tools/claim_check.py (TC89): one README Claims row per case."""

import importlib.util
import os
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


# Review fixes: sources that must not pass with no real source.


def test_absolute_file_path_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Abs. | file: /etc/hosts |"])
    assert (code, out) == (1, "MISSING  Abs.\n")


def test_absolute_file_path_inside_the_readme_folder_is_missing(tmp_path):
    code, out = run(tmp_path, [f"| Abs. | file: {tmp_path / 'test_sample.py'} |"])
    assert (code, out) == (1, "MISSING  Abs.\n")


def test_file_path_outside_the_readme_folder_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Up. | file: ../ |"])
    assert (code, out) == (1, "MISSING  Up.\n")


def test_receipt_in_an_absolute_path_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Abs. | receipt: localhost in /etc/hosts |"])
    assert (code, out) == (1, "MISSING  Abs.\n")


def test_receipt_id_that_is_only_a_prefix_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Prefix. | receipt: r-4 in evidence.txt |"])
    assert (code, out) == (1, "MISSING  Prefix.\n")


def test_empty_receipt_id_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Empty. | receipt:  in evidence.txt |"])
    assert (code, out) == (1, "MISSING  Empty.\n")


def test_test_value_without_a_node_separator_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Dot. | test: . |"])
    assert (code, out) == (1, "MISSING  Dot.\n")


def test_test_value_that_is_a_pytest_option_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Opt. | test: --version |"])
    assert (code, out) == (1, "MISSING  Opt.\n")


def test_test_value_that_is_an_option_holding_a_node_separator_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Opt. | test: --ignore=x::y |"])
    assert (code, out) == (1, "MISSING  Opt.\n")


def test_test_target_that_collects_zero_items_is_missing(tmp_path):
    (tmp_path / "test_empty.py").write_text("class TestEmpty:\n    pass\n")
    code, out = run(tmp_path, ["| Empty. | test: test_empty.py::TestEmpty |"])
    assert (code, out) == (1, "MISSING  Empty.\n")


def test_url_with_userinfo_is_missing(tmp_path):
    code, out = run(tmp_path, ["| User. | url: https://u:p@example.com/x |"])
    assert (code, out) == (1, "MISSING  User.\n")


def test_url_host_without_a_dot_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Local. | url: https://localhost |"])
    assert (code, out) == (1, "MISSING  Local.\n")


def test_url_with_a_tab_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Tab. | url: https://example.com/a\tb |"])
    assert (code, out) == (1, "MISSING  Tab.\n")


def test_url_with_a_space_is_missing(tmp_path):
    code, out = run(tmp_path, ["| Space. | url: https://example.com/a b |"])
    assert (code, out) == (1, "MISSING  Space.\n")


# Review fixes: parsing.


def run_text(tmp_path: Path, text: str, env=None):
    (tmp_path / "test_sample.py").write_text(SAMPLE_TEST)
    readme = tmp_path / "README.md"
    readme.write_text(text)
    done = subprocess.run(
        [sys.executable, str(SCRIPT), str(readme)],
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    return done.returncode, done.stdout, done.stderr


HEAD = "| Claim | Source |\n|---|---|\n"


def test_any_heading_level_ends_the_claims_section(tmp_path):
    text = f"## Claims\n\nNo table yet.\n\n### Notes\n\n{HEAD}| Ok. | file: test_sample.py |\n"
    assert run_text(tmp_path, text)[:2] == (1, "MISSING  no ## Claims table\n")


def test_claims_heading_inside_a_fence_is_not_the_table(tmp_path):
    text = f"# Demo\n\n```\n## Claims\n\n{HEAD}| Odd. | doc: x |\n```\n"
    assert run_text(tmp_path, text)[:2] == (1, "MISSING  no ## Claims table\n")


def test_only_the_first_table_under_the_heading_is_read(tmp_path):
    text = f"## Claims\n\n{HEAD}| Ok. | file: test_sample.py |\n\nSome text.\n\n{HEAD}| Odd. | doc: x |\n"
    assert run_text(tmp_path, text)[:2] == (0, "PASS  Ok.\n")


def test_row_without_two_cells_is_missing_with_no_traceback(tmp_path):
    text = f"## Claims\n\n{HEAD}| Lonely claim |\n"
    code, out, err = run_text(tmp_path, text)
    assert (code, out, err) == (1, "MISSING  Lonely claim\n", "")


# Review fixes: the pytest subprocess.


def test_collection_runs_without_provider_keys(tmp_path):
    (tmp_path / "test_env.py").write_text(
        "import os\nassert 'ANTHROPIC_API_KEY' not in os.environ\n\ndef test_ok():\n    pass\n"
    )
    env = {**os.environ, "ANTHROPIC_API_KEY": "sk-test-not-real"}
    text = f"## Claims\n\n{HEAD}| Clean env. | test: test_env.py::test_ok |\n"
    assert run_text(tmp_path, text, env=env)[:2] == (0, "PASS  Clean env.\n")


def test_collection_that_times_out_is_missing(tmp_path, monkeypatch, capsys):
    spec = importlib.util.spec_from_file_location("claim_check", SCRIPT)
    claim_check = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(claim_check)
    monkeypatch.setattr(claim_check, "TIMEOUT", 1)
    (tmp_path / "test_slow.py").write_text("import time\ntime.sleep(10)\n\ndef test_ok():\n    pass\n")
    readme = tmp_path / "README.md"
    readme.write_text(f"## Claims\n\n{HEAD}| Slow. | test: test_slow.py::test_ok |\n")
    assert claim_check.main(str(readme)) == 1
    assert capsys.readouterr().out == "MISSING  Slow.\n"
