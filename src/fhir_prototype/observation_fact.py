from datetime import datetime

import pandas as pd

# No provider is known for the facts of this import (see decisions.md).
PROVIDER_ID = "@"
# One code for all facts of this import, so that a reimport of an encounter finds them again (#21).
SOURCESYSTEM_CD = "FHIR"
# The date columns of observation_fact are timestamp without time zone and hold local time.
TIME_ZONE = "Europe/Berlin"

OBSERVATION_FACT_COLUMNS = [
    "encounter_num",
    "patient_num",
    "concept_cd",
    "provider_id",
    "start_date",
    "modifier_cd",
    "instance_num",
    "valtype_cd",
    "tval_char",
    "nval_num",
    "units_cd",
    "end_date",
    "sourcesystem_cd",
    "import_date",
    "update_date",
    "download_date",
]

# The primary key of observation_fact without modifier_cd, instance_num and provider_id.
INSTANCE_KEY = ["patient_num", "encounter_num", "concept_cd", "start_date"]


def _local(dates: pd.Series) -> pd.Series:
    """Convert UTC dates to local time without time zone."""
    return dates.dt.tz_convert(TIME_ZONE).dt.tz_localize(None)


def _instance_nums(rows: pd.DataFrame) -> pd.Series:
    """Count the facts with the same key, like ObservationFactInstanceCounter of the P21 script.

    A modifier row gets the instance_num of the fact of its resource, i2b2 links them by it. A FHIR id is unique
    per resource type only, so the resource is found by its reference type/id.
    """
    references = rows["resource_type"] + "/" + rows["resource_id"]
    is_fact = rows["modifier_cd"] == "@"
    nums = rows[is_fact].groupby(INSTANCE_KEY, dropna=False).cumcount() + 1
    return references.map(pd.Series(nums.to_numpy(), index=references[is_fact]))


def to_observation_facts(
    facts: pd.DataFrame,
    encounters: pd.DataFrame,
    patient_nums: dict[str, int],
    encounter_nums: dict[str, int],
    import_time: datetime,
) -> pd.DataFrame:
    """Turn the facts of build_facts into rows of observation_fact.

    patient_nums and encounter_nums map the FHIR ids of the facts to the numbers of the DWH. A fact without
    start_date gets the start of its encounter, as in the P21 script. import_time needs a time zone.
    """
    # As in the P21 script: start_date is required, the start of the encounter takes its place.
    encounter_starts = facts["encounter_id"].map(encounters.set_index("encounter_id")["start"])
    imported = pd.Timestamp(import_time).tz_convert(TIME_ZONE).tz_localize(None)
    rows = facts.assign(
        patient_num=facts["patient_id"].map(patient_nums),
        encounter_num=facts["encounter_id"].map(encounter_nums),
        provider_id=PROVIDER_ID,
        start_date=_local(facts["start_date"].fillna(encounter_starts)),
        end_date=_local(facts["end_date"]),
        sourcesystem_cd=SOURCESYSTEM_CD,
        import_date=imported,
        update_date=imported,
        download_date=imported,
    )
    return rows.assign(instance_num=_instance_nums(rows))[OBSERVATION_FACT_COLUMNS]
