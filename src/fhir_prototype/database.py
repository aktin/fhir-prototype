import re
from dataclasses import dataclass

# JDBC URL of the DWH, for example jdbc:postgresql://localhost:5432/i2b2?searchPath=i2b2crcdata.
# Port and searchPath are optional, other URL parameters are not supported.
JDBC_URL = re.compile(
    r"jdbc:postgresql://(?P<host>[^:/?]+)(?::(?P<port>\d+))?/(?P<database>[^/?]+)(?:\?searchPath=(?P<schema>[^&]+))?"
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
