import base64
import hashlib

from fhir_prototype.settings import Settings

# The P21 script uses sha1 when pseudonym.algorithm is empty.
DEFAULT_ALGORITHM = "sha1"


def anonymize(root: str, extension: str, salt: str, algorithm: str) -> str:
    """Hash an ID with its root as the AKTIN DWH does, like OneWayAnonymizer of the P21 script.

    The text root/extension, with the salt in front if there is one, is hashed and encoded as URL safe Base64.
    algorithm is a Java name like SHA-256 or a Python name like sha256, an empty one means sha1.
    Raises ValueError if the algorithm is unknown.
    """
    # Java name to Python name, as in the P21 script: SHA-256 -> sha256.
    name = (algorithm or DEFAULT_ALGORITHM).replace("-", "").replace("/", "_").lower()
    try:
        digest = hashlib.new(name)
    except ValueError as error:
        raise ValueError(f"unknown pseudonym.algorithm {algorithm!r}") from error
    # SHAKE has no fixed length, digest() would need one. Java's MessageDigest does not offer it either.
    if digest.digest_size == 0:
        raise ValueError(f"unsupported pseudonym.algorithm {algorithm!r}, it has no fixed length")
    composite = f"{root}/{extension}"
    if salt:
        composite = salt + composite
    digest.update(composite.encode("utf-8"))
    return base64.urlsafe_b64encode(digest.digest()).decode("ascii")


def patient_ide(settings: Settings, patient_id: str) -> str:
    """Pseudonymize a patient ID, the identifier.value of the Patient, with the patient root of the settings."""
    return anonymize(settings.patient_root, patient_id, settings.pseudonym_salt, settings.pseudonym_algorithm)


def encounter_ide(settings: Settings, encounter_id: str) -> str:
    """Pseudonymize an encounter ID, the identifier.value of the Encounter, with the encounter root of the settings."""
    return anonymize(settings.encounter_root, encounter_id, settings.pseudonym_salt, settings.pseudonym_algorithm)
