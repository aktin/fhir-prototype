from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import pandas as pd
import psycopg

from fhir_prototype.bundle.frames import BundleFrames
from fhir_prototype.i2b2.encounter import create_encounter, find_encounter_num
from fhir_prototype.i2b2.observation_fact import OBSERVATION_FACT_COLUMNS, SOURCESYSTEM_CD, to_observation_facts
from fhir_prototype.i2b2.patient import create_patient, find_patient_num
from fhir_prototype.i2b2.pseudonym import encounter_ide, patient_ide
from fhir_prototype.importer import Importer
from fhir_prototype.mapping.facts import MappingResult
from fhir_prototype.settings import Settings

# The column names are constants of this package, the values are always parameters.
INSERT_FACT = f"INSERT INTO observation_fact ({', '.join(OBSERVATION_FACT_COLUMNS)}) VALUES ({', '.join(['%s'] * len(OBSERVATION_FACT_COLUMNS))})"
# Only the facts of this import: facts of other sources for the same encounter stay.
DELETE_FACTS = "DELETE FROM observation_fact WHERE encounter_num = %s AND sourcesystem_cd = %s"


@dataclass
class _BundleCounts:
  """What one bundle adds to the DWH, kept apart until its transaction is committed."""

  new_patients: int = 0
  new_encounters: int = 0
  updated_encounters: int = 0
  facts_written: int = 0


class I2b2Importer(Importer):
  """Writes the facts of each bundle to observation_fact of the AKTIN DWH, one transaction per bundle.

  new_patients and facts_written count what the committed bundles added to the DWH.
  new_encounters and updated_encounters count the encounters that were created or imported before.
  """

  def __init__(self, conn: psycopg.Connection[tuple[Any, ...]], settings: Settings) -> None:
    self._conn = conn
    self._settings = settings
    self.new_patients = 0
    self.facts_written = 0
    self.new_encounters = 0
    self.updated_encounters = 0

  def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None:
    """Find or create the patients and encounters of the bundle, then insert its facts. Unmapped rows are left out.

    The facts of this import for an encounter that was imported before are replaced. If anything fails, nothing
    of the bundle is stored and the old facts stay.
    """
    counts = _BundleCounts()
    with self._conn.transaction():
      patient_ides, patient_nums = self._patients(frames.patients, counts)
      encounter_nums = self._encounters(frames.encounters, patient_ides, counts)
      self._insert_facts(result.facts, frames.encounters, patient_nums, encounter_nums, counts)
    # Only after the commit: a rolled back bundle adds nothing.
    self.new_patients += counts.new_patients
    self.facts_written += counts.facts_written
    self.new_encounters += counts.new_encounters
    self.updated_encounters += counts.updated_encounters

  def _patients(self, patients: pd.DataFrame, counts: _BundleCounts) -> tuple[dict[str, str], dict[str, int]]:
    """Find or create each patient, return patient_ide and patient_num per Patient.id of the bundle."""
    patient_ides: dict[str, str] = {}
    patient_nums: dict[str, int] = {}
    for patient_id, value in zip(patients["patient_id"], patients["identifier_value"], strict=True):
      ide = patient_ide(self._settings, value)
      patient_num = find_patient_num(self._conn, ide)
      if patient_num is None:
        patient_num = create_patient(self._conn, ide)
        counts.new_patients += 1
      patient_ides[patient_id] = ide
      patient_nums[patient_id] = patient_num
    return patient_ides, patient_nums

  def _encounters(self, encounters: pd.DataFrame, patient_ides: dict[str, str], counts: _BundleCounts) -> dict[str, int]:
    """Find or create each encounter, return encounter_num per Encounter.id of the bundle.

    The facts of this import for an encounter that was imported before are deleted, the bundle brings them again.
    """
    encounter_nums: dict[str, int] = {}
    for encounter_id, patient_id, value in zip(encounters["encounter_id"], encounters["patient_id"], encounters["identifier_value"], strict=True):
      ide = encounter_ide(self._settings, value)
      encounter_num = find_encounter_num(self._conn, ide)
      if encounter_num is None:
        encounter_num = create_encounter(self._conn, ide, patient_ides[patient_id])
        counts.new_encounters += 1
      else:
        self._conn.execute(DELETE_FACTS, (encounter_num, SOURCESYSTEM_CD))
        counts.updated_encounters += 1
      encounter_nums[encounter_id] = encounter_num
    return encounter_nums

  def _insert_facts(
    self, facts: pd.DataFrame, encounters: pd.DataFrame, patient_nums: dict[str, int], encounter_nums: dict[str, int], counts: _BundleCounts
  ) -> None:
    """Insert the facts into observation_fact and count them."""
    rows = to_observation_facts(facts, encounters, patient_nums, encounter_nums, datetime.now(UTC))
    # psycopg would write NaN into numeric and cannot write NaT: both become NULL.
    records = rows.astype(object).where(rows.notna(), None)
    with self._conn.cursor() as cursor:
      cursor.executemany(INSERT_FACT, list(records.itertuples(index=False)))
    counts.facts_written += len(records)

  def summary(self) -> dict[str, int]:
    return {
      "New patients": self.new_patients,
      "New encounters": self.new_encounters,
      "Updated encounters": self.updated_encounters,
      "Facts written": self.facts_written,
    }
