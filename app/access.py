"""Owner-only access via a secret link, not a password form.

The check value is the SHA-256 of the key. It can come from RDK_ACCESS_KEY
(hashed at startup), from RDK_ACCESS_KEY_SHA256, or from the committed file
deploy/access_key.sha256. Nothing that grants access has to be committed.

A visit to any URL with ?key=<the key> stores that key in an HttpOnly cookie
and redirects to the same URL without the key. Later requests hash the cookie
and compare it to the stored hash. There is no server-side signing secret.

iOS home-screen apps do not share Safari's cookies. The manifest, when fetched
with a valid cookie, puts that same key on start_url. The first standalone
launch exchanges it for a cookie and drops it from the address.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import os
import re
import threading
import time
from pathlib import Path
from urllib.parse import quote, urlencode

from fastapi import Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

log = logging.getLogger("rdk.access")

COOKIE = "rdk_session"
COOKIE_MAX_AGE = 120 * 24 * 60 * 60
_KEY_MAX_LEN = 512
_FAIL_WINDOW = 10 * 60
_FAIL_LIMIT = 8
_HASH_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_OMITTED = object()

HASH_FILE = Path(__file__).resolve().parent.parent / "deploy" / "access_key.sha256"

PRIVATE_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="robots" content="noindex, nofollow">
<title>Private</title>
<style>
  html, body { margin: 0; height: 100%; background: #111; color: #bdbdbd;
    font-family: system-ui, sans-serif; }
  body { display: grid; place-items: center; }
  p { margin: 0; font-size: 15px; letter-spacing: 0.04em; }
</style>
</head>
<body><p>Private</p></body>
</html>
"""

_PUBLIC_EXACT = {
    "/health",
    "/healthz",
    "/robots.txt",
    "/manifest.webmanifest",
    "/sw.js",
}
_PUBLIC_PREFIXES = ("/static/icons/", "/static/splash/")


def digest_key(key: str) -> bytes:
    return hashlib.sha256(key.encode("utf-8")).digest()


def key_matches_hash(key: str, expected: bytes) -> bool:
    """Hash the presented key and compare in constant time."""
    actual = digest_key(key)
    if len(expected) != len(actual):
        return False
    return hmac.compare_digest(actual, expected)


def decode_sha256(text: str) -> bytes | None:
    """Return the raw digest, or None when the text is not 64 hex characters."""
    cleaned = text.strip().lower()
    if not _HASH_RE.match(cleaned):
        log.error("access key hash is not 64 hex characters; no key will be accepted")
        return b""
    return bytes.fromhex(cleaned)


def _hash_from_file(path: Path) -> tuple[bytes | None, str]:
    if not path.is_file():
        return None, ""
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return None, ""
    decoded = decode_sha256(text)
    if decoded is None:
        return None, ""
    return decoded, f"file {path.name}"


def resolve_access_hash(
    access_key: str | None | object = _OMITTED,
    access_key_sha256: str | None | object = _OMITTED,
    hash_file: str | Path | None | object = _OMITTED,
) -> tuple[bytes | None, str]:
    """Pick the hash that presented keys are checked against.

    An explicit empty access_key and access_key_sha256 means "open", which is
    how tests avoid a hash file that a deployment has committed. With no
    explicit arguments, the process reads the environment and then the file.
    """
    explicit = (
        access_key is not _OMITTED
        or access_key_sha256 is not _OMITTED
        or hash_file is not _OMITTED
    )
    if explicit:
        if isinstance(access_key, str) and access_key.strip():
            return digest_key(access_key.strip()), "argument"
        if isinstance(access_key_sha256, str) and access_key_sha256.strip():
            return decode_sha256(access_key_sha256), "argument"
        if isinstance(hash_file, (str, Path)) and str(hash_file).strip():
            return _hash_from_file(Path(hash_file))
        return None, ""

    raw = os.environ.get("RDK_ACCESS_KEY", "").strip()
    if raw:
        return digest_key(raw), "RDK_ACCESS_KEY"
    hexhash = os.environ.get("RDK_ACCESS_KEY_SHA256", "").strip()
    if hexhash:
        return decode_sha256(hexhash), "RDK_ACCESS_KEY_SHA256"
    return _hash_from_file(HASH_FILE)


class _Failures:
    def __init__(self) -> None:
        self._hits: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def record(self, ip: str) -> None:
        now = time.time()
        with self._lock:
            recent = [stamp for stamp in self._hits.get(ip, []) if now - stamp < _FAIL_WINDOW]
            recent.append(now)
            self._hits[ip] = recent

    def clear(self, ip: str) -> None:
        with self._lock:
            self._hits.pop(ip, None)

    def blocked(self, ip: str) -> int:
        """Seconds the caller should wait, or 0 if they may try."""
        now = time.time()
        with self._lock:
            recent = [stamp for stamp in self._hits.get(ip, []) if now - stamp < _FAIL_WINDOW]
            self._hits[ip] = recent
            extra = len(recent) - _FAIL_LIMIT
            if extra < 0:
                return 0
            return min(900, 2 ** extra)


class Gate:
    def __init__(self, expected_hash: bytes | None) -> None:
        self.expected_hash = expected_hash
        self.failures = _Failures()

    @property
    def enabled(self) -> bool:
        return self.expected_hash is not None

    def key_matches(self, key: str | None) -> bool:
        if not self.enabled or not key or len(key) > _KEY_MAX_LEN or self.expected_hash is None:
            return False
        return key_matches_hash(key, self.expected_hash)

    def accepted_key(self, request: Request) -> str | None:
        """The cookie value, when it hashes to the stored hash."""
        if not self.enabled:
            return None
        value = request.cookies.get(COOKIE)
        if value and self.key_matches(value):
            return value
        return None


def launch_start_url(prefix: str, key: str) -> str:
    return f"{prefix}/?key={quote(key, safe='')}"


def is_public_path(path: str) -> bool:
    if path in _PUBLIC_EXACT:
        return True
    return any(path.startswith(prefix) for prefix in _PUBLIC_PREFIXES)


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _https(request: Request) -> bool:
    forwarded = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if forwarded:
        return forwarded == "https"
    return request.url.scheme == "https"


def _clean_location(request: Request) -> str:
    kept = [(key, value) for key, value in request.query_params.multi_items() if key not in {"key", "install"}]
    location = request.url.path or "/"
    if kept:
        location = f"{location}?{urlencode(kept)}"
    return location


def _wants_json(request: Request) -> bool:
    path = request.url.path
    if path.startswith("/api") or path in {"/openapi.json"}:
        return True
    accept = request.headers.get("accept") or ""
    return "application/json" in accept and "text/html" not in accept


def _private(request: Request, status: int, retry_after: int = 0) -> Response:
    headers = {"Cache-Control": "no-store"}
    if retry_after:
        headers["Retry-After"] = str(retry_after)
    if _wants_json(request):
        return JSONResponse({"detail": "Private"}, status_code=status, headers=headers)
    return HTMLResponse(PRIVATE_HTML, status_code=status, headers=headers)


def _enter(request: Request, key: str) -> RedirectResponse:
    response = RedirectResponse(_clean_location(request), status_code=303, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        COOKIE,
        key,
        max_age=COOKIE_MAX_AGE,
        httponly=True,
        secure=_https(request),
        samesite="lax",
        path="/",
    )
    return response


def redact_secrets(text: str) -> str:
    return re.sub(r"(key|install)=([^&\s\"]+)", r"\1=REDACTED", text)


class _RedactFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact_secrets(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(redact_secrets(item) if isinstance(item, str) else item for item in record.args)
        return True


def install_log_redaction() -> None:
    for name in ("uvicorn.access", "uvicorn.error", "rdk", "rdk.access"):
        logger = logging.getLogger(name)
        if any(isinstance(existing, _RedactFilter) for existing in logger.filters):
            continue
        logger.addFilter(_RedactFilter())


async def enforce(request: Request, call_next, gate: Gate):
    if not gate.enabled or is_public_path(request.url.path):
        return await call_next(request)

    supplied = request.query_params.get("key")
    if supplied is not None:
        ip = _client_ip(request)
        if gate.key_matches(supplied):
            gate.failures.clear(ip)
            return _enter(request, supplied)
        gate.failures.record(ip)
        wait = gate.failures.blocked(ip)
        log.info("rejected access key from %s", ip)
        return _private(request, 429 if wait else 401, wait)

    if gate.accepted_key(request):
        return await call_next(request)
    return _private(request, 401)
