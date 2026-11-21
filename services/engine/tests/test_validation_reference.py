"""Integrity checks for the independent agronomic reference dataset (Milestone 4A).

These tests check the dataset's structure and provenance rules only. They do not compare
anything with CropPilot outputs and say nothing about agronomic accuracy.
"""

import gzip
import json
import re
from pathlib import Path

import pytest

ENGINE = Path(__file__).resolve().parents[1]
DATASET = ENGINE / "validation" / "agronomic_reference_ro.json"
RULES = ENGINE / "fieldshift" / "evaluator" / "rules"
POINTS = Path(__file__).parent / "fixtures" / "agroclimate_points.json.gz"

DATE = re.compile(r"^(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$")
OBSERVED_KINDS = {"trial_sowing_dates", "trial_best_sowing", "trial_harvest_dates", "trial_phenology", "observed_cultivation"}
KINDS = OBSERVED_KINDS | {"recommended_window"}
STATUSES = {"independent", "partially_independent", "not_independent"}
PRECISIONS = {"station", "locality", "county", "region", "national"}
REQUIRED = {
    "id", "crop", "region", "place", "nearest_model_points", "evidence_kind", "nature", "value",
    "years", "variety", "source_id", "locator", "independence", "comparable_output", "caveats",
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def data() -> dict:
    return _load(DATASET)


@pytest.fixture(scope="module")
def records(data) -> list:
    return data["records"]


def _crop_ids() -> set:
    return {crop["id"] for crop in _load(RULES / "ro_south.json")["crops"]}


def _calibration_source_ids() -> set:
    ids = set()
    for name in ("regional_calendars.json", "agroclimate.json", "ro_south.json"):
        ids |= {source["id"] for source in _load(RULES / name).get("sources", [])}
    return ids


def _dates(value):
    """Every MM-DD string inside a record value (keys and free text excluded)."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key not in {"text", "finding", "approximate", "phenology", "season"}:
                yield from _dates(item)
    elif isinstance(value, list):
        for item in value:
            yield from _dates(item)
    elif isinstance(value, str) and re.match(r"^\d\d-\d\d", value):
        for part in value.split(".."):
            yield part


def test_every_record_has_the_required_fields_and_a_unique_id(records):
    assert records
    for record in records:
        assert REQUIRED <= record.keys(), record.get("id")
    ids = [record["id"] for record in records]
    assert len(ids) == len(set(ids))


def test_crops_regions_and_sources_resolve(data, records):
    crops, sources = _crop_ids(), {source["id"]: source for source in data["sources"]}
    for record in records:
        assert record["crop"] in crops, record["id"]
        assert record["region"] in data["regions"], record["id"]
        assert record["source_id"] in sources, record["id"]
    for source in sources.values():
        assert source.get("url") or source.get("doi"), source["id"]
        assert source["citation"] and source["access"], source["id"]


def test_every_source_is_cited_by_a_record(data, records):
    assert {source["id"] for source in data["sources"]} == {record["source_id"] for record in records}


def test_dates_are_valid_month_day_strings(records):
    for record in records:
        found = list(_dates(record["value"]))
        if record["evidence_kind"] != "observed_cultivation":
            assert found, record["id"]
        for date in found:
            assert DATE.match(date), (record["id"], date)


def test_ranges_are_ordered(records):
    def ranges(value):
        if isinstance(value, dict):
            if "start" in value and "end" in value:
                yield value["start"], value["end"]
            for item in value.values():
                yield from ranges(item)
        elif isinstance(value, list):
            for item in value:
                yield from ranges(item)

    for record in records:
        for start, end in ranges(record["value"]):
            assert start <= end, record["id"]


def test_observations_and_advice_are_never_mixed(records):
    for record in records:
        assert record["evidence_kind"] in KINDS, record["id"]
        if record["evidence_kind"] == "recommended_window":
            assert record["nature"] == "advisory", record["id"]
        else:
            assert record["nature"] == "observational", record["id"]
            assert record["years"], record["id"]


def test_calibration_sources_are_never_marked_independent(records):
    calibration = _calibration_source_ids()
    for record in records:
        status = record["independence"]["status"]
        assert status in STATUSES, record["id"]
        assert record["independence"]["reason"], record["id"]
        if record["source_id"] in calibration:
            assert status == "not_independent", record["id"]


def test_non_independent_records_are_limited_to_consistency_checks(records):
    for record in records:
        if record["independence"]["status"] == "not_independent":
            assert record["comparable_output"] == "consistency check only", record["id"]


def test_places_are_described_without_invented_precision(data, records):
    points = {point["key"] for point in json.loads(gzip.decompress(POINTS.read_bytes()))["points"]}
    for key, region in data["regions"].items():
        assert set(region["model_points"]) <= points, key
    for record in records:
        place = record["place"]
        assert place["precision"] in PRECISIONS, record["id"]
        assert set(record["nearest_model_points"]) <= points, record["id"]
        if place["latitude"] is not None:
            assert 43.6 <= place["latitude"] <= 48.3 and 20.2 <= place["longitude"] <= 29.8, record["id"]
        if place["precision"] in {"region", "national"}:
            assert place["latitude"] is None and not record["nearest_model_points"], record["id"]


def test_every_crop_is_either_independently_covered_or_listed_as_a_gap(data, records):
    covered = {
        record["crop"]
        for record in records
        if record["independence"]["status"] == "independent" and record["evidence_kind"] != "observed_cultivation"
    }
    gaps = {gap["crop"] for gap in data["gaps"]}
    for crop in _crop_ids():
        assert crop in covered or crop in gaps, crop
    assert any(gap["crop"] == "all" for gap in data["gaps"])


def test_the_dataset_does_not_claim_to_be_a_validation_result(data):
    assert "not a validation result" in data["status"].lower()
