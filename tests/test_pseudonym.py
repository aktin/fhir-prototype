import pytest

from fhir_prototype.i2b2.pseudonym import anonymize, encounter_ide, patient_ide
from fhir_prototype.settings import Settings

PATIENT_ROOT = "1.2.276.0.76.4.8"
ENCOUNTER_ROOT = "1.2.276.0.76.3.87686"

SETTINGS = Settings(
  username="i2b2crcdata",
  password="secret",
  connection_url="jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata",
  pseudonym_salt="s3cr3t",
  pseudonym_algorithm="SHA-1",
  patient_root=PATIENT_ROOT,
  encounter_root=ENCOUNTER_ROOT,
)


# Expected values were computed once with OneWayAnonymizer of the P21 script
# (github.com/aktin/p21-script, src/p21import.py at 959f406), which hashes like the AKTIN DWH.
@pytest.mark.parametrize(
  ("algorithm", "root", "extension", "salt", "expected"),
  [
    ("SHA-1", PATIENT_ROOT, "P-0987665", "s3cr3t", "2XX4CQC81blQNdQGPTyMZ3gqzgE="),
    ("SHA-1", PATIENT_ROOT, "P-0987665", "", "gsUcWZzFid5y89NtH_sNLWsgj_k="),
    ("SHA-256", PATIENT_ROOT, "P-0987665", "s3cr3t", "EcfU98I_e6uSK9pj2dyYA6n-WcsGCXO-ecPH2kXeUfc="),
    ("SHA-1", ENCOUNTER_ROOT, "E-76544333", "s3cr3t", "7xdaLEm2nBJGkAbOCUAdTepOuls="),
    ("SHA-256", ENCOUNTER_ROOT, "E-76544333", "", "6r2bUm2u_jnJqzVDr1eLxV6WnbdYW-GnMUNUsv0vmdM="),
    # The Python name of the algorithm works too, as in the P21 script.
    ("sha1", PATIENT_ROOT, "P-0987665", "", "gsUcWZzFid5y89NtH_sNLWsgj_k="),
  ],
)
def test_anonymize_hashes_like_the_p21_script(algorithm: str, root: str, extension: str, salt: str, expected: str) -> None:
  assert anonymize(root, extension, salt, algorithm) == expected


def test_anonymize_uses_sha1_without_algorithm() -> None:
  assert anonymize(PATIENT_ROOT, "P-0987665", "", "") == "gsUcWZzFid5y89NtH_sNLWsgj_k="


# SHAKE is known to hashlib, but has no fixed length, so digest() would need one.
@pytest.mark.parametrize("algorithm", ["MD-42", "SHAKE-128", "shake_256"])
def test_anonymize_names_an_unknown_algorithm(algorithm: str) -> None:
  with pytest.raises(ValueError, match="pseudonym.algorithm"):
    anonymize(PATIENT_ROOT, "P-0987665", "", algorithm)


def test_patient_ide_uses_the_patient_root() -> None:
  assert patient_ide(SETTINGS, "P-0987665") == "2XX4CQC81blQNdQGPTyMZ3gqzgE="


def test_encounter_ide_uses_the_encounter_root() -> None:
  assert encounter_ide(SETTINGS, "E-76544333") == "7xdaLEm2nBJGkAbOCUAdTepOuls="


def test_patient_and_encounter_with_the_same_id_get_different_hashes() -> None:
  assert patient_ide(SETTINGS, "4711") != encounter_ide(SETTINGS, "4711")
