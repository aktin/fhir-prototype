import pytest

from fhir_prototype.pseudonym import anonymize

PATIENT_ROOT = "1.2.276.0.76.4.8"
ENCOUNTER_ROOT = "1.2.276.0.76.3.87686"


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
def test_anonymize_hashes_like_the_p21_script(algorithm, root, extension, salt, expected):
    assert anonymize(root, extension, salt, algorithm) == expected


def test_anonymize_uses_sha1_without_algorithm():
    assert anonymize(PATIENT_ROOT, "P-0987665", "", "") == "gsUcWZzFid5y89NtH_sNLWsgj_k="


def test_anonymize_names_an_unknown_algorithm():
    with pytest.raises(ValueError, match="pseudonym.algorithm"):
        anonymize(PATIENT_ROOT, "P-0987665", "", "MD-42")
