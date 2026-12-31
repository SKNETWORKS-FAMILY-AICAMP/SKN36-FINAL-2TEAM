"""Export the FastAPI schema without starting the server."""

import argparse
from datetime import date
from pathlib import Path

import yaml

from backend.app.config import Settings
from backend.app.db.session import build_engine
from backend.app.main import create_app


def export_openapi(output: Path) -> None:
    # The app factory validates these settings even when startup never runs.
    consent_month = date.today().strftime("%Y-%m")
    settings = Settings(
        database_url="sqlite+pysqlite:///:memory:",
        jwt_secret="openapi-export-placeholder-not-for-server-use",
        terms_version=consent_month,
        privacy_version=consent_month,
    )
    engine = build_engine(settings.database_url)
    try:
        schema = create_app(settings, engine=engine).openapi()
    finally:
        engine.dispose()

    with output.open("w", encoding="utf-8", newline="\n") as stream:
        yaml.safe_dump(schema, stream, allow_unicode=True, sort_keys=False)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("openapi.yaml"))
    args = parser.parse_args()
    export_openapi(args.output)
    print(f"OpenAPI schema written to {args.output}")


if __name__ == "__main__":
    main()
