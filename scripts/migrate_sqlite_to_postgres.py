import os
import sqlite3
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parents[1]
SQLITE_PATH = ROOT / "customer_care.db"
TABLES = [
    "customers",
    "support_requests",
    "faq",
    "chat_messages",
    "voice_notifications",
    "user_memory",
    "customer_issues",
    "products",
    "orders",
]

BOOLEAN_COLUMNS = {
    "customers": {"kyc_verified"},
    "products": {"bluetooth_calling"},
}


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def main() -> int:
    load_dotenv(ROOT / ".env", override=True)
    database_url = os.getenv("DATABASE_URL") or os.getenv("POSTGRES_URL")
    if not database_url:
        print("Set DATABASE_URL before running this migration.")
        return 1
    if not SQLITE_PATH.exists():
        print(f"SQLite database not found: {SQLITE_PATH}")
        return 1

    # Import after DATABASE_URL is present so db.py creates the PostgreSQL schema.
    sys.path.insert(0, str(ROOT))
    import db  # noqa: F401

    sqlite_conn = sqlite3.connect(SQLITE_PATH)
    sqlite_conn.row_factory = sqlite3.Row
    pg_conn = psycopg.connect(database_url)

    try:
        with pg_conn.cursor() as pg_cursor:
            for table in TABLES:
                rows = sqlite_conn.execute(f"SELECT * FROM {quote_identifier(table)}").fetchall()
                if not rows:
                    continue
                columns = list(rows[0].keys())
                if table == "customers" and "id" in columns:
                    columns.remove("id")
                column_sql = ", ".join(quote_identifier(column) for column in columns)
                value_sql = ", ".join(["%s"] * len(columns))
                update_columns = [column for column in columns if column != "id" and column != "product_id" and column != "order_id"]
                conflict_target = (
                    "product_id"
                    if table == "products"
                    else "order_id"
                    if table == "orders"
                    else "account_number"
                    if table == "customers"
                    else "id"
                )
                if update_columns:
                    update_sql = ", ".join(
                        f"{quote_identifier(column)} = EXCLUDED.{quote_identifier(column)}"
                        for column in update_columns
                    )
                    conflict_sql = f"ON CONFLICT ({quote_identifier(conflict_target)}) DO UPDATE SET {update_sql}"
                else:
                    conflict_sql = f"ON CONFLICT ({quote_identifier(conflict_target)}) DO NOTHING"
                values = []
                for row in rows:
                    converted = []
                    for column in columns:
                        value = row[column]
                        if column in BOOLEAN_COLUMNS.get(table, set()) and value is not None:
                            value = bool(value)
                        converted.append(value)
                    values.append(tuple(converted))
                pg_cursor.executemany(
                    f"INSERT INTO {quote_identifier(table)} ({column_sql}) VALUES ({value_sql}) {conflict_sql}",
                    values,
                )
                print(f"Migrated {len(rows)} rows into {table}.")
            for table in TABLES:
                if table in {"products", "orders"}:
                    continue
                sequence_name = f"{table}_id_seq"
                pg_cursor.execute(
                    "SELECT setval(%s, COALESCE((SELECT MAX(id) FROM " + quote_identifier(table) + "), 1), true)",
                    (sequence_name,),
                )
        pg_conn.commit()
    finally:
        sqlite_conn.close()
        pg_conn.close()

    print("Migration complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
