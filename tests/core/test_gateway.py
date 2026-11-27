import json
from pathlib import Path

import httpx
import pytest

from pagelog.core import direct, gateway
from pagelog.core.interfaces import Refused, Unknown

FIX = Path(__file__).parent.parent / "fixtures" / "05a"
BODIES = json.loads((FIX / "refusal_bodies.json").read_text())


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    gateway.reset()
    yield
    gateway.reset()


def use(monkeypatch, handler):
    monkeypatch.setattr(gateway, "TRANSPORT", httpx.MockTransport(handler))


@pytest.mark.parametrize("layer", list(BODIES))
def test_403_body_maps_to_layer(monkeypatch, layer):
    use(monkeypatch, lambda req: httpx.Response(403, text=BODIES[layer]))
    with pytest.raises(Refused) as e:
        gateway.call("GET", "https://x.test/a")
    assert e.value.refusal.layer == layer and e.value.refusal.status == 403


def test_unknown_403_body_is_unknown(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(403, text="nope"))
    with pytest.raises(Unknown):
        gateway.call("GET", "https://x.test/a")


def test_302_is_not_followed_and_is_unknown(monkeypatch):
    seen = []

    def h(req):
        seen.append(str(req.url))
        return httpx.Response(302, headers={"location": "https://x.test/b"})

    use(monkeypatch, h)
    with pytest.raises(Unknown):
        gateway.call("GET", "https://x.test/a")
    assert seen == ["https://x.test/a"]


def test_empty_body_is_unknown(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(200, content=b"  \n"))
    with pytest.raises(Unknown):
        gateway.call("GET", "https://x.test/a")


def test_timeout_is_unknown_with_one_attempt(monkeypatch):
    n = []

    def h(req):
        n.append(1)
        raise httpx.ReadTimeout("slow")

    use(monkeypatch, h)
    with pytest.raises(Unknown):
        gateway.call("GET", "https://x.test/a")
    assert len(n) == 1


def test_urls_once_per_process(monkeypatch):
    n = []
    body = (FIX / "gateway_list.json").read_bytes()

    def h(req):
        n.append(1)
        return httpx.Response(200, content=body)

    use(monkeypatch, h)
    u = gateway.urls()
    gateway.urls()
    assert len(n) == 1
    assert u["box"] == "https://api.sprites.dev/v1/gateway/box/conn-box"


def test_urls_two_connections_for_one_provider_is_unknown(monkeypatch):
    body = {"connections": [{"provider": "box", "id": "a"}, {"provider": "box", "id": "b"}]}
    use(monkeypatch, lambda req: httpx.Response(200, json=body))
    with pytest.raises(Unknown, match="box"):
        gateway.urls()


def test_direct_dns_failure_is_dns_layer(monkeypatch):
    import socket

    def h(req):
        try:
            raise socket.gaierror(-2, "Name or service not known")
        except socket.gaierror as e:
            raise httpx.ConnectError("dns") from e

    use(monkeypatch, h)
    with pytest.raises(Refused) as e:
        direct.call("example.invalid", "GET", "/x")
    assert e.value.refusal.layer == "dns" and e.value.refusal.status is None


def test_direct_other_failure_is_not_dns(monkeypatch):
    def h(req):
        raise httpx.ConnectTimeout("t")

    use(monkeypatch, h)
    with pytest.raises(Unknown):
        direct.call("api.osv.dev", "POST", "/v1/query", b"{}")


def test_direct_ok(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(200, json={"vulns": []}))
    assert direct.call("api.osv.dev", "POST", "/v1/query", b"{}").status == 200


def test_fixtures_flow_through_the_client(monkeypatch):
    run = (FIX / "apify_run_ok.json").read_bytes()
    item302 = (FIX / "apify_item_302.json").read_bytes()
    use(monkeypatch, lambda req: httpx.Response(200, content=run if "runs" in req.url.path else item302))
    got = gateway.call_json("POST", "https://x.test/v2/actors/a/runs", {"url": "u"})
    assert got["data"]["status"] == "SUCCEEDED"
    item = gateway.call_json("GET", "https://x.test/v2/datasets/d/items")[0]
    assert item["fetch"]["httpStatusCode"] == 302 and item["markdown"] == ""


def test_npm_fixture_is_labelled_synthetic():
    rec = json.loads((FIX / "npm_record.synthetic.json").read_text())
    assert rec["_synthetic"].startswith("synthetic, labelled")
