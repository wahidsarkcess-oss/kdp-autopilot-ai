"""Engine and session management.

* Foreign-key enforcement is switched on for every SQLite connection, because
  SQLite leaves it off by default and the spec requires referential integrity.
* Python's sqlite3 driver does not wrap schema changes (DDL) in a transaction,
  so a failed migration could leave a half-changed database. The driver's own
  transaction handling is turned off and SQLAlchemy issues BEGIN itself, which
  makes DDL transactional (the recipe from the SQLAlchemy SQLite docs).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker


def _on_connect(dbapi_connection, _record) -> None:
    dbapi_connection.isolation_level = None  # let SQLAlchemy control BEGIN/COMMIT
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.close()


def _on_begin(connection) -> None:
    connection.exec_driver_sql("BEGIN")


def create_db_engine(db_path: Path, echo: bool = False) -> Engine:
    """Create an engine for a SQLite file, creating its folder if needed."""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(f"sqlite:///{db_path}", echo=echo, future=True)
    event.listen(engine, "connect", _on_connect)
    event.listen(engine, "begin", _on_begin)
    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    """Transactional scope: commit on success, roll back on any error."""
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
