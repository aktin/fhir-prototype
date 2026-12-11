import pytest

from fhir_prototype.bundle.bundle_index import BundleIndex, Resource
from fhir_prototype.bundle.bundle_loader import load_bundle
from fhir_prototype.mapping.facts import _profile, _resolve, _rule_of
from fhir_prototype.mapping.mapping import load_mapping
from helpers import FIXTURES

FIXTURE_NAMES = ["bundle_min.json", "bundle_max_1.json", "bundle_max_2.json"]
ICU = "https://www.medizininformatik-initiative.de/fhir/ext/modul-icu/StructureDefinition/"
# Profiles without a concept yet: their resources stay in unmapped (see decisions.md).
WITHOUT_CONCEPT = {
  ICU + "mii-pr-icu-score-zopa",
  ICU + "mii-pr-icu-vent-positiv-endexspiratorischer-druck",
  ICU + "mii-pr-icu-vent-mittlerer-beatmungsdruck",
}


def fact_resources(index: BundleIndex) -> list[Resource]:
  return index.of_type("Observation") + index.of_type("Procedure")


def test_load_mapping_returns_one_rule_per_profile() -> None:
  mapping = load_mapping()

  assert len(mapping) == 26
  for rule in mapping.values():
    assert set(rule) <= {"device_category", "concept", "modifiers"}
    assert rule["concept"]["concept_cd"]
    assert rule["concept"]["start_date"].startswith("@")


def test_mapping_has_no_rule_for_profiles_without_concept() -> None:
  assert not WITHOUT_CONCEPT & set(load_mapping())


@pytest.mark.parametrize(
  "profile, modifiers",
  [
    ("mii-pr-icu-score-rass", ["fhirVersion", "answerCode", "codeVersion"]),
    ("mii-pr-icu-score-visuelle-analogskala", ["fhirVersion", "altCode:SNOMED"]),
  ],
)
def test_mapping_gives_rass_and_vas_the_modifiers_of_the_team_example(profile: str, modifiers: list[str]) -> None:
  assert list(load_mapping()[ICU + profile]["modifiers"]) == modifiers


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_mapping_covers_all_fact_resources_in_fixtures(fixture: str) -> None:
  index = BundleIndex(load_bundle(FIXTURES / fixture))
  mapping = load_mapping()

  for resource in fact_resources(index):
    if _rule_of(resource, index, mapping)["concept"]["concept_cd"] is None:
      # Without a rule: a profile without concept, or the pressure difference measured by a device.
      assert _profile(resource) in WITHOUT_CONCEPT | {ICU + "mii-pr-icu-vent-druckdifferenz-beatmung"}


@pytest.mark.parametrize("fixture", FIXTURE_NAMES)
def test_mapping_expressions_find_start_and_value_in_fixtures(fixture: str) -> None:
  index = BundleIndex(load_bundle(FIXTURES / fixture))
  mapping = load_mapping()

  for resource in fact_resources(index):
    concept = _rule_of(resource, index, mapping)["concept"]
    if concept["concept_cd"] is None:
      continue
    assert _resolve(resource, concept["start_date"]) is not None
    if concept.get("valtype_cd") == "N":
      assert _resolve(resource, concept["nval_num"]) is not None
