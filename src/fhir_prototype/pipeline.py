import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fhir_prototype.bundle.bundle_index import BundleIndex
from fhir_prototype.bundle.bundle_loader import count_bundle_entries, load_zip
from fhir_prototype.bundle.dates import parse_dates
from fhir_prototype.bundle.errors import InvalidBundleError, UnresolvedReferenceError
from fhir_prototype.bundle.frames import bundle_to_frames
from fhir_prototype.importer import Importer
from fhir_prototype.mapping.facts import build_facts
from fhir_prototype.mapping.mapping import load_mapping
from fhir_prototype.validation.result import ValidationResult
from fhir_prototype.validation.validator import BundleValidator, NoValidation

logger = logging.getLogger(__name__)

# Every fact references them, so the bundle cannot be imported without them.
REQUIRED_TYPES = {"Patient", "Encounter"}


@dataclass
class ImportStats:
  """Numbers of one run over a ZIP file, for the summary at the end of the import."""

  bundles_in_zip: int = 0
  bundles_imported: int = 0
  bundles_skipped: int = 0
  resources_dropped: int = 0
  unmapped_rows: int = 0


def _drop_invalid(name: str, bundle: dict[str, Any], validation: ValidationResult) -> dict[str, Any]:
  """Return a copy of the bundle without its invalid resources, log a warning for each of them.

  Raises InvalidBundleError if the bundle itself, its Patient or its Encounter is invalid.
  """
  if validation.bundle_errors:
    raise InvalidBundleError(f"{name}: {'; '.join(validation.bundle_errors)}")
  entries = bundle.get("entry", [])
  invalid = [entry for entry in entries if entry.get("fullUrl") in validation.invalid]
  # Check all invalid resources first, so that no drop is logged for a bundle that is skipped.
  for entry in invalid:
    resource_type = entry.get("resource", {}).get("resourceType")
    if resource_type in REQUIRED_TYPES:
      errors = "; ".join(validation.invalid[entry["fullUrl"]])
      raise InvalidBundleError(f"{name}: invalid {resource_type} {entry['fullUrl']}: {errors}")
  for entry in invalid:
    logger.warning("Dropping %s from %s: %s", entry["fullUrl"], name, "; ".join(validation.invalid[entry["fullUrl"]]))
  return {**bundle, "entry": [entry for entry in entries if entry.get("fullUrl") not in validation.invalid]}


def _run_bundle(
  name: str,
  bundle: dict[str, Any],
  importer: Importer,
  validator: BundleValidator,
  mapping: dict[str, dict[str, Any]],
  stats: ImportStats,
) -> None:
  """Run all steps for one bundle and hand the result to the importer.

  stats only changes once the importer has written the bundle, so a failed bundle adds nothing.
  """
  kept = _drop_invalid(name, bundle, validator.validate(name, bundle))
  index = BundleIndex(kept)
  frames = parse_dates(bundle_to_frames(index))
  result = build_facts(index, mapping)
  importer.write(name, frames, result)
  stats.resources_dropped += len(bundle.get("entry", [])) - len(kept["entry"])
  stats.unmapped_rows += len(result.unmapped)


def run(
  zip_path: str | Path,
  importer: Importer,
  validator: BundleValidator = NoValidation(),
  mapping: dict[str, dict[str, Any]] | None = None,
) -> ImportStats:
  """Run the pipeline for every bundle in a ZIP file and return its stats.

  Without a mapping the one of the package is loaded. Bundles that fail are skipped with a warning.
  Raises InvalidBundleError if no bundle could be processed.
  """
  # None and not load_mapping() as default: the default would be read at import time and shared by all calls.
  if mapping is None:
    mapping = load_mapping()
  bundles = load_zip(zip_path)
  stats = ImportStats(bundles_in_zip=count_bundle_entries(zip_path))
  # Entries that load_zip skipped as broken JSON are skipped bundles too.
  stats.bundles_skipped = stats.bundles_in_zip - len(bundles)
  for name, bundle in bundles.items():
    try:
      _run_bundle(name, bundle, importer, validator, mapping, stats)
    except (InvalidBundleError, UnresolvedReferenceError) as e:
      logger.warning("Skipping bundle %s: %s", name, e)
      stats.bundles_skipped += 1
    else:
      stats.bundles_imported += 1

  if stats.bundles_imported == 0:
    raise InvalidBundleError(f"{zip_path}: no bundle could be processed")
  return stats
