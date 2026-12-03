from dataclasses import replace
from pathlib import Path

import psycopg
import pytest

from fhir_prototype.database import DatabaseAddress, connect, parse_jdbc_url
from fhir_prototype.settings import Settings, load_settings

# Local settings of the test DWH from the README, ignored by git. Without it the integration test is skipped.
ENV = Path(__file__).parents[1] / ".env"

SETTINGS = Settings(
    username="i2b2crcdata",
    password="secret",
    connection_url="jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata",
    pseudonym_salt="",
    pseudonym_algorithm="SHA-1",
    patient_root="1.2.276.0.76.4.8",
    encounter_root="1.2.276.0.76.3.87686",
)


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata",
            DatabaseAddress(host="localhost", port=5432, database="i2b2", schema="i2b2crcdata"),
        ),
        (
            "jdbc:postgresql://localhost:5432/i2b2",
            DatabaseAddress(host="localhost", port=5432, database="i2b2", schema=None),
        ),
        (
            "jdbc:postgresql://db.example.org:15432/aktin?searchPath=i2b2crcdata",
            DatabaseAddress(host="db.example.org", port=15432, database="aktin", schema="i2b2crcdata"),
        ),
        # Without a port the JDBC driver uses 5432.
        (
            "jdbc:postgresql://127.0.0.1/i2b2",
            DatabaseAddress(host="127.0.0.1", port=5432, database="i2b2", schema=None),
        ),
    ],
)
def test_parse_jdbc_url(url, expected):
    assert parse_jdbc_url(url) == expected


@pytest.mark.parametrize(
    "url",
    [
        "",
        "postgresql://localhost:5432/i2b2",
        "jdbc:mysql://localhost:3306/i2b2",
        "jdbc:postgresql://localhost:5432",
        "jdbc:postgresql://localhost:5432/",
        "jdbc:postgresql://localhost:abc/i2b2",
        "jdbc:postgresql://localhost:5432/i2b2?searchPath=",
        "jdbc:postgresql://localhost:5432/i2b2?ssl=true",
        # The schema goes into the server options, a space would start another -c parameter.
        "jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata -c application_name=x",
    ],
)
def test_parse_jdbc_url_rejects_invalid_url(url):
    with pytest.raises(ValueError, match="connection-url"):
        parse_jdbc_url(url)


def _capture_connect(monkeypatch):
    calls = []
    monkeypatch.setattr(psycopg, "connect", lambda **kwargs: calls.append(kwargs))
    return calls


def test_connect_sets_search_path_to_schema(monkeypatch):
    calls = _capture_connect(monkeypatch)
    connect(SETTINGS)
    assert calls == [
        {
            "host": "localhost",
            "port": 5432,
            "dbname": "i2b2",
            "user": "i2b2crcdata",
            "password": "secret",
            "options": "-c search_path=i2b2crcdata",
        }
    ]


def test_connect_without_schema_keeps_default_search_path(monkeypatch):
    calls = _capture_connect(monkeypatch)
    connect(replace(SETTINGS, connection_url="jdbc:postgresql://localhost:5432/i2b2"))
    assert "options" not in calls[0]


def test_connect_rejects_invalid_url(monkeypatch):
    calls = _capture_connect(monkeypatch)
    with pytest.raises(ValueError, match="connection-url"):
        connect(replace(SETTINGS, connection_url="postgresql://localhost/i2b2"))
    assert calls == []


@pytest.fixture
def connection():
    if not ENV.exists():
        pytest.skip(f"no {ENV}")
    try:
        conn = connect(load_settings(ENV))
    except psycopg.OperationalError as error:
        pytest.skip(f"no test database: {error}")
    with conn:
        yield conn


def test_connect_to_test_dwh(connection):
    # observation_fact without the schema name: the search_path must point to i2b2crcdata.
    connection.execute("SELECT 1 FROM observation_fact LIMIT 1")
    assert connection.execute("SHOW search_path").fetchone() == ("i2b2crcdata",)
