import re
from datetime import date, datetime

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


def _insert_dimension(conn, patient_num):
    conn.execute("INSERT INTO patient_dimension (patient_num) VALUES (%s)", (patient_num,))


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


def test_create_patient_inserts_mapping_and_dimension(db):
    # Above any patient_num in the test DWH, so the next number is known.
    _insert_dimension(db, 900000)
    assert create_patient(db, "test-patient-1") == 900001
    mapping = db.execute(
        "SELECT patient_ide_source, patient_num, project_id FROM patient_mapping WHERE patient_ide = %s",
        ("test-patient-1",),
    ).fetchall()
    # The same patient_ide_source and project_id as the CDA import of the DWH.
    assert mapping == [("HIVE", 900001, "AKTIN")]
    assert db.execute("SELECT patient_num FROM patient_dimension WHERE patient_num = %s", (900001,)).fetchall() == [
        (900001,)
    ]


def test_create_patient_twice_gives_different_patient_num(db):
    _insert_dimension(db, 900000)
    assert create_patient(db, "test-patient-1") == 900001
    assert create_patient(db, "test-patient-2") == 900002


def test_find_patient_num_finds_created_patient(db):
    patient_num = create_patient(db, "test-patient-1")
    assert find_patient_num(db, "test-patient-1") == patient_num


def test_create_patient_creates_nothing_if_mapping_fails(db):
    _insert_dimension(db, 900000)
    create_patient(db, "test-patient-1")
    # The second patient_mapping row violates the primary key, so its patient_dimension row must be rolled back too.
    with pytest.raises(psycopg.errors.UniqueViolation):
        create_patient(db, "test-patient-1")
    assert db.execute("SELECT MAX(patient_num) FROM patient_dimension").fetchone() == (900001,)


def test_create_patient_stores_birth_date_and_sex(db):
    patient_num = create_patient(db, "test-patient-1", gender="female", birth_date=date(2001, 7, 2))
    assert db.execute(
        "SELECT birth_date, sex_cd FROM patient_dimension WHERE patient_num = %s", (patient_num,)
    ).fetchall() == [(datetime(2001, 7, 2), "F")]


@pytest.mark.parametrize(
    ("gender", "sex_cd"),
    [("male", "M"), ("female", "F"), ("other", "X"), ("unknown", None), (None, None)],
)
def test_create_patient_maps_fhir_gender_to_sex_cd(db, gender, sex_cd):
    patient_num = create_patient(db, "test-patient-1", gender=gender)
    assert db.execute("SELECT sex_cd FROM patient_dimension WHERE patient_num = %s", (patient_num,)).fetchone() == (
        sex_cd,
    )


@pytest.mark.parametrize("gender", ["Male", "divers"])
def test_create_patient_rejects_unknown_gender(db, gender):
    with pytest.raises(ValueError, match=re.escape(f"unknown FHIR gender {gender!r}")):
        create_patient(db, "test-patient-1", gender=gender)
    assert find_patient_num(db, "test-patient-1") is None
