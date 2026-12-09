from typing import Any

import psycopg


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
