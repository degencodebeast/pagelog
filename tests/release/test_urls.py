"""S11: the release page URL builder rejects hostile `repository` values."""
import pytest

from pagelog.release import urls

GOOD = {
    "git+https://github.com/axios/axios.git": "axios/axios",
    "https://github.com/axios/axios": "axios/axios",
    "https://github.com/axios/axios/": "axios/axios",
    "git://github.com/a-b/c.d_e.git": "a-b/c.d_e",
    "github:axios/axios": "axios/axios",
    "axios/axios": "axios/axios",
}
HOSTILE = [
    "javascript:alert(1)", "JavaScript:fetch('x')//github.com/a/b", "file:///etc/passwd",
    "file://github.com/a/b", "git+ssh://git@github.com/a/b.git", "ssh://github.com/a/b",
    "git@github.com:a/b.git", "https://gitlab.com/a/b", "https://github.com.evil.test/a/b",
    "https://evil.test/github.com/a/b", "https://github.com/../a", "https://github.com/a/..",
    "https://github.com/a/b/../../c", "https://github.com/a/b/c", "https://user:pw@github.com/a/b",
    "https://token@github.com/a/b", "https://github.com:8443/a/b", "https://github.com/a/b?x=1",
    "https://github.com/a/b#readme", "https://gіthub.com/a/b",  # Cyrillic i
    "https://github.com/a/ｂ", "https://github.com/a/b\n", "http://github.com/a/b",
    "https://github.com//a/b", "evil.test/x", "https://github.com/-a/b", "", None, 42,
    {"url": "javascript:alert(1)"}, {"type": "git"},
]


@pytest.mark.parametrize("raw,want", GOOD.items())
def test_plain_github_repositories(raw, want):
    assert urls.repo_of({"repository": {"type": "git", "url": raw}}) == want
    assert urls.release_page_urls({"name": "axios", "repository": raw}) == [
        f"https://github.com/{want}/releases", "https://www.npmjs.com/package/axios"]


@pytest.mark.parametrize("raw", HOSTILE)
def test_hostile_repository_values_give_no_repo_url(raw):
    assert urls.repo_of({"repository": raw}) is None
    assert urls.release_page_urls({"name": "axios", "repository": raw}) == [
        "https://www.npmjs.com/package/axios"]


@pytest.mark.parametrize("name", ["../x", "-x", "--registry=evil", "a b", "javascript:x", "@x/../y", "X", "a/b", "", "é"])
def test_hostile_package_names_give_no_npm_url(name):
    assert urls.release_page_urls({"name": name}) == []
