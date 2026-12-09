from typing import Any

import psycopg

from fhir_prototype.patient import PATIENT_IDE_SOURCE, PROJECT_ID

# encounter_ide_source as in the CDA import of the AKTIN DWH. patient_ide_source and project_id come from patient.py,
# because the DWH links an encounter to its patient by these columns (see decisions.md).
ENCOUNTER_IDE_SOURCE = "HIVE"


def find_encounter_num(conn: psycopg.Connection[tuple[Any, ...]], encounter_ide: str) -> int | None:
    """Return the encounter_num of the pseudonymized encounter ID from encounter_mapping, or None if it is not there.

    Rows of several encounter_ide_source values with the same encounter_num are one encounter.
    Raises ValueError if the encounter_ide maps to more than one encounter_num.
    """
    rows = conn.execute(
        "SELECT DISTINCT encounter_num FROM encounter_mapping WHERE encounter_ide = %s", (encounter_ide,)
    ).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        nums = sorted(row[0] for row in rows)
        raise ValueError(
            f"encounter_ide {encounter_ide!r} has more than one encounter_num in encounter_mapping: {nums}"
        )
    return rows[0][0]


def create_encounter(conn: psycopg.Connection[tuple[Any, ...]], encounter_ide: str, patient_ide: str) -> int:
    """Create an encounter of the patient in encounter_mapping and return its new encounter_num.

    encounter_mapping has no patient_num: the encounter is linked to the patient by patient_ide,
    patient_ide_source and project_id of patient_mapping. visit_dimension is not written, see decisions.md.
    The caller looks the encounter up with find_encounter_num first.
    """
    with conn.transaction():
        # encounter_num is counted up. Maximum plus 1 is only safe while one import runs at a time, as with the CLI.
        [(encounter_num,)] = conn.execute(
            "SELECT COALESCE(MAX(encounter_num), 0) + 1 FROM encounter_mapping"
        ).fetchall()
        conn.execute(
            "INSERT INTO encounter_mapping"
            " (encounter_ide, encounter_ide_source, project_id, encounter_num, patient_ide, patient_ide_source)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (encounter_ide, ENCOUNTER_IDE_SOURCE, PROJECT_ID, encounter_num, patient_ide, PATIENT_IDE_SOURCE),
        )
    return encounter_num
