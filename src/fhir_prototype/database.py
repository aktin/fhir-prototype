import re
from dataclasses import dataclass
from typing import Any

import psycopg

from fhir_prototype.settings import Settings

# JDBC URL of the DWH, for example jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata.
# Port and searchPath are optional, other URL parameters are not supported.
JDBC_URL = re.compile(
    r"jdbc:postgresql://(?P<host>[^:/?]+)(?::(?P<port>\d+))?/(?P<database>[^/?]+)(?:\?searchPath=(?P<schema>[\w$]+))?"
)

# Port of the JDBC driver when the URL has none.
DEFAULT_PORT = 5432


@dataclass(frozen=True)
class DatabaseAddress:
    """Where the i2b2 database is: host, port, database name and the schema for the search_path, if any."""

    host: str
    port: int
    database: str
    schema: str | None


def parse_jdbc_url(url: str) -> DatabaseAddress:
    """Convert the JDBC connection-url of the DWH into the values that psycopg needs.

    Raises ValueError if the URL does not have the form jdbc:postgresql://host[:port]/database[?searchPath=schema].
    """
    match = JDBC_URL.fullmatch(url)
    if match is None:
        raise ValueError(
            f"invalid connection-url {url!r}, expected jdbc:postgresql://host[:port]/database[?searchPath=schema]"
        )
    return DatabaseAddress(
        host=match["host"],
        port=int(match["port"] or DEFAULT_PORT),
        database=match["database"],
        schema=match["schema"],
    )


def connect(settings: Settings) -> psycopg.Connection[tuple[Any, ...]]:
    """Open a connection to the i2b2 database with the user, password and connection-url of the settings.

    If the URL has a searchPath, the search_path of the session is set to it, so queries need no schema name.
    The caller closes the connection, for example with `with connect(settings) as conn:`.
    Raises ValueError if the connection-url is invalid, and psycopg.OperationalError if the database cannot be reached.
    """
    address = parse_jdbc_url(settings.connection_url)
    # Any: mypy checks a ** dict against every keyword of psycopg.connect, also autocommit and row_factory.
    kwargs: dict[str, Any] = {
        "host": address.host,
        "port": address.port,
        "dbname": address.database,
        "user": settings.username,
        "password": settings.password,
    }
    if address.schema is not None:
        # Set by the server when the session starts, as options=-c search_path=... in a JDBC URL.
        kwargs["options"] = f"-c search_path={address.schema}"
    return psycopg.connect(**kwargs)
