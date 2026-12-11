import json
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
import psycopg
import pytest

from fhir_prototype.bundle.bundle_index import BundleIndex
from fhir_prototype.bundle.dates import parse_dates
from fhir_prototype.bundle.frames import BundleFrames, bundle_to_frames
from fhir_prototype.i2b2.encounter import find_encounter_num
from fhir_prototype.i2b2.importer import I2b2Importer
from fhir_prototype.i2b2.patient import create_patient, find_patient_num
from fhir_prototype.i2b2.pseudonym import encounter_ide, patient_ide
from fhir_prototype.importer import CsvImporter
from fhir_prototype.mapping.facts import MappingResult, build_facts
from fhir_prototype.mapping.mapping import load_mapping
from fhir_prototype.settings import Settings
from helpers import ENCOUNTER, PATIENT, Connection, make_bundle


def make_result() -> MappingResult:
  return MappingResult(
    facts=pd.DataFrame({"resource_id": ["o1", "o2"], "concept_cd": ["LOINC:8867-4", "LOINC:9279-1"]}),
    unmapped=pd.DataFrame({"resource_id": ["o3"], "concept_cd": [None]}),
  )


def test_csv_importer_writes_four_files_into_bundle_folder(tmp_path: Path) -> None:
  frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

  CsvImporter(tmp_path).write("bundle_1.json", frames, make_result())

  folder = tmp_path / "bundle_1"
  assert len(pd.read_csv(folder / "patients.csv")) == 1
  assert len(pd.read_csv(folder / "encounters.csv")) == 1
  assert len(pd.read_csv(folder / "facts.csv")) == 2
  assert len(pd.read_csv(folder / "unmapped.csv")) == 1


def test_csv_importer_creates_missing_directory(tmp_path: Path) -> None:
  target = tmp_path / "out" / "run1"
  frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

  CsvImporter(target).write("bundle_1.json", frames, make_result())

  assert (target / "bundle_1" / "facts.csv").exists()


def test_csv_importer_does_not_write_index_column(tmp_path: Path) -> None:
  frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

  CsvImporter(tmp_path).write("bundle_1.json", frames, make_result())

  assert list(pd.read_csv(tmp_path / "bundle_1" / "facts.csv").columns) == ["resource_id", "concept_cd"]


def test_csv_importer_keeps_bundles_apart(tmp_path: Path) -> None:
  frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))
  one_fact = MappingResult(
    facts=pd.DataFrame({"resource_id": ["o9"], "concept_cd": ["LOINC:8867-4"]}),
    unmapped=pd.DataFrame({"resource_id": [], "concept_cd": []}),
  )
  importer = CsvImporter(tmp_path)

  importer.write("bundle_1.json", frames, make_result())
  importer.write("bundle_2.json", frames, one_fact)

  assert len(pd.read_csv(tmp_path / "bundle_1" / "facts.csv")) == 2
  assert len(pd.read_csv(tmp_path / "bundle_2" / "facts.csv")) == 1


FIXTURES = Path(__file__).parent / "fixtures"
# Only the pseudonymization settings are used, the connection comes from the db fixture.
SETTINGS = Settings(
  username="",
  password="",
  connection_url="",
  pseudonym_salt="test-salt",
  pseudonym_algorithm="",
  patient_root="1.2.276.0.76.4.8",
  encounter_root="1.2.276.0.76.3.87686",
)
# identifier.value of the Patient and the Encounter in bundle_min.json.
PATIENT_IDE = patient_ide(SETTINGS, "P-0987665")
ENCOUNTER_IDE = encounter_ide(SETTINGS, "E-76544333")


def _bundle_min() -> tuple[BundleFrames, MappingResult]:
  """Frames and facts of bundle_min.json as the pipeline builds them: 51 facts with 10 modifier rows, 10 unmapped."""
  index = BundleIndex(json.loads((FIXTURES / "bundle_min.json").read_text(encoding="utf-8")))
  return parse_dates(bundle_to_frames(index)), build_facts(index, load_mapping())


def _facts(conn: Connection, encounter_num: int | None) -> list[tuple[Any, ...]]:
  return conn.execute(
    "SELECT patient_num, concept_cd, provider_id, start_date, modifier_cd, instance_num, valtype_cd, nval_num,"
    " units_cd, end_date, sourcesystem_cd, import_date FROM observation_fact WHERE encounter_num = %s"
    " ORDER BY start_date, concept_cd, sourcesystem_cd, modifier_cd, instance_num",
    (encounter_num,),
  ).fetchall()


def test_i2b2_importer_writes_all_facts_of_bundle(db: Connection) -> None:
  frames, result = _bundle_min()
  I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
  patient_num = find_patient_num(db, PATIENT_IDE)
  encounter_num = find_encounter_num(db, ENCOUNTER_IDE)
  facts = _facts(db, encounter_num)
  # The 10 unmapped rows are not written.
  assert len(facts) == 61
  assert {fact[0] for fact in facts} == {patient_num}


def test_i2b2_importer_writes_fact_values(db: Connection) -> None:
  frames, result = _bundle_min()
  I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
  facts = _facts(db, find_encounter_num(db, ENCOUNTER_IDE))
  # The row of the fact, not one of its modifier rows.
  rass = next(fact for fact in facts if fact[1] == "SNOMED:1345050000" and fact[3] == datetime(2024, 6, 3, 15, 30) and fact[4] == "@")
  # 13:30 UTC is 15:30 local summer time. No unit and no end date are NULL, not "NaN".
  assert rass[1:11] == (
    "SNOMED:1345050000",
    "@",
    datetime(2024, 6, 3, 15, 30),
    "@",
    1,
    "N",
    -4,
    None,
    None,
    "FHIR",
  )
  assert rass[11] is not None


def test_i2b2_importer_reuses_existing_patient(db: Connection) -> None:
  patient_num = create_patient(db, PATIENT_IDE)
  frames, result = _bundle_min()
  I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
  facts = _facts(db, find_encounter_num(db, ENCOUNTER_IDE))
  assert {fact[0] for fact in facts} == {patient_num}
  count = db.execute("SELECT COUNT(*) FROM patient_mapping WHERE patient_ide = %s", (PATIENT_IDE,)).fetchone()
  assert count == (1,)


def test_i2b2_importer_writes_nothing_of_bundle_if_a_fact_fails(db: Connection) -> None:
  frames, result = _bundle_min()
  # concept_cd is varchar(50): the last fact fails after the patient, the encounter and 50 facts are written.
  result.facts.loc[result.facts.index[-1], "concept_cd"] = "X" * 51
  with pytest.raises(psycopg.errors.StringDataRightTruncation):
    I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
  assert find_patient_num(db, PATIENT_IDE) is None
  assert find_encounter_num(db, ENCOUNTER_IDE) is None
  count = db.execute("SELECT COUNT(*) FROM observation_fact WHERE sourcesystem_cd = %s", ("FHIR",)).fetchone()
  assert count == (0,)


# identifier.value of the Encounter in bundle_max_2.json.
MAX_2_ENCOUNTER_IDE = encounter_ide(SETTINGS, "E-0009877")
RASS = "SNOMED:1345050000"


def _bundle_max_2() -> tuple[BundleFrames, MappingResult]:
  """Frames and facts of bundle_max_2.json as the pipeline builds them: 241 rows with modifiers, 40 unmapped."""
  index = BundleIndex(json.loads((FIXTURES / "bundle_max_2.json").read_text(encoding="utf-8")))
  return parse_dates(bundle_to_frames(index)), build_facts(index, load_mapping())


def test_i2b2_importer_gives_same_facts_if_bundle_is_imported_twice(db: Connection) -> None:
  frames, result = _bundle_max_2()
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_max_2.json", frames, result)
  encounter_num = find_encounter_num(db, MAX_2_ENCOUNTER_IDE)
  first = _facts(db, encounter_num)
  importer.write("bundle_max_2.json", frames, result)
  second = _facts(db, encounter_num)
  assert len(first) == 241
  # Same rows except the import dates, which are the time of each import.
  assert [fact[:11] for fact in second] == [fact[:11] for fact in first]


def test_i2b2_importer_replaces_facts_of_changed_bundle(db: Connection) -> None:
  frames, result = _bundle_max_2()
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_max_2.json", frames, result)
  # The next delivery has only the RASS facts of the encounter, with a new value.
  changed = result.facts[result.facts["concept_cd"] == RASS].copy()
  changed.loc[changed["modifier_cd"] == "@", "nval_num"] = 3
  importer.write("bundle_max_2.json", frames, MappingResult(facts=changed, unmapped=result.unmapped))
  facts = _facts(db, find_encounter_num(db, MAX_2_ENCOUNTER_IDE))
  assert len(facts) == len(changed)
  assert {fact[1] for fact in facts} == {RASS}
  assert {fact[7] for fact in facts if fact[4] == "@"} == {3}


def test_i2b2_importer_keeps_facts_of_other_sources_on_reimport(db: Connection) -> None:
  frames, result = _bundle_max_2()
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_max_2.json", frames, result)
  encounter_num = find_encounter_num(db, MAX_2_ENCOUNTER_IDE)
  patient_num = _facts(db, encounter_num)[0][0]
  # A fact of the same encounter from another import, for example the CDA import.
  db.execute(
    "INSERT INTO observation_fact (encounter_num, patient_num, concept_cd, provider_id, start_date, modifier_cd,"
    " instance_num, sourcesystem_cd) VALUES (%s, %s, 'AKTIN:TEST', '@', '2024-01-01', '@', 1, 'CDA')",
    (encounter_num, patient_num),
  )
  importer.write("bundle_max_2.json", frames, result)
  facts = _facts(db, encounter_num)
  assert len(facts) == 242
  assert [fact[1] for fact in facts if fact[10] == "CDA"] == ["AKTIN:TEST"]


def test_i2b2_importer_keeps_old_facts_if_reimport_fails(db: Connection) -> None:
  frames, result = _bundle_max_2()
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_max_2.json", frames, result)
  encounter_num = find_encounter_num(db, MAX_2_ENCOUNTER_IDE)
  before = _facts(db, encounter_num)
  broken = result.facts.copy()
  # concept_cd is varchar(50): the insert fails after the old facts were deleted.
  broken.loc[broken.index[-1], "concept_cd"] = "X" * 51
  with pytest.raises(psycopg.errors.StringDataRightTruncation):
    importer.write("bundle_max_2.json", frames, MappingResult(facts=broken, unmapped=result.unmapped))
  assert _facts(db, encounter_num) == before
  # The failed reimport is rolled back, so it does not count as an update.
  assert (importer.new_encounters, importer.updated_encounters) == (1, 0)


def test_i2b2_importer_counts_new_and_updated_encounters(db: Connection) -> None:
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_min.json", *_bundle_min())
  importer.write("bundle_max_2.json", *_bundle_max_2())
  importer.write("bundle_max_2.json", *_bundle_max_2())
  assert (importer.new_encounters, importer.updated_encounters) == (2, 1)


def test_i2b2_importer_counts_new_patients_and_written_facts(db: Connection) -> None:
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_min.json", *_bundle_min())
  assert (importer.new_patients, importer.facts_written) == (1, 61)


def test_i2b2_importer_does_not_count_existing_patient(db: Connection) -> None:
  create_patient(db, PATIENT_IDE)
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_min.json", *_bundle_min())
  assert (importer.new_patients, importer.facts_written) == (0, 61)


def test_i2b2_importer_counts_nothing_of_failed_bundle(db: Connection) -> None:
  frames, result = _bundle_min()
  result.facts.loc[result.facts.index[-1], "concept_cd"] = "X" * 51
  importer = I2b2Importer(db, SETTINGS)
  with pytest.raises(psycopg.errors.StringDataRightTruncation):
    importer.write("bundle_min.json", frames, result)
  # The transaction is rolled back, so the patient and the facts of the bundle do not exist.
  assert (importer.new_patients, importer.facts_written) == (0, 0)


def test_csv_importer_has_no_summary(tmp_path: Path) -> None:
  assert CsvImporter(tmp_path).summary() == {}


def test_i2b2_importer_summary_shows_patients_encounters_and_facts(db: Connection) -> None:
  importer = I2b2Importer(db, SETTINGS)
  importer.write("bundle_min.json", *_bundle_min())
  importer.write("bundle_max_2.json", *_bundle_max_2())
  importer.write("bundle_max_2.json", *_bundle_max_2())
  # In the order of the summary: the facts of the reimport replace the old ones, but count as written again.
  # 61 rows for bundle_min.json and 241 for bundle_max_2.json, modifier rows included.
  assert list(importer.summary().items()) == [
    ("New patients", 2),
    ("New encounters", 2),
    ("Updated encounters", 1),
    ("Facts written", 543),
  ]
