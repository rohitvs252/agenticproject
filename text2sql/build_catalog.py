# reads the db once and writes catalog.json

"""Build catalog.json from the live database. Run once, and again whenever the schema changes.

    python -m text2sql.build_catalog

Uses DATABASE_URL (the owner connection) because it reads sample rows and distinct values.
Hidden tables/columns from config.py never enter the catalog.
"""
import datetime
import json 
import os
import sys

import psycopg
from psycopg import sql
from psycopg.rows import dict_row

from . import config

PK_FK_SQL = """
SELECT c.contype,
       c.conrelid::regclass::text  AS tbl,
       c.confrelid::regclass::text AS ref_tbl,
       (SELECT array_agg(a.attname ORDER BY k.ord)
          FROM unnest(c.conkey) WITH ORDINALITY k(attnum, ord)
          JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = k.attnum)  AS cols,
       (SELECT array_agg(a.attname ORDER BY k.ord)
          FROM unnest(c.confkey) WITH ORDINALITY k(attnum, ord)
          JOIN pg_attribute a ON a.attrelid = c.confrelid AND a.attnum = k.attnum) AS ref_cols
FROM pg_constraint c
WHERE c.contype IN ('p', 'f') AND c.connamespace = 'public'::regnamespace
"""

TYPE_NAMES = {"character varying": "varchar", "time without time zone": "time",
              "timestamp without time zone": "timestamp", "timestamp with time zone": "timestamptz"}


def main():
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is not set (use the owner connection string).")
    desc = {"tables": {}, "columns": {}}
    if config.DESCRIPTIONS_PATH.exists():
        desc = json.loads(config.DESCRIPTIONS_PATH.read_text())

    catalog = {"generated_at": datetime.datetime.now().isoformat(timespec="seconds"), "tables": {}}
    with psycopg.connect(url, connect_timeout=30, row_factory=dict_row) as conn:
        names = [r["table_name"] for r in conn.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_type='BASE TABLE' ORDER BY 1")]
        names = [n for n in names if n not in config.HIDDEN_TABLES]

        constraints = conn.execute(PK_FK_SQL).fetchall()
        for t in names:
            hidden = config.HIDDEN_COLUMNS.get(t, set())
            cols = conn.execute(
                "SELECT column_name, data_type, is_nullable FROM information_schema.columns "
                "WHERE table_schema='public' AND table_name=%s ORDER BY ordinal_position", (t,)).fetchall()
            cols = [c for c in cols if c["column_name"] not in hidden]
            visible = {c["column_name"] for c in cols}

            entry = {
                "description": desc["tables"].get(t, ""),
                "row_count": conn.execute(sql.SQL("SELECT count(*) AS n FROM {}").format(sql.Identifier(t))).fetchone()["n"],
                "primary_key": [], "foreign_keys": [], "columns": [], "sample_rows": [],
            }
            for c in constraints:
                if c["tbl"] != t:
                    continue
                if c["contype"] == "p":
                    entry["primary_key"] = [x for x in c["cols"] if x in visible]
                elif c["ref_tbl"] not in config.HIDDEN_TABLES and all(x in visible for x in c["cols"]):
                    entry["foreign_keys"].append({"columns": c["cols"], "ref_table": c["ref_tbl"], "ref_columns": c["ref_cols"]})

            for c in cols:
                name, dtype = c["column_name"], TYPE_NAMES.get(c["data_type"], c["data_type"])
                col = {"name": name, "type": dtype, "nullable": c["is_nullable"] == "YES",
                       "description": desc["columns"].get(f"{t}.{name}", ""), "values": None}
                if dtype in ("text", "varchar"):
                    rows = conn.execute(
                        sql.SQL("SELECT {c} AS v FROM {t} GROUP BY {c} ORDER BY count(*) DESC LIMIT %s")
                        .format(c=sql.Identifier(name), t=sql.Identifier(t)), (config.DISTINCT_VALUES_CAP + 1,)).fetchall()
                    if len(rows) <= config.DISTINCT_VALUES_CAP:
                        col["values"] = [r["v"] for r in rows if r["v"] is not None]
                entry["columns"].append(col)

            sample = conn.execute(
                sql.SQL("SELECT {cols} FROM {t} LIMIT %s").format(
                    cols=sql.SQL(", ").join(sql.Identifier(c["column_name"]) for c in cols), t=sql.Identifier(t)),
                (config.SAMPLE_ROWS,)).fetchall()
            entry["sample_rows"] = json.loads(json.dumps(sample, default=str))
            catalog["tables"][t] = entry

    config.CATALOG_PATH.write_text(json.dumps(catalog, indent=2))
    from . import schema  # imported late so this script works before the LLM is configured
    text = schema.render(catalog, list(catalog["tables"]))
    print(f"Wrote {config.CATALOG_PATH}")
    print(f"{len(catalog['tables'])} tables, {sum(len(t['columns']) for t in catalog['tables'].values())} columns")
    print(f"Full schema prompt is about {len(text) // 4:,} tokens (rough estimate: characters / 4)")
    missing = [t for t, e in catalog["tables"].items() if not e["description"]]
    if missing:
        print("Tables without a description in descriptions.json:", ", ".join(missing))


if __name__ == "__main__":
    main()