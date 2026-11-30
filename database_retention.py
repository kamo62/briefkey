"""Remove stale access artefacts while preserving history and in-flight work."""

import argparse
import json
import time

from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from database_transfer import reflect_tables
from storage import check_revision, database_url, lock_writes, make_engine

MIN_RETENTION_DAYS = 7


def retention_cutoff(days, timestamp):
    if days < MIN_RETENTION_DAYS or days > 3650:
        raise ValueError("Choose a retention period from 7 to 3,650 days")
    return max(0, timestamp - days * 86400)


def stale_records(tables, cutoff):
    for name in ("grants", "app_sessions", "workspace_invites", "agent_requests"):
        table = tables[name]
        conditions = [table.c.expires_at < cutoff]
        if name == "agent_requests":
            conditions.append(table.c.state != "executing")
            conditions.append(
                (table.c.finished_at.is_(None)) | (table.c.finished_at < cutoff),
            )
        yield table, conditions


def prune(url, days, *, apply):
    cutoff = retention_cutoff(days, int(time.time()))
    engine = make_engine(url, migration=True)
    try:
        with engine.begin() as connection:
            lock_writes(connection)
            check_revision(connection)
            tables = reflect_tables(connection)
            counts = {}
            for table, conditions in stale_records(tables, cutoff):
                if apply:
                    count = connection.execute(table.delete().where(*conditions)).rowcount
                else:
                    count = connection.scalar(select(func.count()).select_from(table).where(*conditions))
                counts[table.name] = count
        return {"status": "pruned" if apply else "preview", "cutoff": cutoff, "rows": counts}
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        result = prune(database_url(), args.days, apply=args.apply)
    except SQLAlchemyError:
        parser.exit(1, "Retention could not run. Check the database connection and schema.\n")
    except (RuntimeError, ValueError) as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
