from typing import Any

import psycopg


def find_patient_num(conn: psycopg.Connection[tuple[Any, ...]], patient_ide: str) -> int | None:
    """Return the patient_num of the pseudonymized patient ID from patient_mapping."""
    rows = conn.execute("SELECT patient_num FROM patient_mapping WHERE patient_ide = %s", (patient_ide,)).fetchall()
    return rows[0][0]
