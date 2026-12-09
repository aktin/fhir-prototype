from typing import Any

import psycopg

# patient_ide_source as in the CDA import of the AKTIN DWH, project_id of the RAPID project (see decisions.md).
PATIENT_IDE_SOURCE = "HIVE"
PROJECT_ID = "RAPID"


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


def create_patient(conn: psycopg.Connection[tuple[Any, ...]], patient_ide: str) -> int:
    """Create a patient with the pseudonymized patient ID in patient_mapping and return its new patient_num.

    patient_dimension is not written, see decisions.md. The caller looks the patient up with find_patient_num first.
    """
    with conn.transaction():
        # patient_num is counted up. Maximum plus 1 is only safe while one import runs at a time, as with the CLI.
        [(patient_num,)] = conn.execute("SELECT COALESCE(MAX(patient_num), 0) + 1 FROM patient_mapping").fetchall()
        conn.execute(
            "INSERT INTO patient_mapping (patient_ide, patient_ide_source, patient_num, project_id)"
            " VALUES (%s, %s, %s, %s)",
            (patient_ide, PATIENT_IDE_SOURCE, patient_num, PROJECT_ID),
        )
    return patient_num
