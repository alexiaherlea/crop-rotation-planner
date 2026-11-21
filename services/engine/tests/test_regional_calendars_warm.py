"""Regional calendars, crop group 3: warm-season spring crops (maize, sunflower, soybean,
sorghum, dry beans).

Sowing follows each crop's spring temperature trigger and, never earlier, its last spring
frost at its existing seedling-frost threshold; maturity follows thermal time from sowing
above each crop's own base temperature; all relative to the provisional southern calendar.
Kept apart: software correctness, agronomic consistency (not validation) and integration.
Passing these tests does not validate the calendars or the suitability decisions.
"""

from __future__ import annotations

import copy

import pytest

from fieldshift import pipeline
from fieldshift.evaluator import agroclimate, evaluate
from fieldshift.evaluator.agroclimate import agroclimate_profile
from fieldshift.evaluator.regional_calendars import (
    Climate,
    apply_regional_calendars,
    doy_of,
    load_baseline,
    load_config,
    median_late,
    minimum_maturity,
)
from fieldshift.evaluator.rules import _read, load_rules
from fieldshift.recommender.crop_assessment import assess_crops
from test_agroclimate import daily_env
from test_agroclimate_regions import _points, location, make_request
from test_regional_calendars import adapted, cold_environment, crop, current_rules, env_with_location

WARM = ("maize", "sunflower", "soybean", "sorghum", "dry_beans")
SOUTH = {c["id"]: c for c in _read("ro_south.json")["crops"]}
METHOD = "warm_season_thermal_time"


def warm(key: str, crop_id: str) -> dict:
    return crop(adapted(key), crop_id)


# ---------------------------------------------------------------- software correctness


def test_climate_trigger_frost_and_thermal_time_from_sowing():
    def step(day):  # 0 °C until 9 April, 15 °C afterwards
        return 15.0 if day.timetuple().tm_yday >= 100 else 0.0

    env = daily_env(years=1, tmean=step, spread=5.0)
    series = agroclimate.parse_series(env, 46.0)
    climate = Climate(series, [2010], 0.0, 10.0)
    assert climate.trigger(2010, 10.0) == 103  # 5-day trailing mean reaches 10 °C on day 103
    assert climate.trigger(2010, 30.0) is None
    assert climate.last_frost(2010, -1.0) == 99  # tmin −5 °C until day 99
    assert climate.last_frost(2010, -10.0) == 0  # never that cold
    assert climate.between(2010, 100, 109) == pytest.approx(50)  # 10 days × 5 °C·day
    assert climate.reached_from(2010, 100, 50) == 109
    capped = Climate(series, [2010], 20.0, 10.0, cap_c=30.0)  # 35 °C capped at 30 → 20 °C·day
    assert capped.between(2010, 200, 200) == pytest.approx(20)


def test_median_late_counts_unreached_years_as_latest():
    assert median_late([100, 110, None]) == 110
    assert median_late([100, None, None]) is None
    assert median_late([100, 120, 130, None]) == 125
    assert median_late([]) is None


def test_minimum_maturity_exists_only_where_the_rules_state_one():
    assert minimum_maturity(SOUTH["maize"], 10.0, 30.0) == 1400.0
    assert minimum_maturity(SOUTH["maize"], 6.0, None) is None  # different base: not comparable
    for crop_id in ("sunflower", "soybean", "sorghum", "dry_beans"):
        assert minimum_maturity(SOUTH[crop_id], 10.0, None) is None


def test_crop_parameters_are_crop_specific_and_labelled_as_assumptions():
    config = load_config()
    params = config["crop_parameters"]
    sources = {s["id"] for s in config["sources"]}
    bases = {c: params[c]["base_temperature_c"]["value"] for c in WARM}
    triggers = {c: params[c]["sowing_trigger_c"]["value"] for c in WARM}
    assert bases == {"maize": 10.0, "sunflower": 6.0, "soybean": 10.0, "sorghum": 10.0, "dry_beans": 10.0}
    assert triggers == {"maize": 10.0, "sunflower": 7.0, "soybean": 10.0, "sorghum": 13.0, "dry_beans": 12.0}
    assert params["maize"]["upper_cutoff_c"]["value"] == 30.0
    for crop_id in WARM:
        for name, section in params[crop_id].items():
            assert section["basis"] == "model_assumption", (crop_id, name)
            assert section.get("note"), (crop_id, name)
            assert set(section.get("source_ids", [])) <= sources, (crop_id, name)
    for name, section in config["methods"][METHOD].items():
        assert section["basis"] == "model_assumption" and section.get("note"), name


def test_warm_season_baseline_anchors_maturity_only():
    baseline = load_baseline()
    for crop_id in WARM:
        entry = baseline["crops"][crop_id]
        assert entry["method"] == METHOD
        assert "harvest_end" not in entry  # late harvest dates are not thermal-time anchors
        assert entry["harvest_window_days"] == doy_of(SOUTH[crop_id]["harvest"]["end"]) - doy_of(SOUTH[crop_id]["harvest"]["start"])
        assert entry["sowing_trigger"]["cells_reaching"] == 24
        assert entry["late_frost"]["threshold_c"] == SOUTH[crop_id]["hazards"]["seedling_frost"]["tmin_c"]
        anchor = entry["harvest_start"]
        assert anchor["requirement"] > 0 and anchor["cells_reaching"] >= 23
        assert anchor["envelope"]["p10"] - 1 <= doy_of(anchor["baseline_date"]) <= anchor["envelope"]["p90"] + 1, crop_id
    assert baseline["crops"]["maize"]["upper_cutoff_c"] == 30.0


# ---------------------------------------------------------------- agronomic consistency (not validation)


@pytest.mark.parametrize("key", ["baragan_fixture", "fundulea", "craiova", "timisoara"])
def test_southern_and_western_plain_calendars_are_unchanged(key):
    for crop_id in WARM:
        found = warm(key, crop_id)
        assert found["sowing"] == SOUTH[crop_id]["sowing"] and found["harvest"] == SOUTH[crop_id]["harvest"], crop_id
        assert "climate_unsuitable" not in found and "climate_warning" not in found, crop_id


def test_windows_are_ordered_everywhere_and_sowing_respects_late_frost():
    for key in _points():
        for crop_id in WARM:
            found = warm(key, crop_id)
            sow, harvest = found["sowing"], found["harvest"]
            assert doy_of(sow["start"]) <= doy_of(sow["optimal_end"]) <= doy_of(sow["latest"]), (key, crop_id)
            assert doy_of(harvest["start"]) <= doy_of(harvest["end"]), (key, crop_id)
            assert doy_of(sow["latest"]) < doy_of(harvest["start"]), (key, crop_id)
            parts = found["regional_calendar"]["sowing_shift_components"]
            if parts:
                assert found["regional_calendar"]["shift_days"]["sowing_start"] == max(parts["warming"], parts["late_frost"])


def test_cooler_locations_sow_maize_and_sunflower_later():
    order = ["fundulea", "turda", "cluj_napoca", "suceava"]
    for crop_id in ("maize", "sunflower"):
        shifts = [warm(k, crop_id)["regional_calendar"]["shift_days"]["sowing_start"] for k in order]
        assert shifts == sorted(shifts) and shifts[-1] > shifts[0], (crop_id, shifts)


def test_recorded_warm_season_windows_by_region():
    # Software regression of the model output (2026-11-19), not a validated calendar.
    expected = {
        ("cluj_napoca", "maize"): ("04-08", "05-18", "09-13", "10-13"),
        ("cluj_napoca", "sunflower"): ("03-27", "05-07", "09-16", "10-12"),
        ("cluj_napoca", "dry_beans"): ("05-02", "06-02", "09-13", "10-14"),
        ("iasi", "maize"): ("04-06", "05-16", "09-30", "10-30"),
        ("iasi", "soybean"): ("04-16", "05-21", "09-29", "10-24"),
        ("suceava", "maize"): ("04-16", "05-26", "09-19", "10-19"),
        ("suceava", "sunflower"): ("04-04", "05-15", "09-27", "10-23"),
    }
    for (key, crop_id), (sow_start, sow_latest, h_start, h_end) in expected.items():
        found = warm(key, crop_id)
        assert (found["sowing"]["start"], found["sowing"]["latest"]) == (sow_start, sow_latest), (key, crop_id)
        assert (found["harvest"]["start"], found["harvest"]["end"]) == (h_start, h_end), (key, crop_id)


def test_earliest_maize_hybrid_is_assumed_where_the_southern_one_does_not_fit():
    for key in ("cluj_napoca", "turda", "targu_mures", "suceava"):
        evidence = warm(key, "maize")["regional_calendar"]
        assert evidence["variety"] == "earliest" and evidence["maturity_requirement"] == 1400.0, key
        assert "climate_unsuitable" not in warm(key, "maize"), key
    assert warm("fundulea", "maize")["regional_calendar"]["variety"] == "southern"
    for key in ("brasov", "vatra_dornei"):
        reason = warm(key, "maize")["climate_unsuitable"]
        assert "even an early-maturing variety" in reason, key


def test_short_season_without_a_minimum_gives_a_warning_not_an_exclusion():
    for key, crop_id in (("cluj_napoca", "soybean"), ("cluj_napoca", "sorghum"), ("brasov", "sunflower"), ("brasov", "dry_beans")):
        found = warm(key, crop_id)
        assert "climate_unsuitable" not in found, (key, crop_id)
        assert "earlier-maturing variety would be needed" in found["climate_warning"], (key, crop_id)
        assert 0 < found["regional_calendar"]["maturity_before_autumn_frost_share"] < 0.5


def test_crops_that_never_matured_in_the_record_are_unsuitable():
    cases = [("vatra_dornei", c) for c in WARM] + [("brasov", "soybean"), ("brasov", "sorghum"), ("suceava", "sorghum")]
    for key, crop_id in cases:
        found = warm(key, crop_id)
        assert "climatically unsuitable" in found["climate_unsuitable"], (key, crop_id)
        assert found["regional_calendar"]["maturity_before_autumn_frost_share"] == 0.0, (key, crop_id)
    assert len(adapted("vatra_dornei")["crops"]) == 15  # every crop stays in the catalog


def test_unplaceable_maturity_keeps_the_previous_calendar_not_a_southern_one():
    # Vatra Dornei: the provisional cool band sowed soybean from 15 May; the southern calendar
    # would say 15 April. The previous calendar is kept, never a mix.
    legacy = crop(current_rules("vatra_dornei"), "soybean")
    found = warm("vatra_dornei", "soybean")
    assert found["sowing"] == legacy["sowing"] and found["harvest"] == legacy["harvest"]
    assert found["regional_calendar"]["not_computed"] and found["regional_calendar"]["shift_days"] == {}


# ---------------------------------------------------------------- late frost, cold, missing data, transitional


def test_late_spring_frost_delays_sowing_by_each_crops_own_threshold():
    env = env_with_location("fundulea")
    for row in env["daily"]:
        if row["date"][5:] == "05-10":
            row["tmin"] = -2.0  # a −2 °C frost on 10 May every year
    rules = apply_regional_calendars(load_rules(location("fundulea")), env, agroclimate_profile(env, location("fundulea")))
    maize = crop(rules, "maize")["regional_calendar"]
    assert maize["sowing_shift_components"]["late_frost"] > 30 and maize["sowing_shift_components"]["warming"] == 0
    assert maize["shift_days"]["sowing_start"] == maize["sowing_shift_components"]["late_frost"]
    # Sunflower seedlings tolerate −4 °C in the rules: a −2 °C frost does not move it.
    sunflower = crop(rules, "sunflower")["regional_calendar"]
    assert sunflower["sowing_shift_components"]["late_frost"] == 0


def test_insufficient_thermal_time_makes_all_five_unsuitable_with_reasons():
    env = cold_environment()  # Vatra Dornei 7 °C colder
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    reasons = {c: crop(rules, c).get("climate_unsuitable") for c in WARM}
    assert all(r and "climatically unsuitable" in r for r in reasons.values()), reasons
    assert "does not warm to its sowing temperature" in reasons["sorghum"]  # 13 °C never reached before July


def test_unclassified_location_restores_southern_warm_season_calendars():
    rules = apply_regional_calendars(current_rules("brasov"), env_with_location("brasov"), {"status": "unclassified"})
    for crop_id in WARM:
        assert crop(rules, crop_id)["sowing"] == SOUTH[crop_id]["sowing"], crop_id
    assert any("maize" in gap and "Too little usable weather" in gap for gap in rules["data_gaps"])


def test_missing_field_elevation_uses_the_grid_cell_but_never_excludes_on_it():
    # Cluj: the grid cell is ~60 m above the city; still computable, just later.
    env = env_with_location("cluj_napoca")
    del env["static"]["point_elevation_m"]
    rules = apply_regional_calendars(current_rules("cluj_napoca"), env, agroclimate_profile(env, location("cluj_napoca")))
    found = crop(rules, "sunflower")["regional_calendar"]
    assert found["shift_range_days"] == {}
    assert found["shift_days"]["harvest_start"] > warm("cluj_napoca", "sunflower")["regional_calendar"]["shift_days"]["harvest_start"]
    assert any("field elevation is unknown" in gap for gap in rules["data_gaps"])
    # Turda: the grid cell is ~200 m above the town. At the cell's temperature maize would look
    # unsuitable; with the field elevation unknown that becomes a warning, not an exclusion.
    env = env_with_location("turda")
    del env["static"]["point_elevation_m"]
    rules = apply_regional_calendars(current_rules("turda"), env, agroclimate_profile(env, location("turda")))
    maize = crop(rules, "maize")
    assert "climate_unsuitable" not in maize
    assert "field elevation is unknown" in maize["climate_warning"] and "warning, not an exclusion" in maize["climate_warning"]
    assert maize["regional_calendar"]["exclusion_withheld"] == "field elevation unknown"
    assert "climate_unsuitable" not in warm("turda", "maize")  # with the elevation known it is suitable


def test_transitional_location_discloses_uncertainty():
    rules = adapted("oradea")
    assert agroclimate_profile(env_with_location("oradea"), location("oradea"))["status"] == "transitional"
    assert warm("oradea", "maize")["regional_calendar"]["shift_days"]["harvest_start"] > 0
    assert any("near an agroclimatic boundary" in gap for gap in rules["data_gaps"])


# ---------------------------------------------------------------- integration


def test_unsuitable_crop_is_infeasible_in_plans_and_not_recommended_in_the_screen():
    env, rules = env_with_location("brasov"), adapted("brasov")
    request = make_request(location("brasov"))
    outcome = evaluate(["maize", "pea", "winter_wheat"], request, env, rules)
    assert outcome["feasibility"] == "infeasible"
    assert any("Maize is climatically unsuitable" in v for v in outcome["violations"])
    screen = assess_crops({**request, "assessment_crops": ["maize"]}, env, rules, evaluate)
    assert screen["selected"][0]["status"] == "not_recommended"
    assert not {a["crop_id"] for a in screen["alternatives"]} & {"maize", "soybean", "sorghum"}


def test_climatically_unsuitable_crops_show_no_growing_potential_score():
    # Regression (final review): sunflower at Vatra Dornei was "climatically unsuitable" yet
    # the crop screen showed a growing potential of 97/100 from the replayed seasons.
    env, rules = env_with_location("vatra_dornei"), adapted("vatra_dornei")
    request = make_request(location("vatra_dornei"))
    excluded = [c["id"] for c in rules["crops"] if c.get("climate_unsuitable")]
    assert {"maize", "sunflower", "soybean", "sorghum", "dry_beans"} <= set(excluded)
    screen = assess_crops({**request, "assessment_crops": excluded + ["pea"]}, env, rules, evaluate)
    by_id = {s["crop_id"]: s for s in screen["selected"]}
    for crop_id in excluded:
        assert by_id[crop_id]["status"] == "not_recommended"
        assert by_id[crop_id]["score"] is None
        assert "climatically unsuitable" in by_id[crop_id]["message"]
    assert by_id["pea"]["score"] is not None


def test_warning_crop_stays_feasible_and_carries_the_warning():
    outcome = evaluate(["soybean", "winter_wheat", "pea"], make_request(location("cluj_napoca")), env_with_location("cluj_napoca"), adapted("cluj_napoca"))
    assert outcome["feasibility"] == "feasible"
    warning = next(w for w in outcome["warnings"] if w["message"].startswith("Soybean: the variety assumed"))
    assert warning["severity"] == "medium"


def test_southern_recommendations_are_unchanged_by_the_warm_season_group():
    key = "baragan_fixture"
    request = make_request(location(key))
    env = env_with_location(key)
    group2 = copy.deepcopy(adapted(key))
    legacy = {c["id"]: c for c in load_rules(location(key))["crops"]}
    group2["crops"] = [copy.deepcopy(legacy[c["id"]]) if c["id"] in WARM else c for c in group2["crops"]]
    before = pipeline.computed_result(request, "r", env, group2, evaluate)
    after = pipeline.computed_result(request, "r", env, copy.deepcopy(adapted(key)), evaluate)
    assert [[s["crop_id"] for s in p["steps"]] for p in before["plans"]] == [[s["crop_id"] for s in p["steps"]] for p in after["plans"]]
    for old, new in zip(before["plans"], after["plans"]):
        assert old["scores"] == new["scores"] and old["confidence"] == new["confidence"]
        assert old.get("economics") == new.get("economics")


def test_computed_mode_uses_adapted_maize_end_to_end(monkeypatch):
    env = env_with_location("cluj_napoca")
    env.update({"data_gaps": [], "assumptions": [], "monthly_climate": []})
    monkeypatch.setenv("ENGINE_MODE", "computed")
    monkeypatch.setattr(pipeline, "build_environment", lambda request: copy.deepcopy(env))
    request = make_request(location("cluj_napoca"))
    request["history"] = [{"crop_id": "winter_wheat", "harvest_year": 2026, "source": "typed"}]
    request["preferred_crop"] = "maize"
    result = pipeline._recommend_mode(request, "req-maize")
    steps = [s for p in result["plans"] for s in p["steps"] if s["crop_id"] == "maize"]
    assert steps and all(s["harvest_window"]["start"][5:] == "09-13" for s in steps)
    assert any("spring warming and late frosts" in a for a in result["assumptions"])
    assert {p["confidence"] for p in result["plans"]} == {"low"}  # confidence unchanged in M3
    assert result["climate_context"]["years"] and all("economics" in p for p in result["plans"])


# ---------------------------------------------------------------- maturity not established (review fix)
#
# Regression for the review finding of 2026-11-21: a crop whose maturity before the autumn
# frost the model cannot establish (southern variety maturing in fewer than half of the years,
# no stated minimum) was warned about but kept full climate and productivity scores computed on
# its provisional window, so it could top the recommendations (sorghum at Cluj, 1 of 21 years).
# INS county statistics show soybean grown commercially in Cluj, Mureș, Iași, Suceava and
# Brașov counties, so such crops must not be excluded; their unknown evidence must not be
# scored as good either.

WARNED = {
    "cluj_napoca": {"soybean", "sorghum"},
    "turda": {"soybean", "sorghum"},
    "targu_mures": {"soybean", "sorghum"},
    "iasi": {"sorghum"},
    "suceava": {"soybean"},
    "brasov": {"sunflower", "dry_beans"},
    "ramnicu_valcea": {"sorghum"},
}


def test_maturity_not_established_is_flagged_exactly_for_warned_crops():
    for key in _points():
        # Warm-season crops only; cool-season flags are tested in test_regional_calendars_cool.py.
        flagged = {c["id"] for c in adapted(key)["crops"] if c.get("maturity_unestablished") and c["id"] in WARM}
        warned = {c["id"] for c in adapted(key)["crops"] if c.get("climate_warning") and c["id"] in WARM}
        assert flagged == warned == WARNED.get(key, set()), key
        for crop_id in flagged:
            found = warm(key, crop_id)
            assert "climate_unsuitable" not in found  # uncertain, not excluded
            assert found["maturity_unestablished"]["maturity_before_autumn_frost_share"] < 0.5
    # Maize with the earliest hybrid and excluded crops are not "unestablished".
    assert "maturity_unestablished" not in warm("cluj_napoca", "maize")
    assert "maturity_unestablished" not in warm("brasov", "maize")


def test_rotation_with_an_unestablished_crop_reports_climate_and_productivity_as_unknown():
    env, rules = env_with_location("cluj_napoca"), adapted("cluj_napoca")
    request = make_request(location("cluj_napoca"))
    outcome = evaluate(["pea", "winter_rye", "sorghum"], request, env, rules)
    assert outcome["feasibility"] == "feasible"
    assert outcome["criteria"]["climate"]["score"] is None and outcome["criteria"]["productivity"]["score"] is None
    assert "maturity of grain sorghum before the autumn frost is not established" in outcome["criteria"]["productivity"]["summary"]
    assert outcome["criteria"]["water"]["score"] is not None and outcome["criteria"]["soil"]["score"] is not None
    assert all(row["scores"]["climate"] is None and row["scores"]["productivity"] is None for row in outcome["replay"])
    assert all(row["scores"]["water"] is not None for row in outcome["replay"])
    assert any("Grain sorghum: maturity before the first autumn frost is not established" in g for g in outcome["data_gaps"])
    assert any(w["message"].startswith("Grain sorghum: the variety assumed") for w in outcome["warnings"])
    # The same location without such a crop keeps every criterion.
    other = evaluate(["pea", "winter_rye", "maize"], request, env, rules)
    assert all(other["criteria"][name]["score"] is not None for name in ("water", "soil", "climate", "productivity"))


@pytest.mark.parametrize(
    "key,priorities",
    [
        ("cluj_napoca", {"water": 1, "soil": 0, "climate": 0, "productivity": 1}),  # sorghum topped plan 1
        ("cluj_napoca", {"water": 1, "soil": 1, "climate": 1, "productivity": 1}),
        ("brasov", {"water": 1, "soil": 1, "climate": 1, "productivity": 0}),  # sunflower topped plan 1
    ],
)
def test_unestablished_crops_no_longer_lead_default_recommendations(key, priorities):
    request = make_request(location(key))
    request["priorities"] = priorities
    result = pipeline.computed_result(request, "r", env_with_location(key), copy.deepcopy(adapted(key)), evaluate)
    assert result["status"] == "complete" and len(result["plans"]) == 3
    for plan in result["plans"]:
        assert not {s["crop_id"] for s in plan["steps"]} & WARNED[key], plan["steps"]


def test_a_preferred_unestablished_crop_is_still_offered_with_unknown_scores():
    from fieldshift.contracts import validate

    request = make_request(location("cluj_napoca"))
    request["preferred_crop"] = "soybean"
    result = pipeline.computed_result(request, "r", env_with_location("cluj_napoca"), copy.deepcopy(adapted("cluj_napoca")), evaluate)
    plan = next(p for p in result["plans"] if "soybean" in [s["crop_id"] for s in p["steps"]])
    assert plan["scores"]["climate"] is None and plan["scores"]["productivity"] is None
    assert plan["scores"]["water"] is not None and plan["confidence"] == "low"
    assert plan["replay"] and all(row["scores"]["climate"] is None for row in plan["replay"])
    assert not validate("recommendation-result", result)  # null season scores are allowed by the contract
    # Productivity-only priorities cannot score it at all: it is not recommended, and said so.
    request["priorities"] = {"water": 0, "soil": 0, "climate": 0, "productivity": 1}
    result = pipeline.computed_result(request, "r", env_with_location("cluj_napoca"), copy.deepcopy(adapted("cluj_napoca")), evaluate)
    assert not any("soybean" in [s["crop_id"] for s in p["steps"]] for p in result["plans"])
    assert any("No eligible rotation containing soybean" in g for g in result["data_gaps"])


def test_crop_screen_marks_an_unestablished_crop_uncertain_not_unsuitable():
    request = make_request(location("cluj_napoca"))
    screen = assess_crops({**request, "assessment_crops": ["soybean"]}, env_with_location("cluj_napoca"), adapted("cluj_napoca"), evaluate)
    assert screen["selected"][0]["status"] == "uncertain"
    assert "soybean" not in {a["crop_id"] for a in screen["alternatives"]}


def test_withheld_exclusion_without_field_elevation_is_also_unestablished():
    env = env_with_location("turda")
    del env["static"]["point_elevation_m"]
    rules = apply_regional_calendars(current_rules("turda"), env, agroclimate_profile(env, location("turda")))
    maize = crop(rules, "maize")
    assert maize["regional_calendar"]["exclusion_withheld"] == "field elevation unknown"
    assert maize["maturity_unestablished"]["maturity_before_autumn_frost_share"] < 0.5
