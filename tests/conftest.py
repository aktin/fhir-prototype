from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

from fhir_prototype.i2b2.database import connect
from fhir_prototype.settings import load_settings
from helpers import Connection

# Local settings of the test DWH from the README, ignored by git. Without it the integration tests are skipped.
ENV = Path(__file__).parents[1] / ".env"


@pytest.fixture
def connection() -> Iterator[Connection]:
  if not ENV.exists():
    pytest.skip(f"no {ENV}")
  try:
    conn = connect(load_settings(ENV))
  except psycopg.OperationalError as error:
    pytest.skip(f"no test database: {error}")
  with conn:
    yield conn


@pytest.fixture
def db(connection: Connection) -> Iterator[Connection]:
  # Test rows are inserted inside this transaction and rolled back afterwards, so the test DWH stays clean.
  with connection.transaction(force_rollback=True):
    yield connection
