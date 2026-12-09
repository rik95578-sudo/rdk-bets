"""Download cache must not keep an HTML error page in place of a zip."""

import io
import zipfile

from app.store import cached_bytes, is_zip_bytes


def _tiny_zip() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("match.json", '{"info": {}}')
    return buffer.getvalue()


def test_html_error_page_is_not_a_zip():
    page = b"<!DOCTYPE html><html><body>download failed</body></html>"
    assert not is_zip_bytes(page)
    assert not is_zip_bytes(b"")
    assert not is_zip_bytes(b"PK too short")
    assert is_zip_bytes(_tiny_zip())


def test_bad_download_is_not_cached_and_a_later_zip_is(tmp_path, monkeypatch):
    path = tmp_path / "t20s_male_json.zip"
    path.write_bytes(b"<html>not a zip</html>" * 400)
    calls = {"n": 0}
    good = _tiny_zip()

    def fake_get(url, timeout=45, user_agent=None, attempts=3):
        calls["n"] += 1
        if calls["n"] == 1:
            return b"<!DOCTYPE html><html><body>blocked</body></html>"
        return good

    monkeypatch.setattr("app.store.http_get", fake_get)
    data = cached_bytes("https://cricsheet.org/downloads/t20s_male_json.zip", path, max_age_hours=1, validator=is_zip_bytes)
    assert data == good
    assert path.read_bytes() == good
    assert is_zip_bytes(path.read_bytes())
    assert calls["n"] == 2
    # A fresh valid cache is reused and not downloaded again.
    again = cached_bytes("https://cricsheet.org/downloads/t20s_male_json.zip", path, max_age_hours=1, validator=is_zip_bytes)
    assert again == good
    assert calls["n"] == 2
