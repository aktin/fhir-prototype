from typing import Any

import psycopg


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
