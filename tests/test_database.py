import pytest

from fhir_prototype.database import DatabaseAddress, parse_jdbc_url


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
    ],
)
def test_parse_jdbc_url_rejects_invalid_url(url):
    with pytest.raises(ValueError, match="connection-url"):
        parse_jdbc_url(url)
