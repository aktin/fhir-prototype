import copy
from dataclasses import dataclass
from typing import Any

import pandas as pd
from fhirpathpy import evaluate

from fhir_prototype.bundle_index import BundleIndex, Resource
from fhir_prototype.dates import to_datetime


@dataclass
class MappingResult:
    facts: pd.DataFrame
    unmapped: pd.DataFrame


FACT_COLUMNS = [
    "resource_type",
    "resource_id",
    "patient_id",
    "encounter_id",
    "concept_cd",
    "modifier_cd",
    "start_date",
    "end_date",
    "valtype_cd",
    "tval_char",
    "nval_num",
    "units_cd",
]
FACT_RESOURCE_TYPES = ["Observation", "Procedure"]
EXCLUDED_STATUS = {"entered-in-error", "cancelled", "not-done"}
# For a resource without rule: no concept, but its dates still show in unmapped.
NO_RULE: dict = {
    "concept": {
        "concept_cd": None,
        "start_date": "@effectivePeriod.start | effectiveDateTime | performedPeriod.start | performedDateTime",
        "end_date": "@effectivePeriod.end | performedPeriod.end",
    }
}


def _device_category(resource: Resource, index: BundleIndex) -> str | None:
    if "device" not in resource:
        return None
    device = index.resolve(resource["device"]["reference"])
    return device.get("category")


def _profile(resource: Resource) -> str | None:
    return (resource.get("meta", {}).get("profile") or [None])[0]


def _first(resource: Resource, path: str | None) -> Any:
    """Return the first result of a FHIRPath expression, or None without path or match."""
    if not path:
        return None
    # evaluate adds type information to its input, so it works on a copy
    return next(iter(evaluate(copy.deepcopy(resource), path)), None)


def _resolve(resource: Resource, value: Any) -> Any:
    """Return a constant as is, or evaluate it as FHIRPath when it starts with @."""
    if isinstance(value, str) and value.startswith("@"):
        return _first(resource, value[1:])
    return value


def _rule_rows(resource: Resource, index: BundleIndex, rule: dict) -> list[dict]:
    """Translate one resource into the row of its concept and one row per modifier with a value.

    A modifier row has the resource, concept and start of its fact, so it gets the instance_num of the fact.
    """
    concept = rule["concept"]
    fact = {
        "resource_type": resource["resourceType"],
        "resource_id": resource["id"],
        "patient_id": index.resolve(resource["subject"]["reference"])["id"],
        "encounter_id": index.resolve(resource["encounter"]["reference"])["id"],
        "concept_cd": concept["concept_cd"],
        "modifier_cd": "@",
        "start_date": _resolve(resource, concept.get("start_date")),
        "end_date": _resolve(resource, concept.get("end_date")),
        "valtype_cd": concept.get("valtype_cd"),
        "tval_char": _resolve(resource, concept.get("tval_char")),
        "nval_num": _resolve(resource, concept.get("nval_num")),
        "units_cd": _resolve(resource, concept.get("units_cd")),
        "expected_unit": concept.get("expected_unit"),
    }
    rows = [fact]
    for name, modifier in rule.get("modifiers", {}).items():
        row = {
            **fact,
            "modifier_cd": name,
            "valtype_cd": modifier.get("valtype_cd"),
            "tval_char": _resolve(resource, modifier.get("tval_char")),
            "nval_num": _resolve(resource, modifier.get("nval_num")),
            "units_cd": _resolve(resource, modifier.get("units_cd")),
            "expected_unit": None,
        }
        # A modifier whose expression finds nothing is left out.
        if row["tval_char"] is not None or row["nval_num"] is not None:
            rows.append(row)
    return rows


def _split(facts: pd.DataFrame) -> MappingResult:
    """Separate the facts that cannot be imported and name the reason for each.

    Only the row of the concept is checked. The modifier rows of a rejected fact are left out with it.
    """
    main = facts["modifier_cd"] == "@"
    reason = pd.Series(None, index=facts.index, dtype=object)
    differs = facts["units_cd"].notna() & facts["expected_unit"].notna() & (facts["units_cd"] != facts["expected_unit"])
    reason[differs] = "unit differs from expected_unit"
    reason[(facts["valtype_cd"] == "N") & facts["nval_num"].isna()] = "no numeric value"
    reason[facts["concept_cd"].isna()] = "no concept in mapping"
    rejected = main & reason.notna()
    dropped = facts["fact"].isin(facts.loc[rejected, "fact"])
    return MappingResult(
        facts=facts.loc[~dropped, FACT_COLUMNS].reset_index(drop=True),
        unmapped=facts.loc[rejected, FACT_COLUMNS].assign(reason=reason[rejected]).reset_index(drop=True),
    )


def _rule_of(resource: Resource, index: BundleIndex, mapping: dict[str, dict]) -> dict:
    """The rule for the profile of the resource, or a rule without concept if there is none.

    A rule with device_category only applies to resources whose device has this category.
    """
    # Resolved for every resource, so that a reference to a missing device fails as before.
    category = _device_category(resource, index)
    rule = mapping.get(_profile(resource) or "")
    if rule is None or rule.get("device_category", category) != category:
        return NO_RULE
    return rule


def build_facts(index: BundleIndex, mapping: dict[str, dict]) -> MappingResult:
    """Translate the resources of a bundle into i2b2 facts as defined by the mapping."""
    rows = [
        {**row, "fact": number}
        for number, resource in enumerate(
            resource
            for resource_type in FACT_RESOURCE_TYPES
            for resource in index.of_type(resource_type)
            if resource.get("status") not in EXCLUDED_STATUS
        )
        for row in _rule_rows(resource, index, _rule_of(resource, index, mapping))
    ]
    facts = pd.DataFrame(rows, columns=FACT_COLUMNS + ["expected_unit", "fact"])
    numeric = facts["valtype_cd"] == "N"
    facts["nval_num"] = pd.to_numeric(facts["nval_num"], errors="coerce").where(numeric)
    return _split(to_datetime(facts, ["start_date", "end_date"]))
