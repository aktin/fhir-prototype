import zipfile
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psycopg

from fhir_prototype.bundle.bundle_index import Resource

BASE = "https://fhir.example.org"
PATIENT = {"resourceType": "Patient", "id": "p1"}
FIXTURES = Path(__file__).parent / "fixtures"
# The connection type of psycopg as the src modules use it.
Connection = psycopg.Connection[tuple[Any, ...]]


def make_encounter(**overrides: Any) -> Resource:
  encounter: Resource = {
    "resourceType": "Encounter",
    "id": "e1",
    "identifier": [{"system": "urn:eid", "value": "E-1"}],
    "status": "finished",
    "class": {"code": "IMP"},
    "subject": {"reference": f"{BASE}/Patient/p1"},
    "period": {
      "start": "2024-01-15T09:00:00+01:00",
      "end": "2024-01-19T12:00:00+01:00",
    },
  }
  encounter.update(overrides)
  return encounter


ENCOUNTER = make_encounter()


def make_observation(**overrides: Any) -> Resource:
  observation: Resource = {
    "resourceType": "Observation",
    "id": "o1",
    "meta": {"profile": ["https://example.org/StructureDefinition/heartrate"]},
    "status": "final",
    "code": {"coding": [{"system": "http://loinc.org", "code": "8867-4"}]},
    "subject": {"reference": f"{BASE}/Patient/p1"},
    "encounter": {"reference": f"{BASE}/Encounter/e1"},
    "effectiveDateTime": "2024-01-15T09:00:00+01:00",
    "valueQuantity": {"value": 80, "unit": "/min", "code": "/min"},
  }
  observation.update(overrides)
  return observation


def make_bundle(*resources: Resource) -> Resource:
  """Wrap resources into a collection bundle, fullUrl = BASE/Type/id."""
  bundle: dict[str, Any] = {"resourceType": "Bundle", "type": "collection", "entry": []}
  for resource in resources:
    bundle["entry"].append(
      {
        "fullUrl": f"{BASE}/{resource['resourceType']}/{resource['id']}",
        "resource": resource,
      }
    )
  return bundle


def make_procedure(**overrides: Any) -> Resource:
  procedure: Resource = {
    "resourceType": "Procedure",
    "id": "pr1",
    "meta": {"profile": ["https://example.org/StructureDefinition/ventilation"]},
    "status": "in-progress",
    "code": {"coding": [{"system": "http://snomed.info/sct", "code": "1149092001"}]},
    "subject": {"reference": f"{BASE}/Patient/p1"},
    "encounter": {"reference": f"{BASE}/Encounter/e1"},
    "performedPeriod": {"start": "2024-01-15T10:00:00+01:00"},
  }
  procedure.update(overrides)
  return procedure


def write_zip(path: Path, entries: Mapping[str, str | bytes]) -> Path:
  with zipfile.ZipFile(path, "w") as archive:
    for name, content in entries.items():
      archive.writestr(name, content)
  return path
