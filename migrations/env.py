from alembic import context
from sqlalchemy.exc import SQLAlchemyError

from storage import database_url, lock_writes, make_engine


def run(connection):
    context.configure(connection=connection)
    with context.begin_transaction():
        context.run_migrations()


connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    engine = make_engine(database_url(create=True), migration=True)
    try:
        with engine.begin() as connection:
            lock_writes(connection)
            run(connection)
    except SQLAlchemyError:
        raise RuntimeError("Database migration failed. Check connectivity, permissions and schema.") from None
    finally:
        engine.dispose()
