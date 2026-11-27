"""Direct calls to the two data hosts that are not behind a connector."""
import socket
from typing import Mapping

from pagelog.core import gateway
from pagelog.core.interfaces import Refusal, Refused, Response, Unknown


# Name not found (NXDOMAIN, or a resolver that refuses). Temporary errors (EAI_AGAIN) are not.
_NAME_NOT_FOUND = {-2, socket.EAI_NONAME, socket.EAI_FAIL,
                   getattr(socket, "EAI_NODATA", -5)}


def _is_dns(e: BaseException | None) -> bool:
    while e is not None:
        if isinstance(e, socket.gaierror):
            return e.args[0] in _NAME_NOT_FOUND
        e = e.__cause__ or e.__context__
    return False


def call(host: str, method: str, path: str, body: bytes | None = None,
         headers: Mapping[str, str] | None = None, timeout: float = 30) -> Response:
    url = f"https://{host}{path}"
    try:
        r = gateway.send(method, url, body, headers, timeout)
    except Unknown as e:
        if _is_dns(e.__cause__):
            raise Refused(Refusal("dns", None, f"name lookup failed for {host}",
                                  gateway.mask(f"{method} {url}"))) from e
        raise
    return gateway.classify(method, url, r)
