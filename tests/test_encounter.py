import re

import pytest

from fhir_prototype.encounter import find_encounter_num


def _insert_mapping(conn, encounter_ide, encounter_num, encounter_ide_source="TEST"):
    conn.execute(
        "INSERT INTO encounter_mapping"
        " (encounter_ide, encounter_ide_source, project_id, encounter_num, patient_ide, patient_ide_source)"
        " VALUES (%s, %s, %s, %s, %s, %s)",
        (encounter_ide, encounter_ide_source, "TEST", encounter_num, "test-patient-1", "TEST"),
    )


def test_find_encounter_num_returns_existing_encounter(db):
    _insert_mapping(db, "test-encounter-1", 4711)
    assert find_encounter_num(db, "test-encounter-1") == 4711


def test_find_encounter_num_returns_none_for_unknown_encounter(db):
    _insert_mapping(db, "test-encounter-1", 4711)
    assert find_encounter_num(db, "test-encounter-2") is None


def test_find_encounter_num_rejects_duplicate_mapping(db):
    # The primary key includes encounter_ide_source, so one encounter_ide can map to several encounters.
    # Inserted in reverse order, so the message must sort the numbers.
    _insert_mapping(db, "test-encounter-1", 4712, encounter_ide_source="SOURCE-A")
    _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-B")
    message = "encounter_ide 'test-encounter-1' has more than one encounter_num in encounter_mapping: [4711, 4712]"
    with pytest.raises(ValueError, match=re.escape(message)):
        find_encounter_num(db, "test-encounter-1")


def test_find_encounter_num_accepts_same_encounter_from_several_sources(db):
    _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-A")
    _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-B")
    assert find_encounter_num(db, "test-encounter-1") == 4711
