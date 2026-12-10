"""Button audit batch A regressions (app.js + football predict).

Server-side checks run against the real Football class and the FastAPI app
via TestClient. The frontend has no browser here, so the JS guards are
verified by asserting on the shipped app.js source — the exact strings the
browser executes.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.errors import PredictError
from app.main import create_app
from app.sports.common import Fixture
from app.sports.football import Football

APP_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "app.js"


def _unpriceable_football() -> Football:
    """Football with data loaded but nothing that can price Kairat vs Craiova."""
    football = Football()
    football.available = True
    football.models = {}
    football.clubelo.available = False
    football.clubelo.clubs = []
    football.clubelo.by_norm = {}
    football.clubelo.error = None
    fixture = Fixture(
        id="fb_UECL_kairat_craiova",
        sport="football",
        competition_id="UECL",
        competition_name="Conference League",
        start_time="2026-12-10T18:45:00Z",
        home="Kairat",
        away="Universitatea Craiova",
        badge="UECL",
    )
    football.fixtures = [fixture]
    football.by_id = {fixture.id: fixture}
    return football


def test_unpriceable_european_fixture_is_422_not_503():
    football = _unpriceable_football()
    with pytest.raises(PredictError) as excinfo:
        football.predict(fixture_id="fb_UECL_kairat_craiova")
    assert excinfo.value.status == 422
    assert "Kairat" in excinfo.value.message
    assert "Craiova" in excinfo.value.message
    assert "cannot be priced" in excinfo.value.message or "no ClubElo rating" in excinfo.value.message


def test_unpriceable_domestic_pair_is_422_not_503():
    football = _unpriceable_football()
    football.index.add("Kairat", competition_id="KAZ", competition_name="Kazakhstan Premier League")
    football.index.add("Universitatea Craiova", competition_id="ROU", competition_name="Liga I")
    with pytest.raises(PredictError) as excinfo:
        football.predict(home="Kairat", away="Universitatea Craiova")
    assert excinfo.value.status == 422
    assert "cannot be priced" in excinfo.value.message


def test_data_not_loaded_is_still_503():
    football = Football()
    football.available = False
    football.error = "Football data is not loaded."
    with pytest.raises(PredictError) as excinfo:
        football.predict(home="Arsenal", away="Liverpool")
    assert excinfo.value.status == 503
    assert "not loaded" in excinfo.value.message


def _client_with_football(football: Football) -> TestClient:
    app = create_app(load_data=False, access_key="")
    app.state.hub.sports["football"] = football
    return TestClient(app)


def test_api_returns_422_for_unpriceable_fixture():
    with _client_with_football(_unpriceable_football()) as client:
        response = client.get("/api/predict/football/fb_UECL_kairat_craiova")
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "Kairat" in detail["message"]
    assert "Craiova" in detail["message"]


def test_api_still_returns_503_when_data_not_loaded():
    football = Football()
    football.available = False
    football.error = "Football data is not loaded."
    with _client_with_football(football) as client:
        response = client.get("/api/predict/football/fb_UECL_kairat_craiova")
    assert response.status_code == 503


def _js() -> str:
    return APP_JS.read_text()


def test_api_retries_503_only_on_the_loading_signal_and_caps_at_ten():
    js = _js()
    assert "attempt < 400" not in js, "unbounded ~40-minute retry is still present"
    assert "attempt < 10" in js
    assert '"Updating data"' in js
    assert 'Retry-After' in js
    # The guard must gate the retry: a 503 without the signal falls through
    # to the generic error throw instead of sleeping and retrying.
    guard = js[js.index("response.status === 503"):js.index("if (!response.ok)")]
    assert "isLoadingSignal" in guard
    assert "setUpdating(true)" in guard
    assert "sleep(6000)" in guard


def test_click_handler_ignores_details_summary_and_detail_fixtures():
    js = _js()
    assert 'event.target.closest("details, summary")' in js
    assert 'closest(".detail, .pro-extra")' in js
    # The guards sit before the sport/tab/fixture branches: the detail's
    # .pro-extra carries data-sport/data-fixture, so a disclosure click
    # would otherwise fire the sport branch first (live Dec 2026 failure).
    handler = js[js.index('document.body.addEventListener("click"'):]
    assert handler.index('closest("details, summary")') < handler.index('closest("[data-sport]")')
    assert handler.index('closest(".detail, .pro-extra")') < handler.index("openFixture(fixture.dataset.fixture)")
    # "Show full matrix" still works: its handler lives inside the detail guard.
    assert 'event.target.id === "matrix-toggle"' in js


def test_open_fixture_error_restores_list_and_surfaces_error():
    js = _js()
    block = js[js.index("async function openFixture"):js.index("async function submitPredict")]
    catch = block[block.index("} catch (error) {"):]
    assert "state.error = error.message" in catch
    assert "state.prediction = null" in catch
    assert "state.detailOnly = false" in catch
    assert "state.loading = false" in block
    # render() after the failure shows the list error box, not skeletons:
    # renderFixtures checks loading first, then the error box.
    fixtures = js[js.index("function renderFixtures()"):]
    assert fixtures.index("if (state.loading) return skeleton()") < fixtures.index('if (state.error)')
    assert "error-box" in fixtures


def test_render_sports_preserves_identical_competition_select():
    js = _js()
    block = js[js.index("function renderSports()"):js.index("function skeleton()")]
    assert 'compEl.querySelector("#comp")' in block
    assert "existing.options" in block
    assert "existing.value = state.competition" in block
    # Rebuild only when the option list actually changed.
    assert "every((opt, i) => opt.value === optionIds[i])" in block


def test_back_button_always_visible_and_always_closes_detail():
    js = _js()
    assert 'state.detailOnly ? `<button class="btn secondary back"' not in js
    assert '<button class="btn secondary back" type="button" id="back">Back to fixtures</button>' in js
    # Back is handled inside the detail guard via closest() (so clicks on
    # the button text work too), before any fixture lookup.
    back = js[js.index('closest("#back")'):]
    back = back[: back.index("}", back.index("render();")) + 1]
    assert "state.detailOnly = false" in back
    assert "state.prediction = null" in back
    assert "window.innerWidth >= 960 ? state.prediction" not in js


def test_whole_fixture_card_opens_the_detail():
    js = _js()
    block = js[js.index("function renderFixtures()"):]
    article = block[block.index("<article"):block.index("</article>")]
    assert 'data-fixture="${esc(fixture.id)}"' in article
    assert 'class="card fixture' in article
    # The Probabilities button still carries data-fixture too.
    assert '<button class="btn full" type="button" data-fixture="${esc(fixture.id)}">Probabilities</button>' in block


def test_predict_form_preserves_team_names_across_sport_switch():
    js = _js()
    assert "predictHome: \"\"" in js
    assert "predictAway: \"\"" in js
    # Pre-filled from state when the form renders.
    assert 'value="${esc(state.predictHome)}"' in js
    assert 'value="${esc(state.predictAway)}"' in js
    # Stored on every keystroke and on submit.
    input_handler = js[js.index('document.body.addEventListener("input"'):]
    assert "state.predictHome = event.target.value" in input_handler
    assert "state.predictAway = event.target.value" in input_handler
    submit = js[js.index("async function submitPredict"):]
    assert 'state.predictHome = data.get("home")' in submit
    assert 'state.predictAway = data.get("away")' in submit
    # Switching sport clears only the prediction, not the names.
    sport_branch = js[js.index('const sport = event.target.closest("[data-sport]")'):]
    sport_branch = sport_branch[: sport_branch.index("return;", sport_branch.index("loadFixtures()"))]
    assert "state.prediction = null" in sport_branch
    assert "predictHome" not in sport_branch
    assert "predictAway" not in sport_branch
