import re
from dataclasses import dataclass, field
from typing import Any

# Position of the entry at the start of a validator path, e.g. Bundle.entry[3].resource/*Observation/o1*/.value
ENTRY_PATH = re.compile(r"Bundle\.entry\[(\d+)\]")


def _message(issue: dict[str, Any]) -> str:
  text = issue.get("details", {}).get("text", "")
  expression = issue.get("expression", [])
  return f"{expression[0]}: {text}" if expression else text


def link_messages(bundle: dict[str, Any], outcome: dict[str, Any]) -> tuple[dict[str, list[dict[str, Any]]], list[dict[str, Any]]]:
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


def outcome_result(by_full_url: dict[str, list[dict[str, Any]]], bundle_messages: list[dict[str, Any]]) -> ValidationResult:
  """Collect the fatal and error issues of the messages linked by link_messages."""
  invalid = {full_url: errors for full_url, issues in by_full_url.items() if (errors := _errors(issues))}
  return ValidationResult(invalid=invalid, bundle_errors=_errors(bundle_messages))
