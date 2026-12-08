"""Owner access is a secret link checked against a SHA-256, not a stored password."""

import hashlib
from urllib.parse import quote

from fastapi.testclient import TestClient

from app.main import create_app

SECRET = "owner-link-9f3c0a7e-do-not-ship"
DIGEST = hashlib.sha256(SECRET.encode()).hexdigest()


def _open_app():
    return TestClient(create_app(load_data=False, access_key=""))


def _private_app():
    app = create_app(load_data=False, access_key_sha256=DIGEST)
    assert app.state.gate.expected_hash == bytes.fromhex(DIGEST)
    return TestClient(app, base_url="https://testserver")


def test_unset_key_leaves_the_app_open():
    with _open_app() as client:
        assert client.get("/").status_code == 200
        assert "RDK" in client.get("/").text
        assert client.get("/api/sports").status_code == 200
        assert client.get("/docs").status_code == 200


def test_no_key_is_a_neutral_private_page_and_api_is_401():
    with _private_app() as client:
        page = client.get("/", follow_redirects=False)
        assert page.status_code == 401
        assert ">Private<" in page.text
        assert "RDK" not in page.text
        assert "football" not in page.text.lower()
        assert "password" not in page.text.lower()
        assert SECRET not in page.text
        api = client.get("/api/sports")
        assert api.status_code == 401
        assert api.json() == {"detail": "Private"}
        docs = client.get("/docs", follow_redirects=False)
        assert docs.status_code == 401
        assert "RDK" not in docs.text
        assert client.get("/health").status_code == 200
        assert client.get("/sw.js").status_code == 200
        assert client.get("/static/icons/icon-192.png").status_code == 200
        assert client.get("/static/js/app.js").status_code == 401
        assert client.get("/static/css/app.css").status_code == 401
        assert client.get("/robots.txt").text.startswith("User-agent: *")
        assert "Disallow: /" in client.get("/robots.txt").text
        assert "noindex" in client.get("/health").headers["x-robots-tag"]
        manifest = client.get("/manifest.webmanifest")
        assert manifest.headers["content-type"].startswith("application/manifest+json")
        body = manifest.json()
        assert SECRET not in manifest.text
        assert DIGEST not in manifest.text
        assert "key=" not in body["start_url"]
        assert body["name"] == "Private"


def test_valid_key_sets_cookie_and_strips_it_from_the_url():
    with _private_app() as client:
        response = client.get("/", params={"key": SECRET, "days": "3"}, follow_redirects=False)
        assert response.status_code == 303
        location = response.headers["location"]
        assert "key=" not in location
        assert SECRET not in location
        assert "days=3" in location
        assert response.cookies["rdk_session"] == SECRET
        set_cookie = response.headers["set-cookie"].lower()
        assert "httponly" in set_cookie
        assert "secure" in set_cookie
        assert "samesite=lax" in set_cookie
        assert "max-age=10368000" in set_cookie
        assert client.get("/api/sports").status_code == 200
        assert client.get("/docs").status_code == 200


def test_wrong_key_does_not_sign_in_and_eventually_backs_off():
    with _private_app() as client:
        bad = client.get("/", params={"key": "not-the-key"}, follow_redirects=False)
        assert bad.status_code == 401
        assert "rdk_session" not in bad.cookies
        assert SECRET not in bad.text
        last = None
        for _ in range(8):
            last = client.get("/api/sports", params={"key": "still-wrong"})
        assert last is not None
        assert last.status_code == 429
        assert last.json() == {"detail": "Private"}
        assert "retry-after" in last.headers


def test_plaintext_env_style_key_is_checked_by_its_hash():
    with TestClient(create_app(load_data=False, access_key=SECRET), base_url="https://testserver") as client:
        denied = client.get("/api/sports")
        assert denied.status_code == 401
        ok = client.get("/", params={"key": SECRET}, follow_redirects=False)
        assert ok.status_code == 303
        assert ok.cookies["rdk_session"] == SECRET
        assert client.get("/api/sports").status_code == 200


def test_hash_file_gates_access_without_keeping_the_key(tmp_path):
    key = "owner+link/secret"
    path = tmp_path / "access_key.sha256"
    path.write_text(hashlib.sha256(key.encode()).hexdigest() + "\n")
    with TestClient(create_app(load_data=False, hash_file=str(path)), base_url="https://testserver") as client:
        assert client.get("/").status_code == 401
        response = client.get("/", params={"key": key}, follow_redirects=False)
        assert response.status_code == 303
        assert key in response.headers["set-cookie"]
        assert "key=" not in response.headers["location"]
        assert client.get("/api/sports").status_code == 200


def test_a_malformed_hash_file_locks_the_app(tmp_path):
    path = tmp_path / "access_key.sha256"
    path.write_text("this-is-not-a-sha256\n")
    with TestClient(create_app(load_data=False, hash_file=str(path)), base_url="https://testserver") as client:
        assert client.get("/", params={"key": SECRET}, follow_redirects=False).status_code == 401
        assert client.get("/").status_code == 401


def test_standalone_start_url_exchanges_the_key_for_a_cookie():
    with _private_app() as signed_in:
        signed_in.get("/", params={"key": SECRET}, follow_redirects=False)
        manifest = signed_in.get("/manifest.webmanifest")
        assert manifest.headers["cache-control"] == "private, no-store"
        body = manifest.json()
        start = body["start_url"]
        assert start == "/?key=" + quote(SECRET, safe="")
        assert body["name"] == "RDK BETS"

    fresh = TestClient(create_app(load_data=False, access_key_sha256=DIGEST), base_url="https://testserver")
    with fresh:
        opened = fresh.get(start, follow_redirects=False)
        assert opened.status_code == 303
        assert "key=" not in opened.headers["location"]
        assert opened.cookies["rdk_session"] == SECRET
        assert fresh.get("/api/sports").status_code == 200
        fresh.cookies.clear()
        assert SECRET not in fresh.get("/manifest.webmanifest").text
