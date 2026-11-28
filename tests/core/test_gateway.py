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


def test_connection_id_and_bot_token_are_masked(monkeypatch):
    url = "https://api.sprites.dev/v1/gateway/box/SECRETID/2.0/x"
    use(monkeypatch, lambda req: httpx.Response(403, text="endpoint is blocked by policy"))
    with pytest.raises(Refused) as e:
        gateway.call("GET", url)
    assert "SECRETID" not in e.value.refusal.call and "SECRETID" not in e.value.refusal.body
    assert "SECRETID" not in str(e.value) and "/gateway/box/<id>/" in e.value.refusal.call

    def boom(req):
        raise httpx.ReadTimeout("x")

    use(monkeypatch, boom)
    with pytest.raises(Unknown) as u:
        gateway.call("GET", "https://api.telegram.org/bot123456:AbC-d_ef/sendMessage")
    assert "AbC" not in str(u.value) and "bot<token>" in str(u.value)
    use(monkeypatch, lambda req: httpx.Response(302))
    with pytest.raises(Unknown) as u:
        gateway.call("GET", url)
    assert "SECRETID" not in str(u.value)


def test_only_name_not_found_is_dns(monkeypatch):
    import socket

    def lookup(code):
        def h(req):
            try:
                raise socket.gaierror(code, "x")
            except socket.gaierror as e:
                raise httpx.ConnectError("dns") from e
        return h

    for code in (-2, socket.EAI_NONAME):
        use(monkeypatch, lookup(code))
        with pytest.raises(Refused) as e:
            direct.call("example.invalid", "GET", "/")
        assert e.value.refusal.layer == "dns"
    use(monkeypatch, lookup(socket.EAI_AGAIN))
    with pytest.raises(Unknown) as e:
        direct.call("example.invalid", "GET", "/")
    assert not isinstance(e.value, Refused)


@pytest.mark.parametrize("body", [{"connections": [{"provider": "box"}]}, {"connections": [1]},
                                  {"nope": []}, {"connections": [{"id": "a"}]}])
def test_odd_connector_list_is_unknown(monkeypatch, body):
    use(monkeypatch, lambda req: httpx.Response(200, json=body))
    with pytest.raises(Unknown):
        gateway.urls()


@pytest.mark.parametrize("body", [
    "Forbidden: endpoint is not supported by the upstream; ask your connector admin",
    '{"error":"upstream page text: endpoint is blocked by policy"}',
    "endpoint is blocked by policy because of x",
    "<html>endpoint is not in allowed list</html>",
    "endpoint is not supported by the Apify connector and more",
])
def test_403_layer_needs_the_whole_body(monkeypatch, body):
    use(monkeypatch, lambda req: httpx.Response(403, text=body))
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert not isinstance(e.value, Refused)


@pytest.mark.parametrize("text,layer", [
    ("  endpoint is blocked by policy\n", "our_block_list"),
    ("endpoint is not supported by the Box connector", "connector_list"),
    ("endpoint is not supported by the anthropic connector", "connector_list"),
])
def test_403_exact_forms_still_map(monkeypatch, text, layer):
    use(monkeypatch, lambda req: httpx.Response(403, text=text))
    with pytest.raises(Refused) as e:
        gateway.call("GET", "https://x.test/a")
    assert e.value.refusal.layer == layer


@pytest.mark.parametrize("body,layer", [
    # live probe 2026-11-28, evidence/05m/live-403-bodies.txt, byte for byte
    (b'{"error":"endpoint is not in allowed list"}', "our_allow_list"),
    (b'{"error":"endpoint is blocked by policy"}', "our_block_list"),
    (b'{"error": " Endpoint is not supported by the Box connector\\n"}', "connector_list"),
])
def test_403_json_error_body_maps(monkeypatch, body, layer):
    use(monkeypatch, lambda req: httpx.Response(403, content=body))
    with pytest.raises(Refused) as e:
        gateway.call("GET", "https://x.test/a")
    assert e.value.refusal.layer == layer and e.value.refusal.body == body.decode()


@pytest.mark.parametrize("body", [
    '{"error":"endpoint is blocked by policy","code":403}',
    '{"error":"x","error":"endpoint is blocked by policy"}',  # Q-05m-1 (A): one pair in the bytes
    '{"error":403}',
    '{"error":null}',
    '["endpoint is blocked by policy"]',
    '[{"error":"endpoint is blocked by policy"}]',
    '[["error","endpoint is blocked by policy"]]',
    '{"error":{"error":"endpoint is blocked by policy"}}',
    '{"error":["endpoint is blocked by policy"]}',
    '{"detail":{"error":"endpoint is blocked by policy"}}',
    '{"error":"endpoint  is blocked by policy"}',
    '{"error":"endpoint is not in\\tallowed list"}',
    '{"message":"endpoint is blocked by policy"}',
    '"endpoint is blocked by policy"',
    '{"error":"endpoint is blocked by policy"',
])
def test_403_json_body_needs_one_error_string(monkeypatch, body):
    use(monkeypatch, lambda req: httpx.Response(403, text=body))
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert not isinstance(e.value, Refused)


@pytest.mark.parametrize("body", [
    "endpoint is blocKed by policy",  # Kelvin sign U+212A lower-cases to "k"
    '{"error":"endpoint is blocKed by policy"}',
    '{"error":"endpoint is bloc\\u212aed by policy"}',
])
def test_403_non_ascii_form_is_unknown(monkeypatch, body):  # Q-05m-2 (A)
    use(monkeypatch, lambda req: httpx.Response(403, text=body))
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert not isinstance(e.value, Refused)


def test_403_deeply_nested_json_body_is_unknown(monkeypatch):
    body = "[" * 10000 + "]" * 10000  # json.loads raises RecursionError, not ValueError
    use(monkeypatch, lambda req: httpx.Response(403, text=body))
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert not isinstance(e.value, Refused)
    assert str(e.value) == "GET https://x.test/a -> 403 with an unknown body (no retry)"


@pytest.mark.parametrize("url", ["https://exa mple/x\n", "not a url", "https://"])
def test_bad_url_is_unknown(monkeypatch, url):
    use(monkeypatch, lambda req: httpx.Response(200, text="ok"))
    with pytest.raises(Unknown):
        gateway.call("GET", url)
    with pytest.raises(Unknown):
        direct.call("exa mple", "GET", "/x\n")


@pytest.mark.parametrize("reply,status,message", [
    (httpx.Response(302, headers={"location": "https://x.test/b"}), 302,
     "GET https://x.test/a -> HTTP 302 (no retry)"),
    (httpx.Response(500, text="boom"), 500, "GET https://x.test/a -> HTTP 500 (no retry)"),
    (httpx.Response(204), 204, "GET https://x.test/a -> HTTP 204 with an empty body (no retry)"),
    (httpx.Response(403, text="nope"), 403,
     "GET https://x.test/a -> 403 with an unknown body (no retry)"),
])
def test_unknown_carries_the_http_status_and_keeps_its_message(monkeypatch, reply, status, message):
    use(monkeypatch, lambda req: reply)
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert e.value.status == status and str(e.value) == message


def test_unknown_from_a_send_error_has_no_status(monkeypatch):
    def boom(req):
        raise httpx.ConnectError("down")

    use(monkeypatch, boom)
    with pytest.raises(Unknown) as e:
        gateway.call("GET", "https://x.test/a")
    assert e.value.status is None and "ConnectError (no retry)" in str(e.value)
    assert Unknown("x").status is None


def test_a_reply_that_is_not_json_gives_unknown_with_its_status(monkeypatch):
    use(monkeypatch, lambda req: httpx.Response(200, content=b"<html>"))
    with pytest.raises(Unknown) as e:
        gateway.call_json("GET", "https://x.test/a")
    assert e.value.status == 200
    assert str(e.value) == "GET https://x.test/a -> body is not JSON (no retry)"


def test_unknown_takes_one_message_and_a_keyword_only_status():
    with pytest.raises(TypeError):
        Unknown("a", 403)
    e = Unknown("a", status=403)
    assert e.args == ("a",) and str(e) == "a" and e.status == 403
