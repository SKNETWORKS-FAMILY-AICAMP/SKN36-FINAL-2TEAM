from os import environ
from pathlib import Path

from alembic import context
from dotenv import load_dotenv

from backend.app.db.base import Base
from backend.app.db.session import build_engine
from backend.app.modules.account import models as account_models
from backend.app.modules.chats import models as chat_models
from backend.app.modules.contracts import models as contract_models
from backend.app.modules.contracts import management_models as contract_management_models
from backend.app.modules.notifications import models as notification_models
from backend.app.modules.designs import models as design_models
from backend.app.modules.recommendations import models as recommendation_models
from backend.app.modules.reports import models as report_models


def run_migrations() -> None:
    if context.is_offline_mode():
        context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
        return

    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
    url = environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is required for database migrations")
    engine = build_engine(url)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=Base.metadata, include_schemas=True)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


run_migrations()
