from logging.config import fileConfig

from sqlalchemy import Connection

from alembic import context
from app.config import Settings
from app.db import Database
from app.models import Base


def run(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        # SQLite can roll back DDL, and app.db issues BEGIN itself, so a failure leaves no
        # half-applied migration.
        transactional_ddl=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_from_command_line() -> None:
    if context.is_offline_mode():
        raise SystemExit("Offline (--sql) mode is not supported.")
    if context.config.config_file_name is not None:
        fileConfig(context.config.config_file_name, disable_existing_loggers=False)
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    database = Database(settings.db_path)
    with database.connect_for_migration() as connection:
        run(connection)
    database.dispose()


supplied: Connection | None = context.config.attributes.get("connection")
if supplied is not None:
    run(supplied)
else:
    run_from_command_line()
