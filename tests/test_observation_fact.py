from datetime import UTC, datetime

import pandas as pd

from fhir_prototype.facts import FACT_COLUMNS
from fhir_prototype.observation_fact import OBSERVATION_FACT_COLUMNS, to_observation_facts

IMPORT_TIME = datetime(2024, 6, 10, 12, 0, tzinfo=UTC)


def _fact(**values):
    fact = {
        "resource_type": "Observation",
        "resource_id": "obs-1",
        "patient_id": "pat-1",
        "encounter_id": "enc-1",
        "concept_cd": "SNOMED:1345050000",
        "modifier_cd": "@",
        "start_date": "2024-06-03T13:30:00Z",
        "end_date": None,
        "valtype_cd": "N",
        "tval_char": None,
        "nval_num": -4.0,
        "units_cd": None,
    }
    return fact | values


def _rows(*facts, encounter_start="2024-06-01T08:00:00Z"):
    # Same column types as build_facts and parse_dates give: dates are UTC.
    frame = pd.DataFrame(list(facts), columns=FACT_COLUMNS)
    frame["start_date"] = pd.to_datetime(frame["start_date"], utc=True)
    frame["end_date"] = pd.to_datetime(frame["end_date"], utc=True)
    encounters = pd.DataFrame({"encounter_id": ["enc-1"], "start": pd.to_datetime([encounter_start], utc=True)})
    return to_observation_facts(frame, encounters, {"pat-1": 4711}, {"enc-1": 815}, IMPORT_TIME)


def test_to_observation_facts_has_the_columns_of_observation_fact():
    assert list(_rows(_fact()).columns) == OBSERVATION_FACT_COLUMNS


def test_to_observation_facts_sets_patient_and_encounter_num():
    row = _rows(_fact()).iloc[0]
    assert (row["patient_num"], row["encounter_num"]) == (4711, 815)


def test_to_observation_facts_keeps_the_values_of_the_fact():
    row = _rows(_fact(modifier_cd="@", valtype_cd="N", nval_num=7.5, units_cd="mm[Hg]")).iloc[0]
    assert (row["concept_cd"], row["modifier_cd"], row["valtype_cd"], row["nval_num"], row["units_cd"]) == (
        "SNOMED:1345050000",
        "@",
        "N",
        7.5,
        "mm[Hg]",
    )


def test_to_observation_facts_uses_fixed_provider_id():
    # One value for all facts of this import, so that #21 can find them again.
    assert _rows(_fact()).iloc[0]["provider_id"] == "@"


def test_to_observation_facts_uses_one_sourcesystem_cd_for_all_facts():
    rows = _rows(_fact(resource_id="obs-1"), _fact(resource_id="obs-2", start_date="2024-06-03T14:30:00Z"))
    # One fixed code, so that a reimport (#21) finds all facts of this import for an encounter.
    assert list(rows["sourcesystem_cd"]) == ["FHIR", "FHIR"]


def test_to_observation_facts_converts_dates_to_local_time_without_zone():
    # The columns are timestamp without time zone. Summer time is UTC+2, winter time UTC+1.
    rows = _rows(
        _fact(start_date="2024-06-03T13:30:00Z", end_date="2024-06-03T14:00:00Z"),
        _fact(resource_id="obs-2", start_date="2024-01-15T08:00:00Z"),
    )
    assert list(rows["start_date"]) == [pd.Timestamp("2024-06-03 15:30"), pd.Timestamp("2024-01-15 09:00")]
    assert rows["end_date"].iloc[0] == pd.Timestamp("2024-06-03 16:00")
    assert pd.isna(rows["end_date"].iloc[1])


def test_to_observation_facts_sets_import_dates_to_import_time():
    row = _rows(_fact()).iloc[0]
    local = pd.Timestamp("2024-06-10 14:00")
    assert (row["import_date"], row["update_date"], row["download_date"]) == (local, local, local)


def test_to_observation_facts_uses_encounter_start_without_start_date():
    # As in the P21 script: start_date is required, the start of the encounter takes its place.
    row = _rows(_fact(start_date=None), encounter_start="2024-06-01T08:00:00Z").iloc[0]
    assert row["start_date"] == pd.Timestamp("2024-06-01 10:00")


def test_to_observation_facts_counts_instance_num_of_facts_with_same_key():
    # Two facts with the same concept and start in one encounter would have the same primary key.
    rows = _rows(
        _fact(resource_id="obs-1"),
        _fact(resource_id="obs-2"),
        _fact(resource_id="obs-3", start_date="2024-06-03T17:30:00Z"),
    )
    assert list(rows["instance_num"]) == [1, 2, 1]


def test_to_observation_facts_gives_modifier_the_instance_num_of_its_fact():
    # i2b2 links a modifier row to its fact by instance_num.
    rows = _rows(
        _fact(resource_id="obs-1"),
        _fact(resource_id="obs-2"),
        _fact(resource_id="obs-2", modifier_cd="altCode", valtype_cd="T", tval_char="LOINC:1234-5", nval_num=None),
    )
    assert list(rows["instance_num"]) == [1, 2, 2]


def test_to_observation_facts_counts_instance_num_of_resources_with_same_id_and_other_type():
    # FHIR ids are unique per resource type only, so an Observation and a Procedure may share one.
    rows = _rows(
        _fact(resource_type="Observation", resource_id="x-1", concept_cd="SNOMED:1345050000"),
        _fact(resource_type="Procedure", resource_id="x-1", concept_cd="SNOMED:40617009"),
    )
    assert list(rows["instance_num"]) == [1, 1]
