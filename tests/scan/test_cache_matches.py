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


def test_cache_file_reached_by_a_link_outside_cache_still_counts_as_cache(homes):
    home, pl = homes
    page = pl / "cache" / "page.html"
    page.write_text(BEARER)
    (pl / "a-link.html").symlink_to(page)  # sorts before cache/ in some walks
    os.link(page, pl / "a-hard.html")
    r = scan.scan_roots(home, pl, {})
    assert r.found is False
    assert r.counts["cache_matches"] == 1
