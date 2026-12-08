import os
import psycopg
from . import config

def get_url():
    url = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_UNPOOLED")
    if not url:
        raise RuntimeError("DATABASE_URL or DATABASE_URL_UNPOOLED is not set (use the owner connection string).")
    return url

class DBError(Exception):
    pass

def run_query(sql):
    try:
        with psycopg.connect(get_url(), connect_timeout=30) as conn:
                conn.read_only = True
                conn.execute(f"SET LOCAL statement_timeout = { config.QUERY_TIMEOUT_MS}")
                with conn.cursor() as cur:
                    cur.execute(sql)
                    columns = [d.name for d in cur.description]
                    rows = cur.fetchmany(config.MAX_ROWS + 1)
        return columns, rows[:config.MAX_ROWS], len(rows) > config.MAX_ROWS
    except psycopg.Error as e:
        raise DBError(str(e).strip().splitlines()[0]) from e
    