"""S9 and G3 limits: body 64 KB, 30 a minute per Fly-Client-IP, else 300 a minute shared,
and `POST /check` answers 303, 404, 400 and 429. Time comes from the S3 clock."""
import pytest

from pagelog.core import config, receipt
from pagelog.design.text import PAGE

RID = "breach/20261127T094530Z"


@pytest.fixture
def trusted(home):
    """`pagelog config set trust_fly_client_ip true`."""
    config.set_value("trust_fly_client_ip", "true")


@pytest.fixture
def one_receipt(put):
    return put(receipt.new("breach", "breach", stamp="20261127T094530Z"))


def test_body_over_64_kb_is_refused(client, one_receipt):
    ok = client.post("/check", data={"id": RID, "pad": "x" * (60 * 1024)},
                     follow_redirects=False)
    assert ok.status_code == 303
    big = client.post("/check", data={"id": RID, "pad": "x" * (64 * 1024)})
    assert big.status_code == 413


def test_check_answers_303_404_400(client, one_receipt):
    r = client.post("/check", data={"id": RID}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/verify/{RID}"
    r = client.post("/check", data={"id": "demo/20261127T000000Z"})
    assert r.status_code == 404 and PAGE["404_title"] in r.text
    for bad in ("", "no-stamp", "../x/20261127T000000Z", "Demo/20261127T000000Z"):
        r = client.post("/check", data={"id": bad})
        assert r.status_code == 400 and PAGE["400_title"] in r.text, bad
    assert client.post("/check", content=b"\xff\xfe", headers={
        "content-type": "multipart/form-data; boundary=x"}).status_code == 400


@pytest.mark.parametrize("path", ["/", f"/verify/{RID}", "/check"])
def test_trusted_31st_request_in_a_minute_from_one_ip_is_refused(client, one_receipt, trusted,
                                                                 path):
    ip = {"Fly-Client-IP": "203.0.113.7"}

    def hit(headers):
        if path == "/check":
            return client.post(path, data={"id": RID}, headers=headers, follow_redirects=False)
        return client.get(path, headers=headers)
    for _ in range(30):
        assert hit(ip).status_code in (200, 303)
    r = hit(ip)
    assert r.status_code == 429 and PAGE["429_title"] in r.text
    assert hit({"Fly-Client-IP": "203.0.113.8"}).status_code in (200, 303)  # other IPs go on


def test_with_no_client_ip_the_301st_request_is_refused(client, one_receipt):
    for _ in range(300):
        assert client.get("/").status_code == 200
    assert client.get("/").status_code == 429


def test_untrusted_rotated_header_gets_nothing_over_300(client, one_receipt):
    """Default: Fly-Client-IP is not trusted, so a new header value per request does not
    open a new bucket, and one IP has no 30 cap of its own."""
    for i in range(300):
        assert client.get("/", headers={"Fly-Client-IP": f"203.0.113.{i % 250}"}).status_code == 200
    assert client.get("/", headers={"Fly-Client-IP": "198.51.100.1"}).status_code == 429


def test_untrusted_one_ip_is_not_held_to_30(client, one_receipt):
    for _ in range(31):
        assert client.get("/", headers={"Fly-Client-IP": "203.0.113.7"}).status_code == 200


def test_trusted_ips_still_share_the_300_cap(client, one_receipt, trusted):
    for i in range(300):
        assert client.get("/", headers={"Fly-Client-IP": f"203.0.113.{i % 20}"}).status_code == 200
    assert client.get("/", headers={"Fly-Client-IP": "198.51.100.1"}).status_code == 429


def test_the_limit_opens_again_next_minute(client, one_receipt, trusted, monkeypatch):
    ip = {"Fly-Client-IP": "203.0.113.7"}
    for _ in range(30):
        client.get("/", headers=ip)
    assert client.get("/", headers=ip).status_code == 429
    monkeypatch.setenv("PAGELOG_NOW", "2026-11-27T10:01:00+00:00")
    assert client.get("/", headers=ip).status_code == 200


def test_check_over_the_limit_is_429(client, one_receipt, trusted):
    for _ in range(30):
        client.get("/", headers={"Fly-Client-IP": "203.0.113.7"})
    r = client.post("/check", data={"id": RID}, headers={"Fly-Client-IP": "203.0.113.7"})
    assert r.status_code == 429


@pytest.mark.parametrize("rid", ["-/20261127T100000Z", "--/20261127T100000Z",
                                 "a-/20261127T100000Z", "a--b/20261127T100000Z"])
def test_a_watch_part_that_is_not_a_slug_is_400(client, rid, put):
    put(receipt.new("breach", "a", stamp="20261127T100000Z"))
    assert client.post("/check", data={"id": rid}).status_code == 400
    assert client.get(f"/verify/{rid}").status_code == 400
    assert client.get(f"/verify/{rid}/receipt.json").status_code == 400


def test_the_default_config_does_not_trust_the_header(home):
    assert config.load().trust_fly_client_ip is False


def test_the_limiter_reads_the_config_once_a_minute(client, one_receipt, monkeypatch):
    from pagelog.core import interfaces
    from pagelog.service import app as service_app
    loads = []
    real = interfaces.config_load
    monkeypatch.setattr(service_app.LIMITS, "page", None)
    monkeypatch.setattr(interfaces, "config_load", lambda: loads.append(1) or real())
    for _ in range(5):
        client.get(f"/verify/{RID}")
    limiter_loads = len(loads) - 5  # /verify itself reads public_url once per page
    assert limiter_loads == 1


def test_a_config_that_does_not_load_applies_only_the_shared_cap(home, monkeypatch):
    from types import SimpleNamespace

    from pagelog.core import interfaces
    from pagelog.service import app as service_app

    def broken():
        raise ValueError("bad toml")
    monkeypatch.setattr(interfaces, "config_load", broken)
    limits = service_app.Limits()
    req = SimpleNamespace(headers={"fly-client-ip": "203.0.113.7"})
    assert all(limits.allow(req) for _ in range(31))  # no per-IP cap
    assert not limits.trust
    assert [x["what"] for x in interfaces.ledger_read("2026-11-27")
            if x["event"] == "limits_config_not_loaded"] == ["ValueError"]
