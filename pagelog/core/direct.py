"""Direct calls to the two data hosts that are not behind a connector."""
import socket
from typing import Mapping

from pagelog.core import gateway
from pagelog.core.interfaces import Refusal, Refused, Response, Unknown


def _is_dns(e: BaseException | None) -> bool:
    while e is not None:
        if isinstance(e, socket.gaierror):
            return True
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
                                  f"{method} {url}")) from e
        raise
    return gateway.classify(method, url, r)
