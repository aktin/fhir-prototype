import json
import logging
import re
import shutil
import subprocess
import tempfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# No profile in the mapping, validated against FHIR R4 core.
CORE_TYPES = {"Patient", "Encounter"}

# Position of the entry at the start of a validator path, e.g. Bundle.entry[3].resource/*Observation/o1*/.value
ENTRY_PATH = re.compile(r"Bundle\.entry\[(\d+)\]")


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


def _message(issue: dict[str, Any]) -> str:
    text = issue.get("details", {}).get("text", "")
    expression = issue.get("expression", [])
    return f"{expression[0]}: {text}" if expression else text


def link_messages(
    bundle: dict[str, Any], outcome: dict[str, Any]
) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
    """Group the issues of an OperationOutcome by the fullUrl of their entry, the rest belongs to the bundle.

    The positions in the paths refer to the bundle that was validated, so pass exactly that bundle.
    """
    by_full_url: dict[str, list[dict[str, Any]]] = {}
    bundle_messages = []
    for issue in outcome.get("issue", []):
        # The HL7 validator fills expression, older validators only the deprecated location.
        path = (issue.get("expression") or issue.get("location") or [""])[0]
        match = ENTRY_PATH.match(path)
        # fullUrl is optional in FHIR, such an entry is rejected later by BundleIndex.
        full_url = bundle["entry"][int(match.group(1))].get("fullUrl") if match else None
        if full_url:
            by_full_url.setdefault(full_url, []).append(issue)
        else:
            bundle_messages.append(issue)
    return by_full_url, bundle_messages


@dataclass(frozen=True)
class ValidationResult:
    """Errors found by a validator: per fullUrl of an invalid resource, and for the bundle itself."""

    invalid: dict[str, list[str]] = field(default_factory=dict)
    bundle_errors: list[str] = field(default_factory=list)


def _errors(issues: list[dict[str, Any]]) -> list[str]:
    return [_message(issue) for issue in issues if issue.get("severity") in ("fatal", "error")]


def outcome_result(bundle: dict[str, Any], outcome: dict[str, Any]) -> ValidationResult:
    """Log the warnings of a validator OperationOutcome and collect its fatal and error issues.

    The positions in the paths refer to the bundle that was validated, so pass exactly that bundle.
    """
    for issue in outcome.get("issue", []):
        if issue.get("severity") == "warning":
            logger.warning(_message(issue))
    by_full_url, bundle_messages = link_messages(bundle, outcome)
    invalid = {full_url: errors for full_url, issues in by_full_url.items() if (errors := _errors(issues))}
    return ValidationResult(invalid=invalid, bundle_errors=_errors(bundle_messages))


class BundleValidator(ABC):
    """Finds the invalid resources of a FHIR bundle and the errors of the bundle itself."""

    @abstractmethod
    def validate(self, bundle: dict[str, Any]) -> ValidationResult: ...


class NoValidation(BundleValidator):
    """Placeholder that accepts every bundle until the external validation is available."""

    def validate(self, bundle: dict[str, Any]) -> ValidationResult:
        return ValidationResult()


class HapiValidator(BundleValidator):
    """Validates bundles locally with the HL7 FHIR validator, without a terminology server."""

    def __init__(
        self, profiles: set[str], java: str, jar: Path, ig: Path, fhir_home: Path, timeout: float = 600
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

    def validate(self, bundle: dict[str, Any]) -> ValidationResult:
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
                raise RuntimeError(
                    f"FHIR validator wrote no result (exit code {completed.returncode}): {completed.stderr}"
                )
            return outcome_result(selected, json.loads(outcome_file.read_text(encoding="utf-8")))
