import re

import psycopg
import pytest

from fhir_prototype.patient import create_patient, find_patient_num


@pytest.fixture
def db(connection):
    # Test rows are inserted inside this transaction and rolled back afterwards, so the test DWH stays clean.
    with connection.transaction(force_rollback=True):
        yield connection


def _insert_mapping(conn, patient_ide, patient_num, patient_ide_source="TEST"):
    conn.execute(
        "INSERT INTO patient_mapping (patient_ide, patient_ide_source, patient_num, project_id) VALUES (%s, %s, %s, %s)",
        (patient_ide, patient_ide_source, patient_num, "TEST"),
    )


def test_find_patient_num_returns_existing_patient(db):
    _insert_mapping(db, "test-patient-1", 4711)
    assert find_patient_num(db, "test-patient-1") == 4711


def test_find_patient_num_returns_none_for_unknown_patient(db):
    _insert_mapping(db, "test-patient-1", 4711)
    assert find_patient_num(db, "test-patient-2") is None


def test_find_patient_num_rejects_duplicate_mapping(db):
    # The primary key includes patient_ide_source, so one patient_ide can map to several patients.
    # Inserted in reverse order, so the message must sort the numbers.
    _insert_mapping(db, "test-patient-1", 4712, patient_ide_source="SOURCE-A")
    _insert_mapping(db, "test-patient-1", 4711, patient_ide_source="SOURCE-B")
    message = "patient_ide 'test-patient-1' has more than one patient_num in patient_mapping: [4711, 4712]"
    with pytest.raises(ValueError, match=re.escape(message)):
        find_patient_num(db, "test-patient-1")


def test_find_patient_num_accepts_same_patient_from_several_sources(db):
    _insert_mapping(db, "test-patient-1", 4711, patient_ide_source="SOURCE-A")
    _insert_mapping(db, "test-patient-1", 4711, patient_ide_source="SOURCE-B")
    assert find_patient_num(db, "test-patient-1") == 4711


def test_create_patient_inserts_mapping(db):
    # Above any patient_num in the test DWH, so the next number is known.
    _insert_mapping(db, "other-patient", 900000)
    assert create_patient(db, "test-patient-1") == 900001
    mapping = db.execute(
        "SELECT patient_ide_source, patient_num, project_id FROM patient_mapping WHERE patient_ide = %s",
        ("test-patient-1",),
    ).fetchall()
    # patient_ide_source as in the CDA import of the DWH, project_id of the RAPID project.
    assert mapping == [("HIVE", 900001, "RAPID")]


def test_create_patient_does_not_write_patient_dimension(db):
    # See decisions.md: the patient data goes into observation_fact.
    patient_num = create_patient(db, "test-patient-1")
    assert db.execute("SELECT COUNT(*) FROM patient_dimension WHERE patient_num = %s", (patient_num,)).fetchone() == (
        0,
    )


def test_create_patient_twice_gives_different_patient_num(db):
    _insert_mapping(db, "other-patient", 900000)
    assert create_patient(db, "test-patient-1") == 900001
    assert create_patient(db, "test-patient-2") == 900002


def test_find_patient_num_finds_created_patient(db):
    patient_num = create_patient(db, "test-patient-1")
    assert find_patient_num(db, "test-patient-1") == patient_num


def test_create_patient_rejects_existing_patient(db):
    # The caller looks the patient up with find_patient_num first; a second row would violate the primary key.
    create_patient(db, "test-patient-1")
    with pytest.raises(psycopg.errors.UniqueViolation):
        create_patient(db, "test-patient-1")
