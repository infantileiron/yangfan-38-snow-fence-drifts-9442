from sqlalchemy import inspect, text

from src.models.account import Account
from src.models.audit import Event
from src.models.base import Base
from src.models.batch import BlindBatch
from src.models.dataset import Dataset
from src.models.review import Review
from src.models.run import Run

SCHEMA = (Account, Dataset, Run, Review, Event, BlindBatch)


def _ensure_missing_columns(engine):
    """为旧版本数据库补充后加的可空列（create_all 不会改已存在的表）。"""
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as conn:
        for model in SCHEMA:
            table = model.__table__
            if table.name not in existing_tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table.name)}
            for column in table.columns:
                if column.name in present:
                    continue
                ddl = column.type.compile(dialect=engine.dialect)
                nullability = "" if column.nullable else " NOT NULL"
                default = ""
                if column.default is not None and getattr(column.default, "is_scalar", False):
                    value = column.default.arg
                    if isinstance(value, str):
                        default = f" DEFAULT '{value}'"
                    elif isinstance(value, bool):
                        default = f" DEFAULT {1 if value else 0}"
                    else:
                        default = f" DEFAULT {value}"
                conn.execute(text(f"ALTER TABLE {table.name} ADD COLUMN {column.name} {ddl}{nullability}{default}"))


def migrate(engine):
    tables = [model.__table__ for model in SCHEMA]
    Base.metadata.create_all(engine, tables=tables)
    _ensure_missing_columns(engine)
