import json
from pathlib import Path
from typing import NotRequired, TypedDict

MAPPING_PATH = Path(__file__).parent / "icu_mapping.json"


# A value that starts with @ is a FHIRPath expression on the resource, any other value is a constant.
class Concept(TypedDict):
  """The fact of a resource: concept_cd and the expressions for its columns."""

  concept_cd: str | None
  start_date: NotRequired[str]
  end_date: NotRequired[str]
  valtype_cd: NotRequired[str]
  tval_char: NotRequired[str]
  nval_num: NotRequired[str]
  units_cd: NotRequired[str]
  # The unit a numeric value must have, a fact with another unit goes to unmapped.
  expected_unit: NotRequired[str]


class Modifier(TypedDict):
  """A modifier row of the fact, its name is the modifier_cd."""

  valtype_cd: str
  tval_char: NotRequired[str]
  nval_num: NotRequired[str]
  units_cd: NotRequired[str]


class Rule(TypedDict):
  """How the resources of one profile become a fact with modifiers."""

  concept: Concept
  modifiers: NotRequired[dict[str, Modifier]]
  # The rule only applies to resources whose device has this category.
  device_category: NotRequired[str]


# Profile URL to its rule.
Rules = dict[str, Rule]


def load_mapping() -> Rules:
  """Load the rules that translate FHIR profiles into i2b2 facts: profile URL to concept and modifiers."""
  # The JSON is not checked against the types, mypy trusts this annotation.
  mapping: Rules = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
  return mapping
