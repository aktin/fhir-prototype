import re
from pathlib import Path

import pytest

from fhir_prototype.settings import Settings, load_settings

ROOT = Path(__file__).parents[1]

COMPLETE = """\
username=i2b2crcdata
password=demouser
connection-url=jdbc:postgresql://localhost:5432/aktin?searchPath=i2b2crcdata
pseudonym.salt=s3cr3t
pseudonym.algorithm=SHA-1
cda.patient.root.preset=1.2.276.0.76.4.8
cda.encounter.root.preset=1.2.276.0.76.3.87686
"""

EXPECTED = Settings(
  username="i2b2crcdata",
  password="demouser",
  connection_url="jdbc:postgresql://localhost:5432/aktin?searchPath=i2b2crcdata",
  pseudonym_salt="s3cr3t",
  pseudonym_algorithm="SHA-1",
  patient_root="1.2.276.0.76.4.8",
  encounter_root="1.2.276.0.76.3.87686",
)

KEYS = [line.split("=", 1)[0] for line in COMPLETE.splitlines()]


def _write(tmp_path: Path, text: str) -> Path:
  path = tmp_path / ".env"
  path.write_text(text, encoding="utf-8")
  return path


def _replace(key: str, line: str) -> str:
  return "".join(f"{line}\n" if old.startswith(f"{key}=") else f"{old}\n" for old in COMPLETE.splitlines())


def test_load_settings_reads_all_keys(tmp_path: Path) -> None:
  assert load_settings(_write(tmp_path, COMPLETE)) == EXPECTED


def test_load_settings_keeps_equal_signs_in_the_value(tmp_path: Path) -> None:
  text = _replace("connection-url", "connection-url=jdbc:postgresql://db:5432/aktin?searchPath=i2b2crcdata&ssl=true")

  settings = load_settings(_write(tmp_path, text))

  assert settings.connection_url == "jdbc:postgresql://db:5432/aktin?searchPath=i2b2crcdata&ssl=true"


def test_load_settings_ignores_comments_empty_lines_and_spaces(tmp_path: Path) -> None:
  text = "# database of the AKTIN DWH\n\n" + "".join(
    f"  {key} = {value}  \n\n" for key, value in (line.split("=", 1) for line in COMPLETE.splitlines())
  )

  assert load_settings(_write(tmp_path, text)) == EXPECTED


def test_load_settings_allows_an_empty_salt(tmp_path: Path) -> None:
  settings = load_settings(_write(tmp_path, _replace("pseudonym.salt", "pseudonym.salt=")))

  assert settings.pseudonym_salt == ""


@pytest.mark.parametrize("key", KEYS)
def test_load_settings_names_a_missing_key(tmp_path: Path, key: str) -> None:
  path = _write(tmp_path, _replace(key, "# removed"))

  with pytest.raises(ValueError, match=re.escape(f"missing key {key}")):
    load_settings(path)


def test_load_settings_allows_an_empty_algorithm(tmp_path: Path) -> None:
  # The P21 script then uses sha1, see fhir_prototype.i2b2.pseudonym.
  settings = load_settings(_write(tmp_path, _replace("pseudonym.algorithm", "pseudonym.algorithm=")))

  assert settings.pseudonym_algorithm == ""


@pytest.mark.parametrize("key", [key for key in KEYS if key not in {"pseudonym.salt", "pseudonym.algorithm"}])
def test_load_settings_names_an_empty_key(tmp_path: Path, key: str) -> None:
  path = _write(tmp_path, _replace(key, f"{key}="))

  with pytest.raises(ValueError, match=re.escape(f"empty key {key}")):
    load_settings(path)


def test_load_settings_takes_the_last_value_of_a_repeated_key(tmp_path: Path) -> None:
  # As java.util.Properties, which the DWH uses for aktin.properties.
  settings = load_settings(_write(tmp_path, COMPLETE + "username=other\n"))

  assert settings.username == "other"


def test_load_settings_names_the_line_without_equal_sign(tmp_path: Path) -> None:
  # Without the check, "pseudonym.salt" alone would silently give an empty salt.
  path = _write(tmp_path, _replace("pseudonym.salt", "pseudonym.salt"))

  with pytest.raises(ValueError, match=re.escape("line 4 has no '='")):
    load_settings(path)


def test_env_example_contains_all_keys() -> None:
  # Raises if a key is missing or a required one is empty.
  load_settings(ROOT / ".env.example")
