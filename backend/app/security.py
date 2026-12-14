from __future__ import annotations

from collections.abc import Awaitable, Callable
from urllib.parse import urlparse

from fastapi import Request, Response
from fastapi.responses import JSONResponse

ALLOWED_HOSTNAMES = {"127.0.0.1", "localhost"}
MUTATING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _extract_hostname(host_header: str) -> str:
    host = host_header.strip().lower()
    if host.startswith("["):
        # IPv6 literal — reject since we only bind IPv4 127.0.0.1
        return ""
    if ":" in host:
        name, port_str = host.split(":", 1)
        if not port_str.isdigit():
            return ""
        return name
    return host


def _is_allowed_origin(origin_header: str, expected_host_header: str | None) -> bool:
    if not origin_header:
        return False
    parsed = urlparse(origin_header.strip())
    if parsed.scheme != "http":
        return False
    if parsed.hostname not in ALLOWED_HOSTNAMES:
        return False
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        return False
    if expected_host_header:
        req_host = expected_host_header.strip().lower()
        # Allow matching port if Host carries port; if Host has no port (e.g., port 80),
        # require Origin to have no explicit port either.
        if ":" in req_host:
            expected_port = req_host.split(":", 1)[1]
            if str(parsed.port or "") != expected_port:
                return False
        elif parsed.port is not None:
            return False
    return True


async def localhost_security_middleware(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Enforce 127.0.0.1/localhost Host allowlist and same-origin checks on writes.

    No CORS middleware is used anywhere in this application.
    """
    raw_host = request.headers.get("host", "")
    hostname = _extract_hostname(raw_host)
    if hostname not in ALLOWED_HOSTNAMES:
        return JSONResponse(
            status_code=403,
            content={"detail": f"Forbidden Host header: {raw_host!r}"},
        )

    if request.method.upper() in MUTATING_METHODS:
        origin = request.headers.get("origin", "")
        if not _is_allowed_origin(origin, raw_host):
            return JSONResponse(
                status_code=403,
                content={"detail": f"Forbidden or missing Origin for {request.method}: {origin!r}"},
            )

    return await call_next(request)
