"""On-disk cache so startup and refresh do not hammer free data sources."""

from __future__ import annotations

import io
import json
import logging
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import httpx

from app.config import settings

log = logging.getLogger("rdk.store")


class NotAFileError(Exception):
    """The server returned a page, not the file we asked for."""

# Some hosts answer a bare script UA with a short HTML page. The second try uses a browser UA.
_BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def cache_path(*parts: str) -> Path:
    path = settings.cache_dir.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _meta(path: Path) -> Path:
    return path.with_name(path.name + ".meta.json")


def _age_hours(path: Path) -> float | None:
    meta = _meta(path)
    if meta.exists():
        try:
            fetched = float(json.loads(meta.read_text())["fetched_at"])
            return (time.time() - fetched) / 3600.0
        except (OSError, ValueError, KeyError):
            pass
    if path.exists():
        return (time.time() - path.stat().st_mtime) / 3600.0
    return None


def _write_meta(path: Path, url: str) -> None:
    _meta(path).write_text(json.dumps({"fetched_at": time.time(), "url": url}))


def read_fresh(path: Path, max_age_hours: float) -> bytes | None:
    if not path.exists() or path.stat().st_size == 0:
        return None
    age = _age_hours(path)
    if age is None or age > max_age_hours:
        return None
    return path.read_bytes()


def is_zip_bytes(data: bytes) -> bool:
    """True only for a zip archive with a readable central directory.

    An HTML or redirect error page does not start with the PK signature, and a
    truncated download fails when the zip directory is read. The whole archive
    is not decompressed here.
    """
    if len(data) < 22 or not data.startswith(b"PK"):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return bool(archive.namelist())
    except zipfile.BadZipFile:
        return False


def _discard(path: Path) -> None:
    path.unlink(missing_ok=True)
    _meta(path).unlink(missing_ok=True)


def http_get(url: str, timeout: float = 45.0, user_agent: str | None = None, attempts: int = 3) -> bytes:
    headers = {
        "User-Agent": user_agent or settings.user_agent,
        "Accept": "*/*",
    }
    last: Exception | None = None
    with httpx.Client(timeout=timeout, follow_redirects=True, headers=headers) as client:
        for attempt in range(max(1, attempts)):
            try:
                response = client.get(url)
                if response.status_code in {429, 500, 502, 503, 504} and attempt < max(1, attempts) - 1:
                    time.sleep(1.2 * (attempt + 1))
                    continue
                response.raise_for_status()
                body = response.content
                content_type = (response.headers.get("content-type") or "").lower()
                head = body.lstrip()[:800].lower()
                if content_type.startswith("text/html") or head.startswith((b"<!doctype", b"<html", b"<head")):
                    raise NotAFileError(f"{url} returned HTML ({len(body)} bytes), not the file")
                return body
            except NotAFileError:
                raise
            except (httpx.HTTPError, httpx.TransportError) as exc:
                last = exc
                if attempt < max(1, attempts) - 1:
                    time.sleep(1.0 * (attempt + 1))
    assert last is not None
    raise last


def _accept(data: bytes, validator: Callable[[bytes], bool] | None) -> bool:
    return validator is None or validator(data)


def cached_bytes(
    url: str,
    path: Path,
    *,
    max_age_hours: float,
    timeout: float = 45.0,
    validator: Callable[[bytes], bool] | None = None,
    attempts: int = 3,
) -> bytes:
    """Fetch ``url`` once per attempt, caching the result on disk.

    ``attempts`` bounds the retries: hosts that are known to be unreachable
    from this server (football-data.co.uk on Render) should be called with
    ``attempts=1`` and a short timeout, so a cold start does not spend a
    minute or more on doomed retries before the fallback sources run.
    """
    fresh = read_fresh(path, max_age_hours)
    if fresh is not None and _accept(fresh, validator):
        return fresh
    if path.exists() and not _accept(path.read_bytes(), validator):
        log.warning("discarding invalid cache %s (%s bytes)", path.name, path.stat().st_size)
        _discard(path)
    last: Exception | None = None
    agents = [settings.user_agent, _BROWSER_UA]
    for attempt in range(max(1, attempts)):
        try:
            data = http_get(url, timeout=timeout, user_agent=agents[min(attempt, len(agents) - 1)], attempts=1)
            if not _accept(data, validator):
                raise ValueError(f"{url} failed validation ({len(data)} bytes, not cached)")
            _write_cache(path, data, url)
            return data
        except Exception as exc:
            last = exc
            log.info("download attempt %s failed for %s: %s", attempt + 1, url, exc)
            time.sleep(1.0 * (attempt + 1))
    if path.exists():
        stale = path.read_bytes()
        if _accept(stale, validator):
            log.warning("using stale cache for %s after %s", path.name, last)
            return stale
        _discard(path)
    assert last is not None
    raise last


def _write_cache(path: Path, data: bytes, url: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".partial")
    temporary.write_bytes(data)
    temporary.replace(path)
    _write_meta(path, url)


def cached_json(url: str, path: Path, *, max_age_hours: float, timeout: float = 30.0) -> dict | list:
    return json.loads(cached_bytes(url, path, max_age_hours=max_age_hours, timeout=timeout))
