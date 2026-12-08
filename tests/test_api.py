"""API and PWA shell tests. No network and no model fitting."""

from fastapi.testclient import TestClient

from app.main import create_app
from app.sports.common import confidence_payload, prediction_payload


class FakeSport:
    id = "football"
    name = "Football"
    participant = "team"

    def describe(self):
        return {
            "id": self.id,
            "name": self.name,
            "description": "Test league",
            "participant": "team",
            "available": True,
            "error": None,
            "model": "test",
            "data_through": "2026-12-01",
            "competitions": [{"id": "E0", "name": "Premier League", "matches": 10}],
        }

    def competitions(self):
        return self.describe()["competitions"]

    def fixtures_public(self, competition, days):
        return [{
            "id": "fx1",
            "sport": "football",
            "competition_id": "E0",
            "competition_name": "Premier League",
            "start_time": "2026-12-13T15:00:00Z",
            "home": "Arsenal",
            "away": "Liverpool",
            "status": "scheduled",
        }]

    def suggest(self, query, competition, limit):
        return [{"name": "Arsenal", "competition_id": "E0", "competition_name": "Premier League"}]

    def predict(self, **kwargs):
        return prediction_payload(
            sport="football",
            sport_name="Football",
            home="Arsenal",
            away="Liverpool",
            competition_id="E0",
            competition_name="Premier League",
            model="test",
            confidence=confidence_payload(0.7, "Medium confidence in the estimate."),
            outcomes=[
                {"key": "home", "label": "Arsenal", "probability": 0.46},
                {"key": "draw", "label": "Draw", "probability": 0.28},
                {"key": "away", "label": "Liverpool", "probability": 0.26},
            ],
            analysis={
                "summary": "Arsenal are the most likely result.",
                "form": "W W D L W",
                "head_to_head": "Split.",
                "key_factors": ["Home advantage"],
                "confidence_note": "Enough matches.",
            },
            expected={"label": "Expected goals", "home": 1.4, "away": 1.1},
            most_likely_scores=[{"label": "1–1", "probability": 0.12}],
        )


def _client():
    app = create_app(load_data=False, access_key="")
    app.state.hub.sports["football"] = FakeSport()
    return TestClient(app)


def test_health_and_sports():
    with _client() as client:
        health = client.get("/health")
        assert health.status_code == 200
        body = health.json()
        assert body["status"] == "ok"
        assert body["app"] == "RDK BETS"
        sports = client.get("/api/sports").json()
        assert sports[0]["id"] == "football"
        fixtures = client.get("/api/sports/football/fixtures").json()
        assert fixtures[0]["home"] == "Arsenal"


def test_prediction_probabilities_sum_to_one():
    with _client() as client:
        response = client.get("/api/predict", params={"sport": "football", "home": "Arsenal", "away": "Liverpool"})
        assert response.status_code == 200
        body = response.json()
        assert abs(sum(item["probability"] for item in body["outcomes"]) - 1) < 1e-6
        assert "not guarantees" in body["disclaimer"].lower()
        assert body["confidence"]["level"] == "high"


def test_shell_is_an_installable_pwa_document():
    with _client() as client:
        html = client.get("/").text
        assert "RDK BETS" in html
        assert "apple-mobile-web-app-capable" in html
        assert "apple-mobile-web-app-status-bar-style" in html
        assert 'content="black-translucent"' in html
        assert "apple-mobile-web-app-title" in html
        assert "begambleaware.org" in html
        assert "Probabilities, not guarantees" in html
        assert 'name="viewport"' in html
        assert "viewport-fit=cover" in html
        manifest_response = client.get("/manifest.webmanifest")
        assert manifest_response.headers["content-type"].startswith("application/manifest+json")
        manifest = manifest_response.json()
        assert manifest["name"] == "RDK BETS"
        assert manifest["short_name"] == "RDK BETS"
        assert manifest["display"] == "standalone"
        assert manifest["background_color"] == "#06101c"
        assert manifest["theme_color"] == "#071422"
        sizes = {icon["sizes"] for icon in manifest["icons"]}
        assert "192x192" in sizes and "512x512" in sizes
        assert any(icon["purpose"] == "maskable" for icon in manifest["icons"])
        script = client.get("/sw.js").text
        assert "rdk-bets-shell" in script
        assert "/api/" in script
        css = client.get("/static/css/app.css").text
        assert "--accent: #3dff8f" in css
        assert "--bg-0: #06101c" in css
        assert "safe-area-inset" in css
