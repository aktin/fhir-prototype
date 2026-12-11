import json
import logging
from pathlib import Path
from typing import Any

import pandas as pd
import pytest

from fhir_prototype.bundle.errors import InvalidBundleError
from fhir_prototype.bundle.frames import BundleFrames
from fhir_prototype.importer import CsvImporter, Importer
from fhir_prototype.mapping.facts import MappingResult
from fhir_prototype.pipeline import ImportStats, run
from fhir_prototype.validation.result import ValidationResult
from fhir_prototype.validation.validator import BundleValidator
from helpers import BASE, ENCOUNTER, FIXTURES, PATIENT, make_bundle, make_encounter, make_observation, write_zip

FIXTURE_NAMES = ["bundle_min.json", "bundle_max_1.json", "bundle_max_2.json"]


class RecordingImporter(Importer):
  def __init__(self) -> None:
    self.calls: list[tuple[str, BundleFrames, MappingResult]] = []

  def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None:
    self.calls.append((name, frames, result))


class RecordingValidator(BundleValidator):
  def __init__(self) -> None:
    self.seen: list[str] = []

  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    self.seen.append(name)
    return ValidationResult()


class RejectAll(BundleValidator):
  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    return ValidationResult(bundle_errors=["rejected"])


class FixedValidator(BundleValidator):
  """Returns the same result for every bundle, fullUrls that are not in a bundle do not matter."""

  def __init__(self, result: ValidationResult) -> None:
    self.result = result

  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    return self.result


def _fixture_zip(tmp_path: Path) -> Path:
  entries = {name: (FIXTURES / name).read_text(encoding="utf-8") for name in FIXTURE_NAMES}
  return write_zip(tmp_path / "delivery.zip", entries)


def test_run_hands_every_bundle_to_importer(tmp_path: Path) -> None:
  importer = RecordingImporter()

  run(_fixture_zip(tmp_path), importer)

  assert [name for name, _, _ in importer.calls] == sorted(FIXTURE_NAMES)


def test_run_translates_with_the_given_mapping(tmp_path: Path) -> None:
  importer = RecordingImporter()

  run(_zip(tmp_path, "bundle_min.json"), importer, mapping={})

  [(_, _, result)] = importer.calls
  # Without rules no resource has a concept, so all of them are unmapped.
  assert result.facts.empty
  assert not result.unmapped.empty
  assert set(result.unmapped["reason"]) == {"no concept in mapping"}


def test_run_writes_one_subfolder_per_bundle(tmp_path: Path) -> None:
  output = tmp_path / "output"

  run(_fixture_zip(tmp_path), CsvImporter(output))

  for name in FIXTURE_NAMES:
    for file in ["patients.csv", "encounters.csv", "facts.csv", "unmapped.csv"]:
      assert (output / name.removesuffix(".json") / file).exists()
  facts = pd.read_csv(output / "bundle_min" / "facts.csv")
  assert len(facts) == 61
  assert facts["concept_cd"].notna().all()


def test_run_skips_bundle_with_unresolved_reference(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  broken = make_bundle(
    PATIENT,
    make_encounter(subject={"reference": f"{BASE}/Patient/missing"}),
    make_observation(encounter={"reference": f"{BASE}/Encounter/missing"}),
  )
  path = write_zip(
    tmp_path / "delivery.zip",
    {
      "broken.json": json.dumps(broken),
      "bundle_min.json": (FIXTURES / "bundle_min.json").read_text(encoding="utf-8"),
    },
  )
  importer = RecordingImporter()

  run(path, importer)

  assert [name for name, _, _ in importer.calls] == ["bundle_min.json"]
  assert len(caplog.records) == 1
  assert "broken.json" in caplog.records[0].getMessage()


def test_run_calls_validator_for_every_bundle(tmp_path: Path) -> None:
  validator = RecordingValidator()

  run(_fixture_zip(tmp_path), RecordingImporter(), validator=validator)

  assert validator.seen == sorted(FIXTURE_NAMES)


def test_run_fails_when_no_bundle_could_be_processed(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  importer = RecordingImporter()

  with pytest.raises(InvalidBundleError, match="no bundle could be processed"):
    run(_fixture_zip(tmp_path), importer, validator=RejectAll())

  assert importer.calls == []
  assert len(caplog.records) == 3


RASS = "https://fhir.example.org/Observation/icu-rass-8e8c3cbd8f5b"


def _zip(tmp_path: Path, *names: str) -> Path:
  entries = {name: (FIXTURES / name).read_text(encoding="utf-8") for name in names}
  return write_zip(tmp_path / "delivery.zip", entries)


def _full_url(resource_type: str) -> str:
  bundle = json.loads((FIXTURES / "bundle_min.json").read_text(encoding="utf-8"))
  full_url: str = next(e["fullUrl"] for e in bundle["entry"] if e["resource"]["resourceType"] == resource_type)
  return full_url


def test_run_drops_invalid_resource_and_keeps_the_other_facts(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  validator = FixedValidator(ValidationResult(invalid={RASS: ["Bundle.entry[3].resource: slice not found"]}))
  importer = RecordingImporter()

  run(_zip(tmp_path, "bundle_min.json"), importer, validator=validator)

  [(_, _, result)] = importer.calls
  # One RASS less: its row and its 3 modifier rows.
  assert len(result.facts) == 57
  assert "icu-rass-8e8c3cbd8f5b" not in set(result.facts["resource_id"])
  assert [r.levelno for r in caplog.records] == [logging.WARNING]
  message = caplog.records[0].getMessage()
  assert "bundle_min.json" in message
  assert RASS in message
  assert "slice not found" in message


@pytest.mark.parametrize("resource_type", ["Patient", "Encounter"])
def test_run_skips_bundle_with_invalid_patient_or_encounter(tmp_path: Path, caplog: pytest.LogCaptureFixture, resource_type: str) -> None:
  full_url = _full_url(resource_type)
  validator = FixedValidator(ValidationResult(invalid={full_url: ["identifier missing"]}))
  importer = RecordingImporter()

  run(_zip(tmp_path, "bundle_min.json", "bundle_max_1.json"), importer, validator=validator)

  assert [name for name, _, _ in importer.calls] == ["bundle_max_1.json"]
  assert len(caplog.records) == 1
  message = caplog.records[0].getMessage()
  assert "bundle_min.json" in message
  assert full_url in message
  assert "identifier missing" in message


def test_run_skips_bundle_with_invalid_encounter_without_dropping_anything(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  # The Observation comes before the Encounter, so a drop could be logged before the bundle is skipped.
  bundle = make_bundle(PATIENT, make_observation(id="o1"), ENCOUNTER)
  path = write_zip(
    tmp_path / "delivery.zip",
    {
      "broken.json": json.dumps(bundle),
      "bundle_min.json": (FIXTURES / "bundle_min.json").read_text(encoding="utf-8"),
    },
  )
  invalid = {f"{BASE}/Observation/o1": ["slice not found"], f"{BASE}/Encounter/e1": ["status missing"]}
  importer = RecordingImporter()

  run(path, importer, validator=FixedValidator(ValidationResult(invalid=invalid)))

  assert [name for name, _, _ in importer.calls] == ["bundle_min.json"]
  assert [r.getMessage() for r in caplog.records] == [
    f"Skipping bundle broken.json: broken.json: invalid Encounter {BASE}/Encounter/e1: status missing"
  ]


def test_run_skips_bundle_with_bundle_error(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
  validator = FixedValidator(ValidationResult(bundle_errors=["bundle type not allowed"]))

  with pytest.raises(InvalidBundleError, match="no bundle could be processed"):
    run(_zip(tmp_path, "bundle_min.json"), RecordingImporter(), validator=validator)

  assert len(caplog.records) == 1
  assert "bundle_min.json" in caplog.records[0].getMessage()
  assert "bundle type not allowed" in caplog.records[0].getMessage()


def test_run_without_invalid_resources_matches_run_without_validation(tmp_path: Path) -> None:
  path = _zip(tmp_path, "bundle_min.json")
  validated, unvalidated = RecordingImporter(), RecordingImporter()

  run(path, validated, validator=FixedValidator(ValidationResult()))
  run(path, unvalidated)

  pd.testing.assert_frame_equal(validated.calls[0][2].facts, unvalidated.calls[0][2].facts)
  pd.testing.assert_frame_equal(validated.calls[0][2].unmapped, unvalidated.calls[0][2].unmapped)


class RejectNamed(BundleValidator):
  """Rejects the bundle with the given name, accepts all others."""

  def __init__(self, name: str) -> None:
    self.name = name

  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    return ValidationResult(bundle_errors=["rejected"] if name == self.name else [])


def test_run_returns_stats_of_imported_bundles(tmp_path: Path) -> None:
  stats = run(_fixture_zip(tmp_path), RecordingImporter())

  # Unmapped rows: 10 in bundle_min.json, 40 in each bundle_max_*.json.
  assert stats == ImportStats(bundles_in_zip=3, bundles_imported=3, bundles_skipped=0, resources_dropped=0, unmapped_rows=90)


def test_run_counts_skipped_bundles(tmp_path: Path) -> None:
  zip_path = _zip(tmp_path, "bundle_min.json", "bundle_max_1.json")

  stats = run(zip_path, RecordingImporter(), validator=RejectNamed("bundle_max_1.json"))

  # The skipped bundle adds no unmapped rows.
  assert stats == ImportStats(bundles_in_zip=2, bundles_imported=1, bundles_skipped=1, resources_dropped=0, unmapped_rows=10)


def test_run_counts_dropped_resources(tmp_path: Path) -> None:
  validator = FixedValidator(ValidationResult(invalid={RASS: ["Bundle.entry[3].resource: slice not found"]}))

  stats = run(_zip(tmp_path, "bundle_min.json"), RecordingImporter(), validator=validator)

  assert stats == ImportStats(bundles_in_zip=1, bundles_imported=1, bundles_skipped=0, resources_dropped=1, unmapped_rows=10)


def test_run_counts_broken_json_as_skipped_bundle(tmp_path: Path) -> None:
  bundle_min = (FIXTURES / "bundle_min.json").read_text(encoding="utf-8")
  zip_path = write_zip(tmp_path / "delivery.zip", {"broken.json": '{"resourceType": "Bundle", ', "bundle_min.json": bundle_min})

  stats = run(zip_path, RecordingImporter())

  # load_zip skips the broken entry before run sees it, it still counts as a bundle of the ZIP.
  assert stats == ImportStats(bundles_in_zip=2, bundles_imported=1, bundles_skipped=1, resources_dropped=0, unmapped_rows=10)
