import json
import logging
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from fhir_prototype.validation.reporter import ConsoleReporter, ValidationReporter
from fhir_prototype.validation.result import ValidationResult, link_messages, outcome_result

logger = logging.getLogger(__name__)

# No profile in the mapping, validated against FHIR R4 core.
CORE_TYPES = {"Patient", "Encounter"}


def select_resources(bundle: dict[str, Any], profiles: set[str]) -> tuple[dict[str, Any], int]:
  """Return a copy of the bundle with only the resources to validate, and the number of ignored resources."""
  kept = []
  for entry in bundle.get("entry", []):
    resource = entry.get("resource", {})
    # A canonical in meta.profile may carry a version (url|version), the mapping has none.
    own = {url.split("|")[0] for url in resource.get("meta", {}).get("profile", [])}
    if resource.get("resourceType") in CORE_TYPES or profiles & own:
      kept.append(entry)
  return {**bundle, "entry": kept}, len(bundle.get("entry", [])) - len(kept)


class BundleValidator(ABC):
  """Finds the invalid resources of a FHIR bundle and the errors of the bundle itself."""

  @abstractmethod
  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult: ...


class NoValidation(BundleValidator):
  """Placeholder that accepts every bundle until the external validation is available."""

  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    return ValidationResult()


class HapiValidator(BundleValidator):
  """Validates bundles locally with the HL7 FHIR validator, without a terminology server."""

  def __init__(
    self,
    profiles: set[str],
    java: str,
    jar: Path,
    ig: Path,
    fhir_home: Path,
    timeout: float = 600,
    reporter: ValidationReporter = ConsoleReporter(),
  ) -> None:
    if shutil.which(java) is None:
      raise FileNotFoundError(f"Java not found: {java}")
    if not jar.is_file():
      raise FileNotFoundError(f"FHIR validator not found: {jar}")
    self.profiles = profiles
    self.java = java
    self.jar = jar
    self.ig = ig
    self.fhir_home = fhir_home
    self.timeout = timeout
    self.reporter = reporter

  def validate(self, name: str, bundle: dict[str, Any]) -> ValidationResult:
    selected, ignored = select_resources(bundle, self.profiles)
    if ignored:
      logger.info("Ignored %d resources with a profile outside the mapping", ignored)
    with tempfile.TemporaryDirectory() as tmp:
      bundle_file = Path(tmp) / "bundle.json"
      outcome_file = Path(tmp) / "outcome.json"
      bundle_file.write_text(json.dumps(selected), encoding="utf-8")
      command = [
        self.java,
        f"-Duser.home={self.fhir_home}",
        "-jar",
        str(self.jar),
        str(bundle_file),
        "-version",
        "4.0.1",
        "-ig",
        str(self.ig),
        "-tx",
        "n/a",
        "-output",
        str(outcome_file),
      ]
      # Exit code 1 only means that the bundle has errors, the outcome file tells the rest.
      # A hung JVM is killed after the timeout and subprocess.TimeoutExpired is raised.
      completed = subprocess.run(command, capture_output=True, text=True, check=False, timeout=self.timeout)
      if not outcome_file.is_file():
        raise RuntimeError(f"FHIR validator wrote no result (exit code {completed.returncode}): {completed.stderr}")
      outcome = json.loads(outcome_file.read_text(encoding="utf-8"))
    # The positions in the paths refer to the validated bundle, so link the messages to the selected one.
    linked = link_messages(selected, outcome)
    self.reporter.report(name, *linked)
    return outcome_result(*linked)
