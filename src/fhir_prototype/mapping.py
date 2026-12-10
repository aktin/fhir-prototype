import json
from pathlib import Path

MAPPING_PATH = Path(__file__).parent / "icu_mapping.json"


def load_mapping() -> dict[str, dict]:
    """Load the rules that translate FHIR profiles into i2b2 facts: profile URL to concept and modifiers."""
    return json.loads(MAPPING_PATH.read_text(encoding="utf-8"))
