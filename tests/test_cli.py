import json
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Never

import psycopg
import pytest

from fhir_prototype import cli
from fhir_prototype.bundle.frames import BundleFrames
from fhir_prototype.importer import Importer
from fhir_prototype.mapping.facts import MappingResult
from fhir_prototype.settings import Settings
from helpers import ENCOUNTER, PATIENT, make_bundle, make_observation, write_zip

ENV = """\
username=i2b2crcdata
password=demouser
connection-url=jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata
pseudonym.salt=
pseudonym.algorithm=
cda.patient.root.preset=1.2.276.0.76.4.8
cda.encounter.root.preset=1.2.276.0.76.3.87686
"""


class FakeImporter(Importer):
  """Records the settings it was opened with and the bundles it got, instead of writing to the database."""

  def __init__(self) -> None:
    self.settings: Settings | None = None
    self.names: list[str] = []

  @contextmanager
  def open(self, settings: Settings) -> Iterator[FakeImporter]:
    self.settings = settings
    yield self

  def write(self, name: str, frames: BundleFrames, result: MappingResult) -> None:
    self.names.append(name)


@pytest.fixture
def importer() -> FakeImporter:
  return FakeImporter()


@pytest.fixture
def delivery(tmp_path: Path) -> Path:
  bundle = json.dumps(make_bundle(PATIENT, ENCOUNTER, make_observation()))
  return write_zip(tmp_path / "delivery.zip", {"bundle_1.json": bundle, "bundle_2.json": bundle})


@pytest.fixture
def env(tmp_path: Path) -> Path:
  path = tmp_path / "local.env"
  path.write_text(ENV, encoding="utf-8")
  return path


def test_main_imports_all_bundles_of_zip(delivery: Path, env: Path, importer: FakeImporter) -> None:
  assert cli.main([str(delivery), "--env", str(env)], open_importer=importer.open) == 0
  assert importer.names == ["bundle_1.json", "bundle_2.json"]
  assert importer.settings is not None
  assert importer.settings.username == "i2b2crcdata"


def test_main_reads_env_of_current_directory_by_default(delivery: Path, env: Path, importer: FakeImporter, monkeypatch: pytest.MonkeyPatch) -> None:
  env.rename(env.parent / ".env")
  monkeypatch.chdir(env.parent)
  assert cli.main([str(delivery)], open_importer=importer.open) == 0
  assert importer.settings is not None
  assert importer.settings.username == "i2b2crcdata"


def test_main_rejects_missing_zip(tmp_path: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str]) -> None:
  missing = tmp_path / "missing.zip"
  with pytest.raises(SystemExit) as exit_info:
    cli.main([str(missing), "--env", str(env)], open_importer=importer.open)
  assert exit_info.value.code == 2
  assert f"ZIP file not found: {missing}" in capsys.readouterr().err
  # Nothing is opened, so no connection to the database is made.
  assert importer.settings is None


def test_main_rejects_missing_env(tmp_path: Path, delivery: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str]) -> None:
  missing = tmp_path / "missing.env"
  with pytest.raises(SystemExit) as exit_info:
    cli.main([str(delivery), "--env", str(missing)], open_importer=importer.open)
  assert exit_info.value.code == 2
  assert f"settings file not found: {missing}" in capsys.readouterr().err
  assert importer.settings is None


def test_main_rejects_invalid_env(delivery: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str]) -> None:
  env.write_text(ENV.replace("username=i2b2crcdata\n", ""), encoding="utf-8")
  with pytest.raises(SystemExit) as exit_info:
    cli.main([str(delivery), "--env", str(env)], open_importer=importer.open)
  assert exit_info.value.code == 2
  assert f"{env}: missing key username" in capsys.readouterr().err
  assert importer.settings is None


def test_main_fails_if_no_bundle_could_be_imported(tmp_path: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str]) -> None:
  broken = write_zip(tmp_path / "broken.zip", {"bundle_1.json": "{not json"})
  assert cli.main([str(broken), "--env", str(env)], open_importer=importer.open) == 1
  # load_zip or run names the ZIP file in the message, depending on where the import stops.
  assert f"error: {broken}" in capsys.readouterr().err


def test_main_shows_help(capsys: pytest.CaptureFixture[str]) -> None:
  with pytest.raises(SystemExit) as exit_info:
    cli.main(["--help"])
  assert exit_info.value.code == 0
  help_text = capsys.readouterr().out
  assert "ZIP" in help_text
  assert "--env" in help_text


def test_main_fails_if_database_cannot_be_reached(delivery: Path, env: Path, capsys: pytest.CaptureFixture[str]) -> None:
  @contextmanager
  def unreachable(settings: Settings) -> Iterator[Importer]:
    raise psycopg.OperationalError("connection refused")
    yield

  assert cli.main([str(delivery), "--env", str(env)], open_importer=unreachable) == 1
  captured = capsys.readouterr()
  assert "error: database error: connection refused" in captured.err
  # No importer was opened, so there are no numbers to print.
  assert captured.out == ""


def test_main_fails_if_connection_is_lost_during_import(
  delivery: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
  def lose_connection(name: str, frames: BundleFrames, result: MappingResult) -> Never:
    raise psycopg.OperationalError("the connection is lost")

  monkeypatch.setattr(importer, "write", lose_connection)
  assert cli.main([str(delivery), "--env", str(env)], open_importer=importer.open) == 1
  err = capsys.readouterr().err
  assert "error: database error: the connection is lost" in err
  # The connection was opened, so the message must not claim otherwise.
  assert "cannot connect" not in err


def test_main_prints_summary_of_import(delivery: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str]) -> None:
  assert cli.main([str(delivery), "--env", str(env)], open_importer=importer.open) == 0
  # The observation of the test bundle has no mapping, so each bundle has one unmapped row.
  assert capsys.readouterr().out == ("Bundles in ZIP: 2\nBundles imported: 2\nBundles skipped: 0\nInvalid resources removed: 0\nUnmapped rows: 2\n")


def test_main_prints_numbers_of_importer_after_summary(
  delivery: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
  monkeypatch.setattr(importer, "summary", lambda: {"New patients": 1, "Facts written": 51})
  assert cli.main([str(delivery), "--env", str(env)], open_importer=importer.open) == 0
  assert capsys.readouterr().out.endswith("Unmapped rows: 2\nNew patients: 1\nFacts written: 51\n")


def test_main_prints_numbers_of_importer_on_database_error(
  delivery: Path, env: Path, importer: FakeImporter, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
  written: list[str] = []

  def fail_on_second_bundle(name: str, frames: BundleFrames, result: MappingResult) -> None:
    if written:
      raise psycopg.OperationalError("the connection is lost")
    written.append(name)

  monkeypatch.setattr(importer, "write", fail_on_second_bundle)
  monkeypatch.setattr(importer, "summary", lambda: {"Facts written": len(written)})
  assert cli.main([str(delivery), "--env", str(env)], open_importer=importer.open) == 1
  captured = capsys.readouterr()
  assert "error: database error: the connection is lost" in captured.err
  # The first bundle was committed before the error, so the log must show what was written.
  assert captured.out == "Facts written: 1\n"
