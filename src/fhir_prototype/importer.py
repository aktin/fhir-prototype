from abc import ABC, abstractmethod
from pathlib import Path

from fhir_prototype.bundle.frames import BundleFrames
from fhir_prototype.mapping.facts import MappingResult


class Importer(ABC):
  """Writes the patients, encounters and facts of one bundle to a target."""

  @abstractmethod
  def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None: ...

  def summary(self) -> dict[str, int]:
    """Numbers of the import for the summary of the CLI, label to number. Empty if the target counts nothing."""
    return {}


class CsvImporter(Importer):
  """Writes the result of each bundle as CSV files into its own subfolder."""

  def __init__(self, output_dir: str | Path) -> None:
    self._output_dir = Path(output_dir)

  def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None:
    folder = self._output_dir / Path(name).stem
    folder.mkdir(parents=True, exist_ok=True)
    frames.patients.to_csv(folder / "patients.csv", index=False)
    frames.encounters.to_csv(folder / "encounters.csv", index=False)
    result.facts.to_csv(folder / "facts.csv", index=False)
    result.unmapped.to_csv(folder / "unmapped.csv", index=False)
