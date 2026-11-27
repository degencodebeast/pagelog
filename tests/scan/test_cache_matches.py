"""Matches in saved third-party page copies (cache/) are counted apart, not as keys."""
import os

import pytest

from pagelog import scan

BEARER = "Bear" + "er " + "YOUR_API_KEY_" + "A1b2C3d4E5f6G7h8I9j0"
REAL_SK = "s" + "k-" + "A1b2C3d4E5f6G7h8I9j0" * 2


@pytest.fixture
def homes(tmp_path):
    home = tmp_path / "home"
    pl = tmp_path / "pagelog"
    (pl / "cache").mkdir(parents=True)
    home.mkdir()
    return home, pl


def test_cache_page_alone_is_not_found_and_shows_in_cache_line(homes, capsys, monkeypatch):
    home, pl = homes
    (pl / "cache" / "page.html").write_text(f"<p>{BEARER}</p>")
    r = scan.scan_roots(home, pl, {})
    assert r.found is False and r.patterns == []
    assert r.counts["Bearer"] == 0
    assert r.counts["cache_matches"] == 1
    monkeypatch.setattr(scan, "run", lambda: r)
    scan.main()
    out = capsys.readouterr().out
    assert "in saved third-party page copies: 1, not keys held by Pagelog" in out
    assert "key patterns found" not in out


def test_real_key_outside_cache_is_found_for_that_key_only(homes):
    home, pl = homes
    (pl / "cache" / "page.html").write_text(BEARER)
    (pl / "notes.txt").write_text(REAL_SK)
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.patterns == ["sk-"]
    assert r.counts["cache_matches"] == 1


def test_cache_file_reached_by_a_symlink_outside_cache_still_counts_as_cache(homes):
    home, pl = homes
    page = pl / "cache" / "page.html"
    page.write_text(BEARER)
    (pl / "a-link.html").symlink_to(page)
    r = scan.scan_roots(home, pl, {})
    assert r.found is False
    assert r.counts["cache_matches"] == 1


def test_real_key_file_hard_linked_into_cache_is_a_key(homes):
    home, pl = homes
    (pl / "notes.txt").write_text(REAL_SK)
    os.link(pl / "notes.txt", pl / "cache" / "copy.txt")
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.patterns == ["sk-"]
    assert r.counts["cache_matches"] == 0


def test_login_file_hard_linked_into_cache_is_a_key(homes):
    home, pl = homes
    (home / ".npmrc").write_text(REAL_SK)
    os.link(home / ".npmrc", pl / "cache" / "npmrc")
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.counts["cache_matches"] == 0


SKIPS = scan.SKIP_KEYS


def _skips(r):
    return {k: r.counts[k] for k in SKIPS}


def test_symlinked_cache_to_home_behaves_like_any_outside_link(homes):
    home, pl = homes
    (pl / "cache").rmdir()
    (pl / "notes.txt").write_text(REAL_SK)
    (pl / "cache").symlink_to(pl)
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.patterns == ["sk-"]
    assert r.counts["cache_matches"] == 0


def test_symlinked_cache_to_home_dir_still_finds_login_key(homes):
    home, pl = homes
    (pl / "cache").rmdir()
    (home / ".npmrc").write_text(REAL_SK)
    (pl / "cache").symlink_to(home)
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.counts["cache_matches"] == 0
    (pl / "cache").unlink()
    (pl / "other").symlink_to(home)  # the same link under another name is the base behavior
    other = scan.scan_roots(home, pl, {})
    assert _skips(r) == _skips(other) and r.counts["files_scanned"] == other.counts["files_scanned"]


def test_regular_file_named_cache_is_not_cache(homes):
    home, pl = homes
    (pl / "cache").rmdir()
    (pl / "cache").write_text(REAL_SK)
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.counts["cache_matches"] == 0


def _make_odd(d, outside):
    d.mkdir()
    os.mkfifo(d / "fifo")
    (d / "out-link").symlink_to(outside)
    (d / "locked").mkdir()
    (d / "locked" / "x").write_text("x")
    (d / "locked").chmod(0)


def test_skip_counts_in_cache_equal_those_of_any_other_dir(homes, tmp_path):
    home, pl = homes
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "f").write_text("x")
    (pl / "cache").rmdir()
    _make_odd(pl / "cache", outside)
    _make_odd(pl / "other", outside)
    try:
        r = scan.scan_roots(home, pl, {})
    finally:
        (pl / "cache" / "locked").chmod(0o700)
        (pl / "other" / "locked").chmod(0o700)
    only_other = {k: v for k, v in _skips(r).items()}
    assert only_other["skipped_special"] == 2
    assert only_other["skipped_symlink"] == 2
    assert only_other["skipped_unreadable"] == 2


def test_login_file_inside_cache_dir_is_still_a_key(homes):
    _, pl = homes
    home = pl / "cache" / "home"  # HOME sits under cache/
    home.mkdir()
    (home / ".npmrc").write_text(REAL_SK)
    r = scan.scan_roots(home, pl, {})
    assert r.found is True and r.counts["cache_matches"] == 0
