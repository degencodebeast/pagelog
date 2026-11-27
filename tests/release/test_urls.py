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


def _doc(prev_repo, target_repo=None, top=None):
    """A record whose previous version (1.0.0) carries `prev_repo`."""
    return {"name": "axios", "repository": top, "dist-tags": {"latest": "1.0.1"},
            "versions": {"1.0.0": {"version": "1.0.0", "repository": prev_repo},
                         "1.0.1": {"version": "1.0.1", "repository": target_repo}}}


@pytest.mark.parametrize("raw,want", GOOD.items())
def test_plain_github_repositories(raw, want):
    assert urls.repo_of({"repository": {"type": "git", "url": raw}}) == want
    assert urls.release_page_urls(_doc(raw)) == [
        f"https://github.com/{want}/releases", "https://www.npmjs.com/package/axios"]


@pytest.mark.parametrize("raw", HOSTILE)
def test_hostile_repository_values_give_no_repo_url(raw):
    assert urls.repo_of({"repository": raw}) is None
    assert urls.release_page_urls(_doc(raw)) == ["https://www.npmjs.com/package/axios"]


@pytest.mark.parametrize("name", ["../x", "-x", "--registry=evil", "a b", "javascript:x", "@x/../y", "X", "a/b", "", "é"])
def test_hostile_package_names_give_no_npm_url(name):
    assert urls.release_page_urls({"name": name}) == []


def test_the_release_page_repository_comes_from_the_previous_version_only_when_the_repository_did_not_move():
    evil = "https://github.com/attacker1/axios"
    assert urls.release_page_urls(_doc(None, evil, evil)) == ["https://www.npmjs.com/package/axios"]
    # Q-13f-17: a first check where the target moved the repository reads no page from either side
    assert urls.release_page_urls(_doc("axios/axios", evil, evil)) == ["https://www.npmjs.com/package/axios"]
    assert urls.release_page_urls(_doc("axios/axios", "axios/axios", "axios/axios"))[0] == (
        "https://github.com/axios/axios/releases")
