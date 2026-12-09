from datetime import date
from typing import Any

import psycopg

# The values of the CDA import of the AKTIN DWH in patient_mapping.
PATIENT_IDE_SOURCE = "HIVE"
PROJECT_ID = "AKTIN"

# FHIR Patient.gender to the sex_cd values of the CDA import. "unknown" is stored as NULL until the team decides.
SEX_CD: dict[str, str | None] = {"male": "M", "female": "F", "other": "X", "unknown": None}


def find_patient_num(conn: psycopg.Connection[tuple[Any, ...]], patient_ide: str) -> int | None:
    """Return the patient_num of the pseudonymized patient ID from patient_mapping, or None if it is not there.

    Rows of several patient_ide_source values with the same patient_num are one patient.
    Raises ValueError if the patient_ide maps to more than one patient_num.
    """
    rows = conn.execute(
        "SELECT DISTINCT patient_num FROM patient_mapping WHERE patient_ide = %s", (patient_ide,)
    ).fetchall()
    if not rows:
        return None
    if len(rows) > 1:
        nums = sorted(row[0] for row in rows)
        raise ValueError(f"patient_ide {patient_ide!r} has more than one patient_num in patient_mapping: {nums}")
    return rows[0][0]


def create_patient(
    conn: psycopg.Connection[tuple[Any, ...]],
    patient_ide: str,
    *,
    gender: str | None = None,
    birth_date: date | None = None,
) -> int:
    """Create a patient with the pseudonymized patient ID, FHIR gender and birth date, and return its new patient_num.

    The rows in patient_dimension and patient_mapping are created in one transaction, together or not at all.
    Raises ValueError for a gender that is not a FHIR administrative gender code; then nothing is created.
    """
    if gender is not None and gender not in SEX_CD:
        raise ValueError(f"unknown FHIR gender {gender!r}")
    sex_cd = SEX_CD[gender] if gender is not None else None
    with conn.transaction():
        # Maximum plus 1 is only safe while one import runs at a time, as with the CLI.
        [(patient_num,)] = conn.execute("SELECT COALESCE(MAX(patient_num), 0) + 1 FROM patient_dimension").fetchall()
        conn.execute(
            "INSERT INTO patient_dimension (patient_num, birth_date, sex_cd) VALUES (%s, %s, %s)",
            (patient_num, birth_date, sex_cd),
        )
        conn.execute(
            "INSERT INTO patient_mapping (patient_ide, patient_ide_source, patient_num, project_id)"
            " VALUES (%s, %s, %s, %s)",
            (patient_ide, PATIENT_IDE_SOURCE, patient_num, PROJECT_ID),
        )
    return patient_num
