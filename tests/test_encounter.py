import re

import psycopg
import pytest

from fhir_prototype.i2b2.encounter import create_encounter, find_encounter_num
from fhir_prototype.i2b2.patient import create_patient
from helpers import Connection


def _insert_mapping(conn: Connection, encounter_ide: str, encounter_num: int, encounter_ide_source: str = "TEST") -> None:
  conn.execute(
    "INSERT INTO encounter_mapping"
    " (encounter_ide, encounter_ide_source, project_id, encounter_num, patient_ide, patient_ide_source)"
    " VALUES (%s, %s, %s, %s, %s, %s)",
    (encounter_ide, encounter_ide_source, "TEST", encounter_num, "test-patient-1", "TEST"),
  )


def test_find_encounter_num_returns_existing_encounter(db: Connection) -> None:
  _insert_mapping(db, "test-encounter-1", 4711)
  assert find_encounter_num(db, "test-encounter-1") == 4711


def test_find_encounter_num_returns_none_for_unknown_encounter(db: Connection) -> None:
  _insert_mapping(db, "test-encounter-1", 4711)
  assert find_encounter_num(db, "test-encounter-2") is None


def test_find_encounter_num_rejects_duplicate_mapping(db: Connection) -> None:
  # The primary key includes encounter_ide_source, so one encounter_ide can map to several encounters.
  # Inserted in reverse order, so the message must sort the numbers.
  _insert_mapping(db, "test-encounter-1", 4712, encounter_ide_source="SOURCE-A")
  _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-B")
  message = "encounter_ide 'test-encounter-1' has more than one encounter_num in encounter_mapping: [4711, 4712]"
  with pytest.raises(ValueError, match=re.escape(message)):
    find_encounter_num(db, "test-encounter-1")


def test_find_encounter_num_accepts_same_encounter_from_several_sources(db: Connection) -> None:
  _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-A")
  _insert_mapping(db, "test-encounter-1", 4711, encounter_ide_source="SOURCE-B")
  assert find_encounter_num(db, "test-encounter-1") == 4711


def test_create_encounter_inserts_mapping(db: Connection) -> None:
  # Above any encounter_num in the test DWH, so the next number is known.
  _insert_mapping(db, "other-encounter", 900000)
  assert create_encounter(db, "test-encounter-1", "test-patient-1") == 900001
  mapping = db.execute(
    "SELECT encounter_ide_source, project_id, encounter_num, patient_ide, patient_ide_source FROM encounter_mapping WHERE encounter_ide = %s",
    ("test-encounter-1",),
  ).fetchall()
  # Sources as in the CDA import of the DWH, project_id of the RAPID project, as for the patient.
  assert mapping == [("HIVE", "RAPID", 900001, "test-patient-1", "HIVE")]


def test_create_encounter_links_patient(db: Connection) -> None:
  # encounter_mapping has no patient_num: the DWH joins it to patient_mapping by the patient columns.
  patient_num = create_patient(db, "test-patient-1")
  create_encounter(db, "test-encounter-1", "test-patient-1")
  linked = db.execute(
    "SELECT pm.patient_num FROM encounter_mapping em JOIN patient_mapping pm"
    " ON pm.patient_ide = em.patient_ide AND pm.patient_ide_source = em.patient_ide_source"
    " AND pm.project_id = em.project_id"
    " WHERE em.encounter_ide = %s",
    ("test-encounter-1",),
  ).fetchall()
  assert linked == [(patient_num,)]


def test_create_encounter_does_not_write_visit_dimension(db: Connection) -> None:
  # See decisions.md: the encounter data goes into observation_fact.
  encounter_num = create_encounter(db, "test-encounter-1", "test-patient-1")
  count = db.execute("SELECT COUNT(*) FROM visit_dimension WHERE encounter_num = %s", (encounter_num,)).fetchone()
  assert count == (0,)


def test_create_two_encounters_for_same_patient(db: Connection) -> None:
  # The other encounter belongs to test-patient-1, so the new ones use another patient.
  _insert_mapping(db, "other-encounter", 900000)
  assert create_encounter(db, "test-encounter-1", "test-patient-2") == 900001
  assert create_encounter(db, "test-encounter-2", "test-patient-2") == 900002
  rows = db.execute(
    "SELECT encounter_ide, encounter_num FROM encounter_mapping WHERE patient_ide = %s ORDER BY encounter_num",
    ("test-patient-2",),
  ).fetchall()
  assert rows == [("test-encounter-1", 900001), ("test-encounter-2", 900002)]


def test_find_encounter_num_finds_created_encounter(db: Connection) -> None:
  encounter_num = create_encounter(db, "test-encounter-1", "test-patient-1")
  assert find_encounter_num(db, "test-encounter-1") == encounter_num


def test_create_encounter_rejects_existing_encounter(db: Connection) -> None:
  # The caller looks the encounter up with find_encounter_num first; a second row would violate the primary key.
  create_encounter(db, "test-encounter-1", "test-patient-1")
  with pytest.raises(psycopg.errors.UniqueViolation):
    create_encounter(db, "test-encounter-1", "test-patient-1")
