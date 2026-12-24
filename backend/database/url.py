"""Turn a Postgres URL (local, or a Neon connection string) into what SQLAlchemy + asyncpg accept.

Neon hands out `postgresql://user:pw@host/db?sslmode=require&channel_binding=require`. asyncpg
rejects libpq-only parameters such as `sslmode` and `channel_binding`, so they are rewritten:
`sslmode=X` becomes asyncpg's own `ssl=X` and `channel_binding` is dropped (asyncpg negotiates
SCRAM itself). Neon's pooled hosts (`-pooler` in the host name) run PgBouncer in transaction
mode, where asyncpg's prepared-statement cache breaks, so the caches are turned off there.
"""
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

ASYNC_SCHEME = "postgresql+asyncpg"
_PLAIN_SCHEMES = {"postgres", "postgresql", "postgresql+psycopg", "postgresql+psycopg2"}
_DROPPED_PARAMS = {"channel_binding"}


def normalise_database_url(url: str) -> tuple[str, dict]:
    """Return (asyncpg URL, extra create_async_engine connect_args) for a Postgres URL."""
    parts = urlsplit(url)
    scheme = ASYNC_SCHEME if parts.scheme in _PLAIN_SCHEMES else parts.scheme
    params: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key in _DROPPED_PARAMS:
            continue
        if key == "sslmode":
            key = "ssl"
        params.append((key, value))

    connect_args: dict = {}
    if "-pooler" in (parts.hostname or ""):
        if not any(k == "prepared_statement_cache_size" for k, _ in params):
            params.append(("prepared_statement_cache_size", "0"))
        connect_args["statement_cache_size"] = 0

    normalised = urlunsplit((scheme, parts.netloc, parts.path, urlencode(params), parts.fragment))
    return normalised, connect_args
