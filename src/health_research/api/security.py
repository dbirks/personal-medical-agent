"""Local HTTP host, origin, and browser response protections."""

from __future__ import annotations

from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from health_research.config import Settings

_CSP = (
    "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
    "script-src 'self'; connect-src 'self'; frame-ancestors 'none'; "
    "base-uri 'none'; form-action 'self'"
)


def _authority(value: str) -> tuple[str, int | None] | None:
    try:
        parsed = urlsplit(f"//{value}")
        if not parsed.hostname or parsed.username is not None or parsed.password is not None:
            return None
        if parsed.path or parsed.query or parsed.fragment or value.endswith(":"):
            return None
        return parsed.hostname.lower(), parsed.port
    except ValueError:
        return None


def _origin(value: str) -> tuple[str, str, int] | None:
    try:
        parsed = urlsplit(value)
        host = _authority(parsed.netloc)
        if (
            parsed.scheme not in {"http", "https"}
            or not host
            or parsed.path
            or parsed.query
            or parsed.fragment
        ):
            return None
        return (
            parsed.scheme,
            host[0],
            host[1] if host[1] is not None else (443 if parsed.scheme == "https" else 80),
        )
    except ValueError:
        return None


def install_security(app: FastAPI, settings: Settings) -> None:
    allowed = {"127.0.0.1", "localhost", "::1", settings.listen_host.lower().strip("[]")}
    allowed.update(host.lower().strip("[]") for host in getattr(settings, "allowed_hosts", ()))
    public_origin = _origin(settings.public_base_url) if settings.public_base_url else None
    if public_origin:
        allowed.add(public_origin[1])
    users = {user.strip().lower() for user in settings.auth_allowed_users}
    probes = {"/api/v1/health", "/api/v1/ready"}

    @app.middleware("http")
    async def security(request: Request, call_next):
        host_headers = request.headers.getlist("host")
        host = _authority(host_headers[0]) if len(host_headers) == 1 else None
        response = None
        authorization = request.headers.getlist("authorization")
        backup_bearer = (
            request.method == "POST"
            and request.url.path == "/api/v1/admin/backup"
            and settings.backup_token is not None
            and len(authorization) == 1
            and authorization[0].lower().startswith("bearer ")
        )
        probe = request.url.path in probes
        if (
            not backup_bearer
            and not (probe and request.method == "GET")
            and (host is None or host[0] not in allowed)
        ):
            response = JSONResponse({"detail": "invalid host"}, status_code=421)
        elif (
            not backup_bearer
            and settings.auth_enabled
            and not probe
            and (
                len(request.headers.getlist(settings.auth_user_header)) != 1
                or request.headers[settings.auth_user_header].strip().lower() not in users
            )
        ):
            response = JSONResponse({"detail": "authentication required"}, status_code=401)
        elif (
            request.url.path.startswith("/api/v1/") or request.url.path == "/api/v1"
        ) and request.method in {"POST", "PATCH", "PUT", "DELETE"}:
            origin = request.headers.get("origin")
            if origin is not None and not backup_bearer:
                try:
                    parsed = urlsplit(origin)
                    origin_host = _authority(parsed.netloc)
                    origin_port = origin_host[1] if origin_host else None
                    host_port = host[1]
                    default_port = 443 if request.url.scheme == "https" else 80
                    valid = (public_origin is not None and _origin(origin) == public_origin) or (
                        parsed.scheme == request.url.scheme
                        and not parsed.path
                        and not parsed.query
                        and not parsed.fragment
                        and origin_host is not None
                        and origin_host[0] == host[0]
                        and (origin_port or default_port) == (host_port or default_port)
                    )
                except ValueError:
                    valid = False
                if not valid:
                    response = JSONResponse({"detail": "invalid origin"}, status_code=403)
            ctype = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
            body_len = request.headers.get("content-length")
            bodyless = not ctype and (body_len in (None, "0")) and "transfer-encoding" not in request.headers
            # Browser form posts always carry a form content type; bodyless JSON-less writes (e.g. POST
            # /investigations/{id}/pause) are allowed.
            if response is None and not bodyless and ctype != "application/json":
                response = JSONResponse({"detail": "JSON content type required"}, status_code=415)
        if response is None:
            response = await call_next(request)
        response.headers["Content-Security-Policy"] = _CSP
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response
