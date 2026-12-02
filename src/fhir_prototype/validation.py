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


def outcome_result(
    by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]
) -> ValidationResult:
    """Collect the fatal and error issues of the messages linked by link_messages."""
    invalid = {full_url: errors for full_url, issues in by_full_url.items() if (errors := _errors(issues))}
    return ValidationResult(invalid=invalid, bundle_errors=_errors(bundle_messages))


class ValidationReporter(ABC):
    """Writes the messages of a validator, linked to their resources by link_messages."""

    @abstractmethod
    def report(
        self, name: str, by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]
    ) -> None: ...


# Information messages are logged with INFO, so they are hidden unless the log level is lowered.
LOG_LEVELS = {"fatal": logging.ERROR, "error": logging.ERROR, "warning": logging.WARNING}


def _line(name: str, where: str, issue: dict[str, Any]) -> str:
    severity = issue.get("severity", "")
    text = issue.get("details", {}).get("text", "")
    path = (issue.get("expression") or issue.get("location") or [""])[0]
    return f"{name}: {severity} {where} {path}: {text}" if path else f"{name}: {severity} {where}: {text}"


class ConsoleReporter(ValidationReporter):
    """Writes one log line per message, with the log level of its severity."""

    def report(
        self, name: str, by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]
    ) -> None:
        linked = [(full_url, issue) for full_url, issues in by_full_url.items() for issue in issues]
        for where, issue in linked + [("bundle", issue) for issue in bundle_messages]:
            logger.log(LOG_LEVELS.get(issue.get("severity", ""), logging.INFO), "%s", _line(name, where, issue))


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
                raise RuntimeError(
                    f"FHIR validator wrote no result (exit code {completed.returncode}): {completed.stderr}"
                )
            outcome = json.loads(outcome_file.read_text(encoding="utf-8"))
        # The positions in the paths refer to the validated bundle, so link the messages to the selected one.
        linked = link_messages(selected, outcome)
        self.reporter.report(name, *linked)
        return outcome_result(*linked)
