"""Regional calendars, crop group 4: cool-season spring crops (pea, oats, spring barley, sugar
beet, potato).

Sowing follows each crop's early-spring temperature trigger and, never earlier, its last spring
frost at its existing seedling-frost threshold (oats have none); maturity follows thermal time
from sowing for pea, oats, spring barley and potato; sugar beet keeps its provisional harvest
campaign and is checked against a minimum vegetation period. All relative to the provisional
southern calendar. Kept apart: software correctness, agronomic consistency (not validation) and
integration. Passing these tests does not validate the calendars or the suitability decisions.
"""

from __future__ import annotations

import copy

import pytest

from fieldshift import pipeline
from fieldshift.evaluator import evaluate
from fieldshift.evaluator.agroclimate import agroclimate_profile
from fieldshift.evaluator.regional_calendars import (
    CAMPAIGN,
    COOL_METHOD,
    apply_regional_calendars,
    doy_of,
    harvest_anchor,
    load_baseline,
    load_config,
    seedling_frost_threshold,
)
from fieldshift.evaluator.rules import _read, load_rules
from fieldshift.recommender.crop_assessment import assess_crops
from test_agroclimate_regions import _points, location, make_request
from test_regional_calendars import adapted, cold_environment, crop, current_rules, env_with_location

COOL = ("pea", "oats", "spring_barley", "sugar_beet", "potato")
THERMAL = ("pea", "oats", "spring_barley", "potato")  # maturity anchored by thermal time
SOUTH = {c["id"]: c for c in _read("ro_south.json")["crops"]}


def cool(key: str, crop_id: str) -> dict:
    return crop(adapted(key), crop_id)


# ---------------------------------------------------------------- software correctness


def test_crop_parameters_are_crop_specific_and_labelled_as_assumptions():
    config = load_config()
    params = config["crop_parameters"]
    sources = {s["id"] for s in config["sources"]}
    assert {c: params[c]["base_temperature_c"]["value"] for c in THERMAL} == {
        "pea": 0.0, "oats": 0.0, "spring_barley": 0.0, "potato": 2.0
    }
    assert {c: params[c]["sowing_trigger_c"]["value"] for c in COOL} == {
        "pea": 5.0, "oats": 5.0, "spring_barley": 5.0, "sugar_beet": 5.0, "potato": 6.0
    }
    # Sugar beet: no maturity stage, so no base temperature; a sourced minimum vegetation period.
    assert "base_temperature_c" not in params["sugar_beet"]
    assert harvest_anchor(config, "sugar_beet") == CAMPAIGN
    assert params["sugar_beet"]["minimum_vegetation_days"]["value"] == 180
    assert all(harvest_anchor(config, c) == "thermal_time_from_sowing" for c in THERMAL)
    for crop_id in COOL:
        for name, section in params[crop_id].items():
            assert section["basis"] == "model_assumption", (crop_id, name)
            assert section.get("note"), (crop_id, name)
            assert set(section.get("source_ids", [])) <= sources, (crop_id, name)
    for name, section in config["methods"][COOL_METHOD].items():
        assert section["basis"] == "model_assumption" and section.get("note"), name


def test_only_existing_seedling_frost_rules_are_used():
    # No new frost thresholds: pea −6, spring barley −4, sugar beet −3, potato −2 °C (provisional
    # crop rules); oats have no seedling-frost rule.
    assert {c: seedling_frost_threshold(SOUTH[c]) for c in COOL} == {
        "pea": -6, "oats": None, "spring_barley": -4, "sugar_beet": -3, "potato": -2
    }


def test_cool_season_baseline_matches_the_southern_calendars():
    baseline = load_baseline()
    for crop_id in COOL:
        entry = baseline["crops"][crop_id]
        assert entry["method"] == COOL_METHOD
        assert entry["sowing_trigger"]["cells_reaching"] == 24
        assert entry["harvest_window_days"] == doy_of(SOUTH[crop_id]["harvest"]["end"]) - doy_of(SOUTH[crop_id]["harvest"]["start"])
        assert ("late_frost" in entry) == (crop_id != "oats"), crop_id
        if crop_id == "sugar_beet":
            assert "harvest_start" not in entry and entry["harvest_anchor"] == CAMPAIGN
            assert entry["base_temperature_c"] is None
            continue
        anchor = entry["harvest_start"]
        assert anchor["requirement"] > 0 and anchor["cells_reaching"] == 24
        assert anchor["envelope"]["p10"] - 1 <= doy_of(anchor["baseline_date"]) <= anchor["envelope"]["p90"] + 1, crop_id


# ---------------------------------------------------------------- agronomic consistency (not validation)


@pytest.mark.parametrize("key", ["baragan_fixture", "fundulea", "craiova", "lipova", "ramnicu_valcea", "ramnicu_sarat"])
def test_southern_and_western_plain_sowing_is_unchanged(key):
    for crop_id in COOL:
        found = cool(key, crop_id)
        assert found["sowing"] == SOUTH[crop_id]["sowing"], (key, crop_id)
        # Harvest moves at most 2 days (maturity clamped to the southern range).
        assert abs(found["regional_calendar"]["shift_days"]["harvest_start"]) <= 2, (key, crop_id)
        assert "climate_unsuitable" not in found and "climate_warning" not in found, (key, crop_id)


def test_windows_are_ordered_everywhere_and_sowing_respects_late_frost():
    for key in _points():
        for crop_id in COOL:
            found = cool(key, crop_id)
            sow, harvest = found["sowing"], found["harvest"]
            assert doy_of(sow["start"]) <= doy_of(sow["optimal_end"]) <= doy_of(sow["latest"]), (key, crop_id)
            assert doy_of(harvest["start"]) <= doy_of(harvest["end"]), (key, crop_id)
            assert doy_of(sow["latest"]) < doy_of(harvest["start"]), (key, crop_id)
            parts = found["regional_calendar"]["sowing_shift_components"]
            shift = found["regional_calendar"]["shift_days"]["sowing_start"]
            if crop_id == "oats":
                assert parts["late_frost"] is None and shift == parts["warming"], key
            else:
                assert shift == max(parts["warming"], parts["late_frost"]), (key, crop_id)


def test_cooler_locations_sow_later():
    order = ["fundulea", "turda", "cluj_napoca", "suceava", "vatra_dornei"]
    for crop_id in COOL:
        shifts = [cool(k, crop_id)["regional_calendar"]["shift_days"]["sowing_start"] for k in order]
        assert shifts == sorted(shifts) and shifts[0] == 0 and shifts[-1] >= 30, (crop_id, shifts)


def test_sugar_beet_keeps_its_provisional_harvest_campaign_everywhere():
    for key in _points():
        found = cool(key, "sugar_beet")
        assert found["harvest"] == SOUTH["sugar_beet"]["harvest"], key
        assert found["regional_calendar"]["harvest_anchor"] == CAMPAIGN
        assert found["regional_calendar"]["maturity_before_autumn_frost_share"] is None


def test_sugar_beet_sowing_outside_the_south_and_west_compared_with_published_guidance():
    # Consistency check, not validation: Borcean (2013) gives the second ten days of March for
    # sugar-beet sowing in the south and west and the last ten days elsewhere. The model start
    # dates were not fitted to this statement.
    for key in ("cluj_napoca", "turda", "targu_mures", "brasov"):
        start = doy_of(cool(key, "sugar_beet")["sowing"]["start"])
        assert doy_of("03-21") <= start <= doy_of("04-01"), key
    for key in ("iasi", "suceava"):  # a few days later than the stated decade
        assert doy_of("04-02") <= doy_of(cool(key, "sugar_beet")["sowing"]["start"]) <= doy_of("04-10"), key
    assert cool("fundulea", "sugar_beet")["sowing"]["start"] == "03-20"


def test_recorded_cool_season_windows_by_region():
    # Software regression of the model output (2026-11-21), not a validated calendar.
    expected = {
        ("cluj_napoca", "pea"): ("03-13", "04-17", "06-23", "07-13"),
        ("cluj_napoca", "spring_barley"): ("03-13", "04-17", "07-05", "07-30"),
        ("cluj_napoca", "sugar_beet"): ("04-01", "05-07", "09-20", "10-25"),
        ("cluj_napoca", "potato"): ("03-29", "05-10", "08-17", "10-16"),
        ("iasi", "oats"): ("03-15", "04-19", "07-10", "07-30"),
        ("suceava", "spring_barley"): ("03-20", "04-24", "07-09", "08-03"),
        ("brasov", "potato"): ("04-03", "05-15", "08-26", "10-25"),
        ("vatra_dornei", "oats"): ("04-05", "05-10", "08-13", "09-02"),
        ("vatra_dornei", "potato"): ("04-20", "06-01", "10-01", "11-30"),
    }
    for (key, crop_id), (sow_start, sow_latest, h_start, h_end) in expected.items():
        found = cool(key, crop_id)
        assert (found["sowing"]["start"], found["sowing"]["latest"]) == (sow_start, sow_latest), (key, crop_id)
        assert (found["harvest"]["start"], found["harvest"]["end"]) == (h_start, h_end), (key, crop_id)


# Cool-season crops flagged at the 17 test locations (model output, 2026-11-21). No crop is
# excluded; at Vatra Dornei sugar beet (171 days < 180) and potato (harvest window past the
# usual first autumn frost) get warnings.
COOL_WARNED = {"vatra_dornei": {"sugar_beet", "potato"}}


def test_cool_season_flags_at_the_test_locations():
    for key in _points():
        rules = adapted(key)
        assert not {c["id"] for c in rules["crops"] if c["id"] in COOL and c.get("climate_unsuitable")}, key
        warned = {c["id"] for c in rules["crops"] if c["id"] in COOL and c.get("climate_warning")}
        flagged = {c["id"] for c in rules["crops"] if c["id"] in COOL and c.get("maturity_unestablished")}
        assert warned == flagged == COOL_WARNED.get(key, set()), key
    beet = cool("vatra_dornei", "sugar_beet")
    assert beet["regional_calendar"]["vegetation_days"] == 171
    assert "180-day minimum vegetation period" in beet["climate_warning"]
    assert beet["maturity_unestablished"] == {
        "maturity_before_autumn_frost_share": None, "years": 21, "vegetation_days": 171, "minimum_vegetation_days": 180
    }


# ---------------------------------------------------------------- potato harvest window (review 2026-11-21)
#
# Regression for the review finding: at Vatra Dornei the potato harvest window ran from 1 October
# to 30 November. Cause: maturity (window start) is anchored by thermal time (+61 days) and the
# window keeps its 60-day southern length, so the end moves with it; the evaluator replays the
# season up to the window midpoint (31 October), past the median first autumn frost (10 October)
# that kills potato foliage. Maturity share 13/21 at a 2 °C base (6/21 at 4 °C). Correction:
# dates are not cut (no sourced cut-off); the crop is warned and its season is not established.


def test_potato_harvest_window_past_the_autumn_frost_is_flagged_not_cut():
    found = cool("vatra_dornei", "potato")
    evidence = found["regional_calendar"]
    assert found["harvest"]["start"] == "10-01" and found["harvest"]["end"] == "11-30"  # dates kept, not truncated
    assert evidence["maturity_before_autumn_frost_share"] == 0.619 and evidence["shift_days"]["harvest_start"] == 61
    assert evidence["harvest_window_beyond_autumn_frost"] is True
    assert evidence["median_first_autumn_frost"] == "10-10"
    assert "climate_unsuitable" not in found
    assert "a realistic harvest window and a complete season are not established" in found["climate_warning"]
    assert found["maturity_unestablished"]["harvest_window_beyond_autumn_frost"] == {
        "harvest_window": ["10-01", "11-30"], "median_first_autumn_frost": "10-10"
    }


def test_harvest_window_frost_check_flags_only_vatra_dornei_potato():
    for key in _points():
        for crop_id in THERMAL:
            evidence = cool(key, crop_id)["regional_calendar"]
            flagged = evidence["harvest_window_beyond_autumn_frost"]
            assert flagged == (key == "vatra_dornei" and crop_id == "potato"), (key, crop_id)
    # Not a knife-edge elsewhere: Brașov's potato window midpoint is about a month before its frost.
    brasov = cool("brasov", "potato")
    midpoint = (doy_of(brasov["harvest"]["start"]) + doy_of(brasov["harvest"]["end"])) / 2
    assert doy_of(brasov["regional_calendar"]["median_first_autumn_frost"]) - midpoint >= 30
    # Sugar beet (campaign) and the warm-season group do not use this check.
    assert cool("vatra_dornei", "sugar_beet")["regional_calendar"]["harvest_window_beyond_autumn_frost"] is False
    for key in _points():
        for c in adapted(key)["crops"]:
            if c.get("regional_calendar", {}).get("method") != COOL_METHOD:
                assert "harvest_window_beyond_autumn_frost" not in c.get("regional_calendar", {}), (key, c["id"])
                assert "harvest_window_beyond_autumn_frost" not in (c.get("maturity_unestablished") or {}), (key, c["id"])


def test_potato_rotation_at_vatra_dornei_reports_unknown_climate_and_productivity():
    env, rules = env_with_location("vatra_dornei"), adapted("vatra_dornei")
    request = make_request(location("vatra_dornei"))
    outcome = evaluate(["potato", "spring_barley", "pea"], request, env, rules)
    assert outcome["feasibility"] == "feasible"
    assert outcome["criteria"]["climate"]["score"] is None and outcome["criteria"]["productivity"]["score"] is None
    assert outcome["criteria"]["water"]["score"] is not None and outcome["criteria"]["soil"]["score"] is not None
    assert any(
        g.startswith("Potato: a realistic harvest window is not established") and "10-01 to 11-30" in g and "10-10" in g
        for g in outcome["data_gaps"]
    )
    assert any(w["message"].startswith("Potato: the variety assumed") and w["severity"] == "medium" for w in outcome["warnings"])
    screen = assess_crops({**request, "assessment_crops": ["potato"]}, env, rules, evaluate)
    assert screen["selected"][0]["status"] == "uncertain"
    # Potato elsewhere keeps all criteria.
    other = evaluate(["potato", "spring_barley", "pea"], make_request(location("brasov")), env_with_location("brasov"), adapted("brasov"))
    assert all(other["criteria"][n]["score"] is not None for n in ("water", "soil", "climate", "productivity"))


def test_pea_and_spring_cereals_mature_long_before_the_autumn_frost_on_farmland():
    for key in _points():
        for crop_id in ("pea", "oats", "spring_barley"):
            assert cool(key, crop_id)["regional_calendar"]["maturity_before_autumn_frost_share"] == 1.0, (key, crop_id)


# ---------------------------------------------------------------- late frost, cold, missing data, transitional


def test_late_spring_frost_delays_sowing_by_each_crops_own_threshold():
    env = env_with_location("fundulea")
    for row in env["daily"]:
        if row["date"][5:] == "04-10":
            row["tmin"] = -5.0  # a −5 °C frost on 10 April every year
    rules = apply_regional_calendars(load_rules(location("fundulea")), env, agroclimate_profile(env, location("fundulea")))
    parts = {c: crop(rules, c)["regional_calendar"]["sowing_shift_components"] for c in COOL}
    shifts = {c: crop(rules, c)["regional_calendar"]["shift_days"]["sowing_start"] for c in COOL}
    # Pea seedlings tolerate −6 °C in the rules and oats have no rule: not moved.
    assert shifts["pea"] == 0 and parts["pea"]["late_frost"] == 0
    assert shifts["oats"] == 0 and parts["oats"]["late_frost"] is None
    for crop_id in ("spring_barley", "sugar_beet", "potato"):  # thresholds −4, −3, −2 °C
        assert shifts[crop_id] == parts[crop_id]["late_frost"] > 10 and parts[crop_id]["warming"] == 0, crop_id
    assert crop(rules, "sugar_beet")["harvest"] == SOUTH["sugar_beet"]["harvest"]


def test_insufficient_thermal_time_excludes_or_warns_with_reasons():
    env = cold_environment()  # Vatra Dornei 7 °C colder
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    for crop_id in ("oats", "spring_barley", "potato"):
        reason = crop(rules, crop_id).get("climate_unsuitable")
        assert reason and "would not have reached maturity before the first autumn frost in any" in reason, crop_id
    pea = crop(rules, "pea")
    assert "climate_unsuitable" not in pea and "earlier-maturing variety would be needed" in pea["climate_warning"]
    beet = crop(rules, "sugar_beet")
    assert "climate_unsuitable" not in beet and beet["regional_calendar"]["vegetation_days"] < 180
    # Unplaceable maturity keeps the previous (cool band) calendar, never a mixed one.
    legacy = crop(current_rules("vatra_dornei"), "potato")
    assert crop(rules, "potato")["sowing"] == legacy["sowing"] and crop(rules, "potato")["harvest"] == legacy["harvest"]
    assert len(rules["crops"]) == 15


def test_missing_field_elevation_never_excludes_a_cool_season_crop():
    env = cold_environment()
    del env["static"]["point_elevation_m"]
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    for crop_id in COOL:
        found = crop(rules, crop_id)
        assert "climate_unsuitable" not in found, crop_id
        assert found.get("maturity_unestablished"), crop_id
    potato = crop(rules, "potato")
    assert "warning, not an exclusion" in potato["climate_warning"]
    assert potato["regional_calendar"]["exclusion_withheld"] == "field elevation unknown"
    assert any("field elevation is unknown" in gap for gap in rules["data_gaps"])


def test_unclassified_location_restores_southern_cool_season_calendars():
    rules = apply_regional_calendars(current_rules("brasov"), env_with_location("brasov"), {"status": "unclassified"})
    for crop_id in COOL:
        assert crop(rules, crop_id)["sowing"] == SOUTH[crop_id]["sowing"], crop_id
        assert crop(rules, crop_id)["harvest"] == SOUTH[crop_id]["harvest"], crop_id
    assert any("potato" in gap and "Too little usable weather" in gap for gap in rules["data_gaps"])


def test_elevation_uncertainty_and_transitional_locations_are_disclosed():
    found = cool("brasov", "potato")["regional_calendar"]
    low, high = found["shift_range_days"]["harvest_start"]
    assert low <= found["shift_days"]["harvest_start"] <= high and high - low >= 10  # basin ~480 m below its cell
    assert any("near an agroclimatic boundary" in gap for gap in adapted("oradea")["data_gaps"])
    assert cool("oradea", "sugar_beet")["regional_calendar"]["shift_days"]["sowing_start"] == 3  # late frost


# ---------------------------------------------------------------- integration


def test_vegetation_warning_makes_climate_and_productivity_unknown_not_infeasible():
    env, rules = env_with_location("vatra_dornei"), adapted("vatra_dornei")
    request = make_request(location("vatra_dornei"))
    outcome = evaluate(["sugar_beet", "spring_barley", "pea"], request, env, rules)
    assert outcome["feasibility"] == "feasible"
    assert outcome["criteria"]["climate"]["score"] is None and outcome["criteria"]["productivity"]["score"] is None
    assert "a complete season of sugar beet is not established" in outcome["criteria"]["productivity"]["summary"]
    assert outcome["criteria"]["water"]["score"] is not None
    assert all(row["scores"]["productivity"] is None for row in outcome["replay"])
    assert any(g.startswith("Sugar beet: a complete season is not established") and "171 days" in g for g in outcome["data_gaps"])
    warning = next(w for w in outcome["warnings"] if w["message"].startswith("Sugar beet: from the middle"))
    assert warning["severity"] == "medium"
    other = evaluate(["oats", "spring_barley", "pea"], request, env, rules)
    assert all(other["criteria"][n]["score"] is not None for n in ("water", "soil", "climate", "productivity"))
    screen = assess_crops({**request, "assessment_crops": ["sugar_beet"]}, env, rules, evaluate)
    assert screen["selected"][0]["status"] == "uncertain"


def test_unsuitable_cool_season_crop_is_infeasible_and_not_recommended():
    env = cold_environment()
    rules = apply_regional_calendars(current_rules("vatra_dornei"), env, agroclimate_profile(env, location("vatra_dornei")))
    request = make_request(location("vatra_dornei"))
    outcome = evaluate(["oats", "pea", "winter_rye"], request, env, rules)
    assert outcome["feasibility"] == "infeasible"
    assert any("Oats is climatically unsuitable" in v for v in outcome["violations"])
    screen = assess_crops({**request, "assessment_crops": ["potato"]}, env, rules, evaluate)
    assert screen["selected"][0]["status"] == "not_recommended"


@pytest.mark.parametrize(
    "priorities",
    [{"water": 1, "soil": 1, "climate": 1, "productivity": 1}, {"water": 1, "soil": 0, "climate": 0, "productivity": 1}],
)
def test_warned_sugar_beet_and_potato_do_not_lead_default_plans_at_vatra_dornei(priorities):
    key = "vatra_dornei"
    request = make_request(location(key))
    request["priorities"] = priorities
    result = pipeline.computed_result(request, "r", env_with_location(key), copy.deepcopy(adapted(key)), evaluate)
    assert result["status"] == "complete" and len(result["plans"]) == 3
    for plan in result["plans"]:
        assert not {"sugar_beet", "potato"} & {s["crop_id"] for s in plan["steps"]}, plan["steps"]


def test_southern_recommendations_are_unchanged_by_the_cool_season_group():
    key = "baragan_fixture"
    request = make_request(location(key))
    env = env_with_location(key)
    group3 = copy.deepcopy(adapted(key))
    legacy = {c["id"]: c for c in load_rules(location(key))["crops"]}
    group3["crops"] = [copy.deepcopy(legacy[c["id"]]) if c["id"] in COOL else c for c in group3["crops"]]
    before = pipeline.computed_result(request, "r", env, group3, evaluate)
    after = pipeline.computed_result(request, "r", env, copy.deepcopy(adapted(key)), evaluate)
    assert [[s["crop_id"] for s in p["steps"]] for p in before["plans"]] == [[s["crop_id"] for s in p["steps"]] for p in after["plans"]]
    for old, new in zip(before["plans"], after["plans"]):
        assert old["scores"] == new["scores"] and old["confidence"] == new["confidence"]
        assert old.get("economics") == new.get("economics")


def test_computed_mode_uses_adapted_pea_end_to_end(monkeypatch):
    env = env_with_location("cluj_napoca")
    env.update({"data_gaps": [], "assumptions": [], "monthly_climate": []})
    monkeypatch.setenv("ENGINE_MODE", "computed")
    monkeypatch.setattr(pipeline, "build_environment", lambda request: copy.deepcopy(env))
    request = make_request(location("cluj_napoca"))
    request["history"] = [{"crop_id": "maize", "harvest_year": 2026, "source": "typed"}]
    request["preferred_crop"] = "pea"
    result = pipeline._recommend_mode(request, "req-pea")
    steps = [s for p in result["plans"] for s in p["steps"] if s["crop_id"] == "pea"]
    assert steps and all(s["harvest_window"]["start"][5:] == "06-23" for s in steps)
    assert any("early-spring warming and late frosts" in a and "except sugar beet" in a for a in result["assumptions"])
    assert {p["confidence"] for p in result["plans"]} == {"low"}  # confidence unchanged in M3
