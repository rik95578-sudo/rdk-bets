"""Benfica v OFI Crete, Europa League, Thu 10 Dec 2026 20:00 — investigation.

The report said this pairing "cannot be real" (OFI are Greek, so they
would not meet Benfica in the Europa League). Checked live 10 Dec 2026:

* ESPN's uefa.europa scoreboard returns it as a real event:
  id 401915491, 2026-12-10T20:00Z, home Benfica (team 1929),
  away OFI Crete (team 1010), state "pre".
* UEFA's own 2026/27 Europa League league-phase Matchday 6 list has
  "Benfica vs OFI Crete" among the 18 fixtures, and so do Sportradar,
  The Stats Zone and the TNT Sports listings. Benfica are 5th and OFI
  21st in the league-phase table after five games.
* RDK's own loader (`Football._load_europe`, live run) builds exactly
  the 36 fixtures UEFA lists for the day — 18 Europa League, 18
  Conference League, 0 Champions League — with this fixture as
  fb_UEL_2026-12-10_benfica_ofi-crete. The slug mapping (uefa.europa
  -> UEL), the competitors read (homeAway home/away, not swapped) and
  the fixture id are all correct. God Mode / chat cannot join it to a
  wrong fixture either: picks carry the fixture's own home/away, and a
  fixture whose prediction raises is skipped, never re-paired.

So there is no (b) league-mapping error, no (c) join bug and no (d)
home/away swap — and (a) is true in the harmless sense: ESPN returns
the pairing because it is a real fixture. Nationality is not a
constraint in a league phase: any two UEFA clubs can meet. Dropping
this fixture would delete a real game and break the "every game, no
missing games" rule.

What WAS missing, and is fixed here: nothing ever checked that the
payload ESPN returned was actually the league that was asked for.
`scoreboard()` labelled whatever came back with the requested slug's
competition. A wrong-league payload (stale/mis-keyed cache, ESPN-side
mix-up) would have been listed under the wrong competition with no
warning — exactly the symptom reported. `scoreboard()` now drops a
payload whose `leagues[0].slug` differs from the requested league and
logs it; the caller already treats that as "league unavailable".

These tests pin both halves: a wrong-league payload is dropped, and
the real Benfica v OFI event — Portuguese home club, Greek away club,
correct league — passes through untouched.
"""

from datetime import date

import app.data.espn as espn
from app.sports.football import Football


def _event(home="Benfica", away="OFI Crete", day=None):
    day = day or date.today().isoformat()
    return {
        "id": "401915491",
        "uid": "s:600~l:776~e:401915491",
        "date": f"{day}T20:00Z",
        "name": "OFI Crete at Benfica",
        "competitions": [
            {
                "date": f"{day}T20:00Z",
                "status": {"type": {"state": "pre"}},
                "competitors": [
                    {"homeAway": "home", "team": {"id": "1929", "displayName": home}},
                    {"homeAway": "away", "team": {"id": "1010", "displayName": away}},
                ],
            }
        ],
    }


def _payload(slug="uefa.europa", day=None):
    day = day or date.today().isoformat()
    return {
        "leagues": [{"slug": slug, "name": "UEFA Europa League", "calendar": [day]}],
        "events": [_event(day=day)],
    }


def test_scoreboard_drops_a_payload_for_the_wrong_league(monkeypatch):
    monkeypatch.setattr(espn, "cached_json", lambda *a, **k: _payload("uefa.champions"))
    assert espn.scoreboard("soccer", "uefa.europa") is None


def test_scoreboard_keeps_a_payload_for_the_requested_league(monkeypatch):
    monkeypatch.setattr(espn, "cached_json", lambda *a, **k: _payload("uefa.europa"))
    payload = espn.scoreboard("soccer", "uefa.europa")
    assert payload is not None
    assert len(payload["events"]) == 1


def test_scoreboard_keeps_a_payload_with_no_league_metadata(monkeypatch):
    payload = {"events": [_event()]}
    monkeypatch.setattr(espn, "cached_json", lambda *a, **k: payload)
    assert espn.scoreboard("soccer", "uefa.europa") is payload


def test_benfica_v_ofi_loads_as_a_europa_league_fixture(monkeypatch):
    # The real 10 Dec 2026 event, rebuilt with today's date so the test
    # is not tied to one day: Portuguese home club, Greek away club,
    # correct league. A nationality-based drop rule would kill it; the
    # league check must not.
    monkeypatch.setattr(espn, "cached_json", lambda *a, **k: _payload("uefa.europa"))
    football = Football()
    fixtures: list = []
    football._load_europe(fixtures, set())
    assert len(fixtures) == 1
    fixture = fixtures[0]
    assert fixture.home == "Benfica"
    assert fixture.away == "OFI Crete"
    assert fixture.competition_id == "UEL"
    assert fixture.competition_name == "Europa League"
    assert fixture.start_time.endswith("T20:00Z")
    assert fixture.id.startswith("fb_UEL_")
    assert "benfica" in fixture.id and "ofi-crete" in fixture.id


def test_wrong_league_payload_never_loads_as_europa_league(monkeypatch):
    # Same event, but the payload says it is the Champions League board.
    # It may load as a Champions League fixture (that is what the payload
    # is) but never as a Europa League or Conference League one.
    monkeypatch.setattr(espn, "cached_json", lambda *a, **k: _payload("uefa.champions"))
    football = Football()
    fixtures: list = []
    football._load_europe(fixtures, set())
    assert len(fixtures) == 1
    assert fixtures[0].competition_id == "UCL"
    assert fixtures[0].home == "Benfica"
    assert fixtures[0].away == "OFI Crete"
    assert all(fx.competition_id not in ("UEL", "UECL") for fx in fixtures)
