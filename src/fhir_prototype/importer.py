from abc import ABC, abstractmethod
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import psycopg

from fhir_prototype.encounter import create_encounter, find_encounter_num
from fhir_prototype.facts import MappingResult
from fhir_prototype.frames import BundleFrames
from fhir_prototype.observation_fact import OBSERVATION_FACT_COLUMNS, SOURCESYSTEM_CD, to_observation_facts
from fhir_prototype.patient import create_patient, find_patient_num
from fhir_prototype.pseudonym import encounter_ide, patient_ide
from fhir_prototype.settings import Settings

# The column names are constants of this package, the values are always parameters.
INSERT_FACT = (
    f"INSERT INTO observation_fact ({', '.join(OBSERVATION_FACT_COLUMNS)})"
    f" VALUES ({', '.join(['%s'] * len(OBSERVATION_FACT_COLUMNS))})"
)
# Only the facts of this import: facts of other sources for the same encounter stay.
DELETE_FACTS = "DELETE FROM observation_fact WHERE encounter_num = %s AND sourcesystem_cd = %s"


class Importer(ABC):
    """Writes the patients, encounters and facts of one bundle to a target."""

    @abstractmethod
    def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None: ...

    def summary(self) -> dict[str, int]:
        """Numbers of the import for the summary of the CLI, label to number. Empty if the target counts nothing."""
        return {}


class CsvImporter(Importer):
    """Writes the result of each bundle as CSV files into its own subfolder."""

    def __init__(self, output_dir: str | Path) -> None:
        self._output_dir = Path(output_dir)

    def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None:
        folder = self._output_dir / Path(name).stem
        folder.mkdir(parents=True, exist_ok=True)
        frames.patients.to_csv(folder / "patients.csv", index=False)
        frames.encounters.to_csv(folder / "encounters.csv", index=False)
        result.facts.to_csv(folder / "facts.csv", index=False)
        result.unmapped.to_csv(folder / "unmapped.csv", index=False)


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
        patients = frames.patients
        encounters = frames.encounters
        new_patients = 0
        new_encounters = 0
        updated_encounters = 0
        with self._conn.transaction():
            patient_ides = {}
            patient_nums = {}
            for patient_id, value in zip(patients["patient_id"], patients["identifier_value"], strict=True):
                ide = patient_ide(self._settings, value)
                patient_num = find_patient_num(self._conn, ide)
                if patient_num is None:
                    patient_num = create_patient(self._conn, ide)
                    new_patients += 1
                patient_ides[patient_id] = ide
                patient_nums[patient_id] = patient_num
            encounter_nums = {}
            for encounter_id, patient_id, value in zip(
                encounters["encounter_id"], encounters["patient_id"], encounters["identifier_value"], strict=True
            ):
                ide = encounter_ide(self._settings, value)
                encounter_num = find_encounter_num(self._conn, ide)
                if encounter_num is None:
                    encounter_num = create_encounter(self._conn, ide, patient_ides[patient_id])
                    new_encounters += 1
                else:
                    self._conn.execute(DELETE_FACTS, (encounter_num, SOURCESYSTEM_CD))
                    updated_encounters += 1
                encounter_nums[encounter_id] = encounter_num
            rows = to_observation_facts(result.facts, encounters, patient_nums, encounter_nums, datetime.now(UTC))
            # psycopg would write NaN into numeric and cannot write NaT: both become NULL.
            records = rows.astype(object).where(rows.notna(), None)
            with self._conn.cursor() as cursor:
                cursor.executemany(INSERT_FACT, list(records.itertuples(index=False)))
        # Only after the commit: a rolled back bundle adds nothing.
        self.new_patients += new_patients
        self.facts_written += len(records)
        self.new_encounters += new_encounters
        self.updated_encounters += updated_encounters

    def summary(self) -> dict[str, int]:
        return {
            "New patients": self.new_patients,
            "New encounters": self.new_encounters,
            "Updated encounters": self.updated_encounters,
            "Facts written": self.facts_written,
        }
