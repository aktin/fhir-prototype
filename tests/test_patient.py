import pytest

from fhir_prototype.patient import find_patient_num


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
