from alembic import context
from sqlalchemy import create_engine, pool

from app.core.database import database_url
from app.models import Base

target_metadata = Base.metadata


def run() -> None:
    if context.is_offline_mode():
        context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
        with context.begin_transaction():
            context.run_migrations()
    else:
        engine = create_engine(database_url(), poolclass=pool.NullPool, hide_parameters=True)
        with engine.begin() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            context.run_migrations()


run()
