import argparse
import logging
import sys
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from pathlib import Path

import psycopg

from fhir_prototype.bundle_loader import InvalidBundleError
from fhir_prototype.database import connect
from fhir_prototype.importer import I2b2Importer, Importer
from fhir_prototype.pipeline import run
from fhir_prototype.settings import Settings, load_settings


@contextmanager
def open_i2b2_importer(settings: Settings) -> Iterator[Importer]:
    """Connect to the DWH of the settings and yield an I2b2Importer, the connection is closed afterwards."""
    with connect(settings) as conn:
        yield I2b2Importer(conn, settings)


def _print_numbers(numbers: dict[str, int]) -> None:
    """Print the numbers of the importer to stdout, one line each."""
    for label, value in numbers.items():
        print(f"{label}: {value}")


def main(
    argv: list[str] | None = None,
    open_importer: Callable[[Settings], AbstractContextManager[Importer]] = open_i2b2_importer,
) -> int:
    """Import the FHIR bundles of a ZIP file into the AKTIN DWH and return the exit code.

    Wrong arguments, a missing ZIP file and a missing or invalid .env file end the program with exit code 2,
    before the database is opened. If no bundle of the ZIP file could be imported or a database error occurs, the exit code is 1.
    """
    parser = argparse.ArgumentParser(
        prog="fhir-import", description="Import the FHIR bundles of a ZIP file into the AKTIN DWH."
    )
    parser.add_argument("zip", type=Path, help="ZIP file with the FHIR bundles as JSON files")
    parser.add_argument(
        "--env", type=Path, default=Path(".env"), help="settings file with database and pseudonym keys (default: .env)"
    )
    args = parser.parse_args(argv)
    if not args.zip.is_file():
        parser.error(f"ZIP file not found: {args.zip}")
    if not args.env.is_file():
        parser.error(f"settings file not found: {args.env}")
    try:
        settings = load_settings(args.env)
    except ValueError as error:
        parser.error(str(error))
    # Warnings about skipped bundles and dropped resources are shown in the terminal.
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s: %(message)s")
    numbers: dict[str, int] = {}
    try:
        with open_importer(settings) as importer:
            try:
                stats = run(args.zip, importer)
            finally:
                # Also on an error: the bundles before it are committed.
                numbers = importer.summary()
    except InvalidBundleError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    except psycopg.OperationalError as error:
        print(f"error: database error: {error}", file=sys.stderr)
        _print_numbers(numbers)
        return 1
    # The summary goes to stdout, apart from the warnings on stderr.
    print(f"Bundles in ZIP: {stats.bundles_in_zip}")
    print(f"Bundles imported: {stats.bundles_imported}")
    print(f"Bundles skipped: {stats.bundles_skipped}")
    print(f"Invalid resources removed: {stats.resources_dropped}")
    print(f"Unmapped rows: {stats.unmapped_rows}")
    _print_numbers(numbers)
    return 0
