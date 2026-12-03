from dataclasses import dataclass
from pathlib import Path

# Key in the .env file -> field of Settings. The keys are the same as in the DWH importer and in aktin.properties.
KEYS = {
    "username": "username",
    "password": "password",
    "connection-url": "connection_url",
    "pseudonym.salt": "pseudonym_salt",
    "pseudonym.algorithm": "pseudonym_algorithm",
    "cda.patient.root.preset": "patient_root",
    "cda.encounter.root.preset": "encounter_root",
}

# The DWH also allows an empty salt. An empty algorithm means sha1, as in the P21 script.
OPTIONAL = {"pseudonym.salt", "pseudonym.algorithm"}


@dataclass(frozen=True)
class Settings:
    """Database credentials and pseudonymization settings of the AKTIN DWH."""

    username: str
    password: str
    connection_url: str
    pseudonym_salt: str
    pseudonym_algorithm: str
    patient_root: str
    encounter_root: str


def load_settings(path: Path) -> Settings:
    """Read the settings from a .env file with key=value lines, empty lines and # comments are ignored.

    Raises ValueError if a line has no =, or if a key is missing, or empty although it is required.
    A repeated key takes the last value, as java.util.Properties in the DWH does.
    """
    values = {}
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        # Split at the first = only, a value like connection-url may contain more.
        key, separator, value = line.partition("=")
        if not separator:
            raise ValueError(f"{path}: line {number} has no '='")
        values[key.strip()] = value.strip()
    for key in KEYS:
        if key not in values:
            raise ValueError(f"{path}: missing key {key}")
        if not values[key] and key not in OPTIONAL:
            raise ValueError(f"{path}: empty key {key}")
    return Settings(**{field: values[key] for key, field in KEYS.items()})
