class InvalidBundleError(ValueError):
  """Raised when the input is not a usable FHIR bundle."""


class UnresolvedReferenceError(KeyError):
  """Raised when a reference points to no resource in the bundle."""
