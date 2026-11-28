"""Gateway client: one call, no redirect, no retry, refusal layers from the exact body."""
import json
import re
from collections import Counter
from typing import Any, Mapping

import httpx

from pagelog.core.interfaces import Layer, Refusal, Refused, Response, Unknown

BASE = "https://api.sprites.dev/v1/gateway"
LIST_URL = f"{BASE}/list"
TRANSPORT: httpx.BaseTransport | None = None  # tests swap in a fake (seam S1)
_urls: dict[str, str] | None = None


_CONN = re.compile(r"(/gateway/[^/\s?]+/)[^/\s?]+")
_BOT = re.compile(r"bot\d+:[A-Za-z0-9_-]+")


def mask(text: str) -> str:
    """Hide the connection id and any Telegram bot token before text reaches a receipt."""
    return _BOT.sub("bot<token>", _CONN.sub(r"\1<id>", text))


_CONNECTOR_FORM = re.compile(r"endpoint is not supported by the [\w.-]+ connector")


def refusal_layer(text: str) -> Layer | None:
    """Spec 5.2: the layer of a 403 whose whole trimmed body is one of the three gateway forms,
    or a JSON object with exactly one key "error" whose string value is one (the live gateway
    sends {"error":"endpoint is blocked by policy"}). Any other body has no layer."""
    try:
        pairs = json.loads(text, object_pairs_hook=tuple)  # an object is a tuple of every pair
    except (ValueError, RecursionError):  # a deeply nested body raises RecursionError
        pairs = None
    if (isinstance(pairs, tuple) and len(pairs) == 1 and pairs[0][0] == "error"
            and isinstance(pairs[0][1], str)):
        text = pairs[0][1]
    t = text.strip()
    if not t.isascii():  # Q-05m-2: no Unicode look-alike (Kelvin sign U+212A lower-cases to "k")
        return None
    t = t.lower()
    if t == "endpoint is blocked by policy":
        return "our_block_list"
    if t == "endpoint is not in allowed list":
        return "our_allow_list"
    if _CONNECTOR_FORM.fullmatch(t):
        return "connector_list"
    return None


def send(method: str, url: str, body: bytes | None, headers: Mapping[str, str] | None,
         timeout: float) -> Response:
    """The one HTTP step. Any transport failure is Unknown; the original error is `__cause__`."""
    try:
        with httpx.Client(transport=TRANSPORT, follow_redirects=False, timeout=timeout) as c:
            r = c.request(method, url, content=body, headers=dict(headers or {}))
    except (httpx.HTTPError, httpx.InvalidURL, httpx.StreamError, ValueError) as e:
        raise Unknown(mask(f"{method} {url} -> {type(e).__name__} (no retry)")) from e
    return Response(r.status_code, r.content, dict(r.headers))


def classify(method: str, url: str, r: Response) -> Response:
    """Return r when it is a usable 2xx; otherwise raise Refused or Unknown."""
    call = mask(f"{method} {url}")
    text = mask(r.body.decode("utf-8", "replace"))
    if r.status == 403:
        layer = refusal_layer(text)
        if layer is None:
            raise Unknown(f"{call} -> 403 with an unknown body (no retry)", status=403,
                          body=text[:500])
        raise Refused(Refusal(layer, 403, text[:500], call))
    if not 200 <= r.status < 300:
        raise Unknown(f"{call} -> HTTP {r.status} (no retry)", status=r.status,
                      body=text[:500])
    if not r.body.strip():
        raise Unknown(f"{call} -> HTTP {r.status} with an empty body (no retry)", status=r.status)
    return r


def call(method: str, url: str, body: bytes | None = None,
         headers: Mapping[str, str] | None = None, timeout: float = 200) -> Response:
    return classify(method, url, send(method, url, body, headers, timeout))


def call_json(method: str, url: str, payload: Any = None, timeout: float = 200) -> Any:
    body = json.dumps(payload).encode() if payload is not None else None
    r = call(method, url, body, {"Content-Type": "application/json"} if body else None, timeout)
    try:
        return json.loads(r.body)
    except ValueError as e:
        raise Unknown(mask(f"{method} {url} -> body is not JSON (no retry)"), status=r.status) from e


def urls() -> dict[str, str]:
    """Provider -> base URL. Asked once per process; exactly one connection per provider."""
    global _urls
    if _urls is None:
        try:
            items = call_json("GET", LIST_URL)["connections"]
            counts = Counter(c["provider"] for c in items)
            bad = sorted(p for p, n in counts.items() if n != 1)
            if bad:
                raise Unknown(f"not exactly one connection for: {', '.join(bad)}")
            found = {c["provider"]: f"{BASE}/{c['provider']}/{c['id']}" for c in items}
        except (KeyError, TypeError) as e:
            raise Unknown("connector list has an unexpected shape (no retry)") from e
        _urls = found
    return dict(_urls)


def reset() -> None:
    """Forget the cached connector list (tests)."""
    global _urls
    _urls = None
