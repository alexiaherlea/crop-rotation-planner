"""Regional calendars, crop group 1: winter cereals (winter wheat, winter barley, triticale, rye).

Data: the 17-location agroclimatic fixture (NASA POWER 2005–2025) and the thermal-time
baseline built from the southern grid cells. Kept apart:

* software correctness — thermal-time arithmetic, configuration, robustness;
* agronomic consistency — cooler places sow earlier and harvest later, windows stay ordered,
  southern calendars stay unchanged, other crop groups are untouched;
* integration — rotations, crop screening, money estimate and Survival Mode inputs still work.

Passing these tests does not validate the regional calendars: they are a thermal-time model
applied to provisional southern calendars.
"""

from __future__ import annotations

import copy
from datetime import date

import pytest

from fieldshift import pipeline
from fieldshift.evaluator import agroclimate, evaluate, regional_calendars
from fieldshift.evaluator.agroclimate import agroclimate_profile
from fieldshift.evaluator.regional_calendars import (
    Climate,
    apply_regional_calendars,
    doy_of,
    implemented_crops,
    load_baseline,
    load_config,
    median_date,
    month_day_of,
)
from fieldshift.evaluator.rules import _read, load_provisional_romania_rules, load_rules
from fieldshift.recommender.crop_assessment import assess_crops
from test_agroclimate import daily_env
from test_agroclimate_regions import _points, environment, location, make_request

WINTER_CEREALS = ("winter_wheat", "winter_barley", "triticale", "winter_rye")
SOUTH = {crop["id"]: crop for crop in _read("ro_south.json")["crops"]}


def current_rules(key: str) -> dict:
    """The rules the engine chose before regional calendars (box or provisional band)."""
    rules = load_rules(location(key))
    if not rules.get("crops"):
        rules = load_provisional_romania_rules(location(key), environment(key))
    return rules


def env_with_location(key: str) -> dict:
    env = environment(key)
    env["location"] = location(key)
    return env


_adapted: dict[str, dict] = {}


def adapted(key: str) -> dict:
    if key not in _adapted:
        env = env_with_location(key)
        _adapted[key] = apply_regional_calendars(current_rules(key), env, agroclimate_profile(env, location(key)))
    return _adapted[key]


def crop(rules: dict, crop_id: str) -> dict:
    return next(c for c in rules["crops"] if c["id"] == crop_id)


# ---------------------------------------------------------------- software correctness


def test_month_day_and_day_of_year_round_trip():
    assert doy_of("01-01") == 1 and doy_of("12-31") == 365 and doy_of("03-01") == 60
    assert all(doy_of(month_day_of(d)) == d for d in range(1, 366))
    assert month_day_of(0) == "01-01" and month_day_of(400) == "12-31"


def test_thermal_time_primitives_on_a_constant_climate():
    env = daily_env(years=1, tmean=lambda d: 10.0)  # 10 °C·day above 0 °C every day
    series = agroclimate.parse_series(env, 46.0)
    climate = Climate(series, [2010], 0.0, 0.0)
    assert climate.at(2010, 100) == pytest.approx(1000)
    assert climate.reached(2010, 1000) == 100
    assert climate.reached(2010, 10_000) is None
    assert climate.dormancy[2010] == 365  # running mean never drops below 5 °C
    assert climate.remaining(2010, 300) == pytest.approx(660)  # days 300–365
    assert climate.leaving(2010, 660) == 300
    assert climate.leaving(2010, 10_000) is None
    cooler = Climate(series, [2010], -4.0, 0.0)
    assert cooler.reached(2010, 1000) == 167  # 6 °C·day per day


def test_median_date_ignores_a_few_missing_years_but_not_many():
    assert median_date([100, 102, None, 104]) == 102
    assert median_date([100, None, None]) is None


def test_configuration_covers_the_15_crops_once_and_states_each_basis():
    config = load_config()
    grouped = [c for group in config["groups"].values() for c in group["crops"]]
    assert sorted(grouped) == sorted(SOUTH) and len(grouped) == 15
    # All four groups are implemented: winter cereals (1), winter rapeseed (2), warm-season (3)
    # and cool-season (4) spring crops.
    assert implemented_crops(config) == {
        **{c: "winter_cereal_thermal_time" for c in WINTER_CEREALS},
        "winter_rapeseed": "winter_rapeseed_thermal_time",
        **{c: "warm_season_thermal_time" for c in ("maize", "sunflower", "soybean", "sorghum", "dry_beans")},
        **{c: "cool_season_thermal_time" for c in ("pea", "oats", "spring_barley", "sugar_beet", "potato")},
    }
    assert {g["status"] for g in config["groups"].values()} == {"implemented"}
    sources = {s["id"] for s in config["sources"]}
    for method_name, method in config["methods"].items():
        for name, section in method.items():
            assert section["basis"] in config["basis_vocabulary"], (method_name, name)
            assert section.get("note"), (method_name, name)
            assert set(section.get("source_ids", [])) <= sources, (method_name, name)
    assert config["baseline"]["status"] == "provisional"


def test_thermal_time_baseline_matches_the_southern_calendars():
    baseline = load_baseline()
    assert baseline["config_version"] == load_config()["version"]
    assert baseline["source"]["cells"] == 24
    for crop_id in WINTER_CEREALS:
        entry = baseline["crops"][crop_id]
        for kind, key, month_day in regional_calendars._anchors(SOUTH[crop_id]):
            anchor = entry[f"{kind}_{key}"]
            assert anchor["baseline_date"] == month_day
            assert anchor["requirement"] > 0 and anchor["cells_reaching"] == 24
            edges = anchor["envelope"]
            assert edges["p10"] <= edges["p50"] <= edges["p90"]
            # The southern cells reach the requirement around the baseline date itself.
            assert edges["p10"] - 1 <= doy_of(month_day) <= edges["p90"] + 1, (crop_id, key)
        # Later harvest dates need more thermal time; later sowing dates leave less.
        assert entry["harvest_start"]["requirement"] < entry["harvest_end"]["requirement"]
        assert entry["sowing_start"]["requirement"] > entry["sowing_optimal_end"]["requirement"] > entry["sowing_latest"]["requirement"]


def test_malformed_or_missing_inputs_leave_the_rules_alone():
    stub = {"crops": ["crop"]}
    assert apply_regional_calendars(stub, {}, None) is stub
    rules = load_rules({"latitude": 44.45, "longitude": 26.5})
    unchanged = apply_regional_calendars(rules, {"daily": []}, {"status": "classified", "elevation": {}})
    assert unchanged["crops"] == rules["crops"]


def test_result_is_deterministic():
    env = env_with_location("cluj_napoca")
    profile = agroclimate_profile(env, location("cluj_napoca"))
    first = apply_regional_calendars(current_rules("cluj_napoca"), env, profile)
    second = apply_regional_calendars(current_rules("cluj_napoca"), env, profile)
    assert first == second


# ---------------------------------------------------------------- agronomic consistency (not validation)


@pytest.mark.parametrize("key", ["baragan_fixture", "fundulea", "craiova", "adamclisi", "timisoara", "lipova"])
def test_southern_and_western_plain_calendars_are_unchanged(key):
    rules = adapted(key)
    for crop_id in WINTER_CEREALS:
        found = crop(rules, crop_id)
        assert found["sowing"] == SOUTH[crop_id]["sowing"], crop_id
        assert found["harvest"] == SOUTH[crop_id]["harvest"], crop_id
        assert set(found["regional_calendar"]["shift_days"].values()) == {0}


def test_every_location_keeps_ordered_windows_for_every_winter_cereal():
    for key in _points():
        for crop_id in WINTER_CEREALS:
            found = crop(adapted(key), crop_id)
            sow, harvest = found["sowing"], found["harvest"]
            assert doy_of(sow["start"]) <= doy_of(sow["optimal_end"]) <= doy_of(sow["latest"]), (key, crop_id)
            assert doy_of(harvest["start"]) <= doy_of(harvest["end"]), (key, crop_id)
            assert harvest["year_offset"] == 1
            assert "climate_unsuitable" not in found, (key, crop_id)


def test_cooler_locations_sow_earlier_and_harvest_later():
    order = ["fundulea", "iasi", "turda", "cluj_napoca", "suceava", "brasov", "vatra_dornei"]
    for crop_id in WINTER_CEREALS:
        shifts = [crop(adapted(k), crop_id)["regional_calendar"]["shift_days"] for k in order]
        harvest = [s["harvest_start"] for s in shifts]
        assert harvest == sorted(harvest), (crop_id, dict(zip(order, harvest)))
        assert all(s["sowing_start"] <= 0 for s in shifts), crop_id
        assert shifts[-1]["sowing_start"] < shifts[0]["sowing_start"]


def test_cool_band_winter_harvest_defect_is_corrected():
    # The provisional cool band moved winter wheat harvest to 25 May – 15 June.
    for key in ("brasov", "vatra_dornei"):
        legacy = crop(current_rules(key), "winter_wheat")
        assert legacy["harvest"]["start"] == "05-25"
        found = crop(adapted(key), "winter_wheat")
        assert doy_of(found["harvest"]["start"]) > doy_of(SOUTH["winter_wheat"]["harvest"]["start"])
        assert doy_of(found["harvest"]["start"]) - doy_of(legacy["harvest"]["start"]) > 45


def test_recorded_winter_wheat_windows_by_region():
    # Software regression of the model output (2026-11-17), not a validated calendar.
    expected = {
        "cluj_napoca": ({"start": "09-24", "optimal_end": "10-11", "latest": "10-29"}, ("07-06", "07-28")),
        "turda": ({"start": "09-27", "optimal_end": "10-13", "latest": "10-30"}, ("07-03", "07-25")),
        "iasi": ({"start": "09-29", "optimal_end": "10-14", "latest": "10-30"}, ("06-28", "07-20")),
        "suceava": ({"start": "09-23", "optimal_end": "10-11", "latest": "10-29"}, ("07-07", "07-30")),
        "brasov": ({"start": "09-25", "optimal_end": "10-13", "latest": "11-04"}, ("07-14", "08-06")),
        "vatra_dornei": ({"start": "09-11", "optimal_end": "09-26", "latest": "10-16"}, ("07-31", "08-26")),
    }
    for key, (sowing, (h_start, h_end)) in expected.items():
        found = crop(adapted(key), "winter_wheat")
        assert found["sowing"] == sowing, key
        assert (found["harvest"]["start"], found["harvest"]["end"]) == (h_start, h_end), key


def test_elevation_uncertainty_is_reported_as_a_shift_range():
    found = crop(adapted("brasov"), "winter_wheat")["regional_calendar"]
    low, high = found["shift_range_days"]["harvest_start"]
    assert low <= found["shift_days"]["harvest_start"] <= high
    assert high - low >= 5  # the basin sits ~480 m below its grid cell


def test_other_crop_groups_and_the_region_are_untouched():
    for key in ("brasov", "cluj_napoca", "fundulea"):
        before, after = current_rules(key), adapted(key)
        assert after["region"] == before["region"]  # confidence inputs unchanged
        for old, new in zip(before["crops"], after["crops"]):
            if old["id"] not in implemented_crops():
                assert new == old, (key, old["id"])
        assert after["successor"] == before["successor"]
        assert after["settings"] == before["settings"]


def test_unclassified_location_falls_back_to_the_southern_calendar_not_the_band_shift():
    env = env_with_location("brasov")
    rules = current_rules("brasov")
    result = apply_regional_calendars(rules, env, {"status": "unclassified"})
    for crop_id in WINTER_CEREALS:
        assert crop(result, crop_id)["sowing"] == SOUTH[crop_id]["sowing"]
        assert "regional_calendar" not in crop(result, crop_id)
    assert any("Too little usable weather" in gap for gap in result["data_gaps"])
    # Every group is now implemented, so no crop keeps the cool band's month shift (pea was
    # band-shifted to 1 April before group 4).
    assert crop(rules, "pea")["sowing"]["start"] == "04-01"
    assert all(c["sowing"] == SOUTH[c["id"]]["sowing"] for c in result["crops"])


def test_missing_field_elevation_uses_the_grid_cell_and_says_so():
    env = env_with_location("brasov")
    del env["static"]["point_elevation_m"]
    profile = agroclimate_profile(env, location("brasov"))
    result = apply_regional_calendars(current_rules("brasov"), env, profile)
    assert any("field elevation is unknown" in gap for gap in result["data_gaps"])
    raw = crop(result, "winter_wheat")["regional_calendar"]
    assert raw["shift_range_days"] == {}  # no lapse-rate range without a field elevation
    # At the mountain grid cell's elevation the basin looks colder than it is.
    assert raw["shift_days"]["harvest_start"] > crop(adapted("brasov"), "winter_wheat")["regional_calendar"]["shift_days"]["harvest_start"]


def test_transitional_location_discloses_local_uncertainty():
    rules = adapted("vatra_dornei")
    assert any("near an agroclimatic boundary" in gap for gap in rules["data_gaps"])


def test_uncertainty_and_adaptation_texts_follow_the_computation():
    # Bărăgan is transitional (near the warm envelope edge) but nothing moves and the
    # lapse-rate range changes nothing: no uncertainty claim, and no claim of adaptation.
    baragan = adapted("baragan_fixture")
    assert not any("near an agroclimatic boundary" in gap for gap in baragan["data_gaps"])
    assert any("match the provisional southern calendars" in a for a in baragan["assumptions"])
    assert not any("are adapted to this location" in a for a in baragan["assumptions"])
    # Cluj moves; Brașov moves and its shift depends on the elevation correction.
    assert any("are adapted to this location" in a for a in adapted("cluj_napoca")["assumptions"])
    assert any("near an agroclimatic boundary" in gap for gap in adapted("brasov")["data_gaps"])


def test_frost_rule_ignores_the_autumn_and_winter_frosts_of_the_growing_cycle():
    # Hard frost every autumn and winter (October–March) but a normal summer: the cereals
    # overwinter in the frost and mature before the following autumn, so they stay suitable.
    def climate(day):
        if day.month in (10, 11, 12, 1, 2, 3):
            return -4.0  # tmin −9 °C: frost on every day of the cold half-year
        return {4: 10.0, 5: 15.0, 6: 19.0, 7: 21.0, 8: 20.0, 9: 15.0}[day.month]

    env = daily_env(years=12, tmean=climate, cell_m=400, point_m=400)
    env["location"] = {"latitude": 47.0, "longitude": 24.0}
    profile = agroclimate_profile(env, env["location"])
    rules = apply_regional_calendars(load_provisional_romania_rules(env["location"], env), env, profile)
    for crop_id in WINTER_CEREALS:
        found = crop(rules, crop_id)
        assert "climate_unsuitable" not in found, crop_id
        assert found["regional_calendar"]["maturity_before_autumn_frost_share"] == 1.0

    # A cold August (frost from 1 August every year): barley matures in late July and stays
    # suitable; wheat, triticale and rye would mature only after that frost and are unsuitable.
    cold_august = daily_env(years=12, tmean=lambda d: 3.0 if d.month == 8 else climate(d), cell_m=400, point_m=400)
    cold_august["location"] = env["location"]
    profile = agroclimate_profile(cold_august, cold_august["location"])
    rules = apply_regional_calendars(load_provisional_romania_rules(cold_august["location"], cold_august), cold_august, profile)
    assert "climate_unsuitable" not in crop(rules, "winter_barley")
    for crop_id in ("winter_wheat", "triticale", "winter_rye"):
        found = crop(rules, crop_id)
        assert "climatically unsuitable" in found["climate_unsuitable"], crop_id
        assert found["regional_calendar"]["maturity_before_autumn_frost_share"] == 0.0


def test_a_date_that_cannot_be_placed_keeps_the_whole_southern_calendar():
    # Too cold for the late harvest thermal time to be reached in most years (the
    # synthetic −7 °C mountain): no mix of shifted and unshifted dates is produced.
    env = cold_environment()
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    for crop_id in WINTER_CEREALS:
        found = crop(rules, crop_id)
        evidence = found["regional_calendar"]
        assert evidence["not_computed"], crop_id
        assert found["sowing"] == SOUTH[crop_id]["sowing"] and found["harvest"] == SOUTH[crop_id]["harvest"], crop_id
        assert evidence["shift_days"] == {} and evidence["shift_range_days"] == {}
        assert "climatically unsuitable" in found["climate_unsuitable"]
    outcome = evaluate(["winter_wheat", "pea", "potato"], make_request(location("vatra_dornei")), env, rules)
    assert "could not be adapted to this location's climate" in outcome["calendar"][0]["reason"]


# ---------------------------------------------------------------- unsuitable climates


def cold_environment() -> dict:
    env = env_with_location("vatra_dornei")
    for row in env["daily"]:
        for field in ("tmin", "tmax", "tmean"):
            row[field] -= 7.0
    return env


def test_too_short_a_season_makes_winter_cereals_unsuitable_with_a_reason():
    env = cold_environment()
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    for crop_id in WINTER_CEREALS:
        reason = crop(rules, crop_id).get("climate_unsuitable")
        # Too cold to accumulate the harvest thermal time in most years: the reason says so.
        assert reason and "climatically unsuitable" in reason and "not warm enough for it to mature" in reason, crop_id
    # All 15 crops stay in the catalog.
    assert len(rules["crops"]) == 15


def test_unsuitable_crop_makes_plans_infeasible_and_is_not_recommended():
    env = cold_environment()
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    request = make_request(location("vatra_dornei"))
    outcome = evaluate(["winter_wheat", "pea", "potato"], request, env, rules)
    assert outcome["feasibility"] == "infeasible"
    assert any("Winter wheat is climatically unsuitable" in v for v in outcome["violations"])
    screen = assess_crops({**request, "assessment_crops": ["winter_wheat"]}, env, rules, evaluate)
    selected = screen["selected"][0]
    assert selected["status"] == "not_recommended" and "climatically unsuitable" in selected["message"]
    assert all(alt["crop_id"] not in WINTER_CEREALS for alt in screen["alternatives"])


# ---------------------------------------------------------------- evaluator output and integration


def test_calendar_entries_state_the_adaptation_and_cite_its_source():
    env = env_with_location("cluj_napoca")
    rules = adapted("cluj_napoca")
    outcome = evaluate(["winter_wheat", "soybean", "pea"], make_request(location("cluj_napoca")), env, rules)
    entry = outcome["calendar"][0]
    assert entry["sowing_window"]["start"] == "2026-10-01"  # field free from 1 October, window opens 24 September
    assert entry["harvest_window"] == {"start": "2027-07-06", "end": "2027-07-28"}
    assert "adapted to this location's climate by thermal time" in entry["reason"]
    assert "harvest 11 days later" in entry["reason"]
    assert "croppilot-thermal-calendar" in entry["source_ids"]
    assert "croppilot-thermal-calendar" in {s["id"] for s in outcome["sources"]}
    pea = outcome["calendar"][2]
    assert pea["source_ids"] == ["ro-agronomy", "croppilot-thermal-calendar"]  # group 4 (cool-season spring crops)
    assert "sowing 12 days later" in pea["reason"]


def test_southern_recommendations_keep_plans_scores_windows_and_money():
    key = "baragan_fixture"
    request = make_request(location(key))
    env = env_with_location(key)
    before = pipeline.computed_result(request, "r", env, load_rules(location(key)), evaluate)
    after = pipeline.computed_result(request, "r", env, copy.deepcopy(adapted(key)), evaluate)
    sequences = lambda result: [[s["crop_id"] for s in p["steps"]] for p in result["plans"]]
    assert sequences(before) == sequences(after)
    for old, new in zip(before["plans"], after["plans"]):
        assert old["scores"] == new["scores"]
        assert old["confidence"] == new["confidence"]
        assert [(s["sowing_window"], s["harvest_window"]) for s in old["steps"]] == [
            (s["sowing_window"], s["harvest_window"]) for s in new["steps"]
        ]
        assert old.get("economics") == new.get("economics")
    assert before["status"] == after["status"]


def test_computed_mode_uses_adapted_calendars_end_to_end(monkeypatch):
    env = env_with_location("cluj_napoca")
    env.update({"data_gaps": [], "assumptions": [], "monthly_climate": []})
    monkeypatch.setenv("ENGINE_MODE", "computed")
    monkeypatch.setattr(pipeline, "build_environment", lambda request: copy.deepcopy(env))
    request = make_request(location("cluj_napoca"))
    request["preferred_crop"] = "winter_wheat"
    result = pipeline._recommend_mode(request, "req-cluj")
    assert result["status"] == "complete" and len(result["plans"]) == 3
    wheat = [s for p in result["plans"] for s in p["steps"] if s["crop_id"] == "winter_wheat"]
    assert wheat, "the preferred crop should appear in a plan"
    assert all(s["harvest_window"]["end"][5:] == "07-28" for s in wheat)
    assert any("thermal time" in a for a in result["assumptions"])
    # Confidence is not modified in this milestone: provisional rules still cap it at low.
    assert {p["confidence"] for p in result["plans"]} == {"low"}
    # Survival Mode and the money estimate still receive their inputs.
    assert result["climate_context"]["years"]
    assert all("economics" in p for p in result["plans"])
