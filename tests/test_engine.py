import pytest

from lookout.db.engine import async_url, create_engine


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        ("postgresql://u:p@db/lookout", "postgresql+asyncpg://u:p@db/lookout"),
        ("postgres://u:p@db/lookout", "postgresql+asyncpg://u:p@db/lookout"),
        ("postgresql+asyncpg://u:p@db/lookout", "postgresql+asyncpg://u:p@db/lookout"),
        # Hosted Postgres URLs: libpq's sslmode becomes asyncpg's ssl.
        (
            "postgresql://u:p@db/lookout?sslmode=require",
            "postgresql+asyncpg://u:p@db/lookout?ssl=require",
        ),
        # An explicit ssl wins over sslmode.
        (
            "postgresql://u:p@db/lookout?sslmode=require&ssl=verify-full",
            "postgresql+asyncpg://u:p@db/lookout?ssl=verify-full",
        ),
    ],
)
def test_async_url(given: str, expected: str) -> None:
    assert async_url(given).render_as_string(hide_password=False) == expected


def test_asyncpg_never_receives_sslmode() -> None:
    engine = create_engine("postgresql://u:p@db/lookout?sslmode=require")
    _, kwargs = engine.dialect.create_connect_args(engine.url)
    assert kwargs["ssl"] == "require"
    assert "sslmode" not in kwargs
