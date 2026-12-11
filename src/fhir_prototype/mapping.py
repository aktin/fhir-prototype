import json
from pathlib import Path
from typing import Any

MAPPING_PATH = Path(__file__).parent / "icu_mapping.json"


def load_mapping() -> dict[str, dict[str, Any]]:
  """Load the rules that translate FHIR profiles into i2b2 facts: profile URL to concept and modifiers."""
  mapping: dict[str, dict[str, Any]] = json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
  return mapping
