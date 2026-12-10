import json
from datetime import datetime
from pathlib import Path

import pandas as pd
import psycopg
import pytest

from fhir_prototype.bundle_index import BundleIndex
from fhir_prototype.dates import parse_dates
from fhir_prototype.encounter import find_encounter_num
from fhir_prototype.facts import MappingResult, build_facts
from fhir_prototype.frames import bundle_to_frames
from fhir_prototype.importer import CsvImporter, I2b2Importer
from fhir_prototype.mapping import load_mapping
from fhir_prototype.patient import create_patient, find_patient_num
from fhir_prototype.pseudonym import encounter_ide, patient_ide
from fhir_prototype.settings import Settings
from helpers import ENCOUNTER, PATIENT, make_bundle


def make_result():
    return MappingResult(
        facts=pd.DataFrame({"resource_id": ["o1", "o2"], "concept_cd": ["LOINC:8867-4", "LOINC:9279-1"]}),
        unmapped=pd.DataFrame({"resource_id": ["o3"], "concept_cd": [None]}),
    )


def test_csv_importer_writes_four_files_into_bundle_folder(tmp_path):
    frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

    CsvImporter(tmp_path).write("bundle_1.json", frames, make_result())

    folder = tmp_path / "bundle_1"
    assert len(pd.read_csv(folder / "patients.csv")) == 1
    assert len(pd.read_csv(folder / "encounters.csv")) == 1
    assert len(pd.read_csv(folder / "facts.csv")) == 2
    assert len(pd.read_csv(folder / "unmapped.csv")) == 1


def test_csv_importer_creates_missing_directory(tmp_path):
    target = tmp_path / "out" / "run1"
    frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

    CsvImporter(target).write("bundle_1.json", frames, make_result())

    assert (target / "bundle_1" / "facts.csv").exists()


def test_csv_importer_does_not_write_index_column(tmp_path):
    frames = bundle_to_frames(BundleIndex(make_bundle(PATIENT, ENCOUNTER)))

    CsvImporter(tmp_path).write("bundle_1.json", frames, make_result())

    assert list(pd.read_csv(tmp_path / "bundle_1" / "facts.csv").columns) == ["resource_id", "concept_cd"]


def test_csv_importer_keeps_bundles_apart(tmp_path):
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


def _bundle_min():
    """Frames and facts of bundle_min.json as the pipeline builds them: 51 facts with 10 modifier rows, 10 unmapped."""
    index = BundleIndex(json.loads((FIXTURES / "bundle_min.json").read_text(encoding="utf-8")))
    return parse_dates(bundle_to_frames(index)), build_facts(index, load_mapping())


def _facts(conn, encounter_num):
    return conn.execute(
        "SELECT patient_num, concept_cd, provider_id, start_date, modifier_cd, instance_num, valtype_cd, nval_num,"
        " units_cd, end_date, sourcesystem_cd, import_date FROM observation_fact WHERE encounter_num = %s"
        " ORDER BY start_date, concept_cd, sourcesystem_cd",
        (encounter_num,),
    ).fetchall()


def test_i2b2_importer_writes_all_facts_of_bundle(db):
    frames, result = _bundle_min()
    I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
    patient_num = find_patient_num(db, PATIENT_IDE)
    encounter_num = find_encounter_num(db, ENCOUNTER_IDE)
    facts = _facts(db, encounter_num)
    # The 10 unmapped rows are not written.
    assert len(facts) == 61
    assert {fact[0] for fact in facts} == {patient_num}


def test_i2b2_importer_writes_fact_values(db):
    frames, result = _bundle_min()
    I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
    facts = _facts(db, find_encounter_num(db, ENCOUNTER_IDE))
    # The row of the fact, not one of its modifier rows.
    rass = next(fact for fact in facts if fact[10] == "icu-rass-8e8c3cbd8f5b" and fact[4] == "@")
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
        "icu-rass-8e8c3cbd8f5b",
    )
    assert rass[11] is not None


def test_i2b2_importer_reuses_existing_patient(db):
    patient_num = create_patient(db, PATIENT_IDE)
    frames, result = _bundle_min()
    I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
    facts = _facts(db, find_encounter_num(db, ENCOUNTER_IDE))
    assert {fact[0] for fact in facts} == {patient_num}
    count = db.execute("SELECT COUNT(*) FROM patient_mapping WHERE patient_ide = %s", (PATIENT_IDE,)).fetchone()
    assert count == (1,)


def test_i2b2_importer_writes_nothing_of_bundle_if_a_fact_fails(db):
    frames, result = _bundle_min()
    # concept_cd is varchar(50): the last fact fails after the patient, the encounter and 50 facts are written.
    result.facts.loc[result.facts.index[-1], "concept_cd"] = "X" * 51
    with pytest.raises(psycopg.errors.StringDataRightTruncation):
        I2b2Importer(db, SETTINGS).write("bundle_min.json", frames, result)
    assert find_patient_num(db, PATIENT_IDE) is None
    assert find_encounter_num(db, ENCOUNTER_IDE) is None
    count = db.execute(
        "SELECT COUNT(*) FROM observation_fact WHERE sourcesystem_cd = %s", ("icu-rass-8e8c3cbd8f5b",)
    ).fetchone()
    assert count == (0,)


def test_i2b2_importer_counts_new_patients_and_written_facts(db):
    importer = I2b2Importer(db, SETTINGS)
    importer.write("bundle_min.json", *_bundle_min())
    assert (importer.new_patients, importer.facts_written) == (1, 61)


def test_i2b2_importer_does_not_count_existing_patient(db):
    create_patient(db, PATIENT_IDE)
    importer = I2b2Importer(db, SETTINGS)
    importer.write("bundle_min.json", *_bundle_min())
    assert (importer.new_patients, importer.facts_written) == (0, 61)


def test_i2b2_importer_counts_nothing_of_failed_bundle(db):
    frames, result = _bundle_min()
    result.facts.loc[result.facts.index[-1], "concept_cd"] = "X" * 51
    importer = I2b2Importer(db, SETTINGS)
    with pytest.raises(psycopg.errors.StringDataRightTruncation):
        importer.write("bundle_min.json", frames, result)
    # The transaction is rolled back, so the patient and the facts of the bundle do not exist.
    assert (importer.new_patients, importer.facts_written) == (0, 0)


def test_csv_importer_has_no_summary(tmp_path):
    assert CsvImporter(tmp_path).summary() == {}


def test_i2b2_importer_summary_shows_new_patients_and_written_facts(db):
    importer = I2b2Importer(db, SETTINGS)
    importer.write("bundle_min.json", *_bundle_min())
    assert importer.summary() == {"New patients": 1, "Facts written": 61}
