"""The offline validation runner (Milestone 4B): reproducibility and comparison rules.

These tests check that the runner is deterministic, offline, keeps evidence categories apart
and never substitutes locations. They do not test, and say nothing about, agronomic accuracy;
the comparison outcomes themselves are not asserted.
"""

import socket
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import validate_reference as runner  # noqa: E402


@pytest.fixture(scope="module")
def results(request):
    original = socket.socket.connect

    def refuse(*args, **kwargs):
        raise AssertionError("the validation runner must not use the network")

    socket.socket.connect = refuse
    try:
        return runner.run()
    finally:
        socket.socket.connect = original


def test_committed_results_are_reproduced_exactly(results):
    assert runner.RESULTS.read_text(encoding="utf-8") == runner.dumps(results)


def test_every_record_is_processed_once_with_its_independence_role(results):
    records = runner.load_dataset()["records"]
    assert [r["record_id"] for r in results["results"]] == [r["id"] for r in records]
    for record, result in zip(records, results["results"]):
        independent = record["independence"]["status"] == "independent"
        assert result["role"] == ("independent_validation" if independent else "consistency_check")


def test_counts_keep_independent_and_consistency_records_apart(results):
    counts = results["counts"]
    for role in ("independent_validation", "consistency_check"):
        subset = [r for r in results["results"] if r["role"] == role]
        assert counts[role]["records"] == len(subset)
        assert counts[role]["comparable"] + counts[role]["not_comparable"] == len(subset)
    assert counts["records"] == len(results["results"])


def test_date_summary_uses_only_independent_records_and_never_pools_kinds(results):
    total = sum(
        len(p.get("comparisons", []))
        for r in results["results"] if r["role"] == "independent_validation" and r["comparable"]
        for p in r["points"]
    )
    summary = results["independent_date_comparisons_by_kind"]
    assert sum(row["comparisons"] for row in summary.values()) == total
    assert all(":" in key for key in summary)  # evidence kind : model window
    assert not any(key in results for key in ("accuracy", "score", "agreement_rate"))


def test_non_comparable_records_say_why(results):
    for result in results["results"]:
        if not result["comparable"]:
            assert result.get("reason"), result["record_id"]


def test_records_without_a_model_point_are_never_substituted(results):
    records = {r["id"]: r for r in runner.load_dataset()["records"]}
    for result in results["results"]:
        if not records[result["record_id"]]["nearest_model_points"]:
            assert not result["comparable"] and "points" not in result, result["record_id"]
        for point in result.get("points", []):
            assert point["point"] in records[result["record_id"]]["nearest_model_points"]
            assert point["site_match"]


def test_every_comparison_reports_the_southern_baseline_and_its_basis(results):
    for result in results["results"]:
        for point in result.get("points", []):
            for c in point.get("comparisons", []):
                assert {"model", "southern", "model_window", "southern_window", "basis"} <= c.keys()
                assert c["basis"].split(":")[0] in {"contextual", "climatological"}


def test_phenology_and_region_level_records_are_not_compared(results):
    by_id = {r["record_id"]: r for r in results["results"]}
    assert not by_id["soybean-turda-flowering-2021"]["comparable"]
    assert not by_id["sunflower-seed-production-recommended-sowing"]["comparable"]
    assert not by_id["sugar-beet-borcean-decade-rule"]["comparable"]


def test_single_date_against_a_window():
    assert runner.date_vs_window("04-20", "04-15", "05-20") == {"inside": True, "days_outside": 0, "direction": "inside"}
    assert runner.date_vs_window("04-06", "04-15", "05-20")["days_outside"] == -9
    assert runner.date_vs_window("04-06", "04-15", "05-20")["direction"] == "model_later"
    assert runner.date_vs_window("05-25", "04-15", "05-20") == {"inside": False, "days_outside": 5, "direction": "model_earlier"}


def test_range_against_a_window():
    inside = runner.range_vs_window("03-21", "03-31", "03-08", "04-12")
    assert inside["overlap_days"] == 11 and inside["range_inside_window"] and inside["days_outside"] == 0
    partial = runner.range_vs_window("05-01", "05-15", "05-10", "06-01")
    assert partial["overlap_days"] == 6 and not partial["range_inside_window"]
    apart = runner.range_vs_window("03-01", "03-10", "03-20", "04-01")
    assert apart["overlap_days"] == 0 and apart["days_outside"] == -10 and apart["direction"] == "model_later"


def test_text_only_dates_are_reported_not_converted():
    record = {
        "evidence_kind": "trial_sowing_dates",
        "value": {"events": [{"season": "2022-2023", "approximate": "around mid-October"}]},
    }
    found, skipped = runner.observations(record)
    assert found == [] and "not converted" in skipped[0]
