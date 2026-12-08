"""Tools the agent can call.

The ADAPTERS block is the ONLY place that touches your existing modules
(schema.py, guard.py, db.py). If their function names differ from what is
assumed here, edit those three functions and nothing else.
"""
import logging
import time

from . import config, db, guard, schema

log = logging.getLogger("text2sql.tools")

# Rows shown to the model per query. The full (row-limited) result is still
# returned to the caller for display; this just protects the context window.
MODEL_ROW_CAP = 40
MAX_SQL_ERRORS = getattr(config, "MAX_RETRIES", 3)


# ----------------------------- ADAPTERS ---------------------------------
def _schema_text(tables=None, question=""):
    """Schema text for the get_schema tool (used only when the schema is too big to inline)."""
    cat = schema.load_catalog()
    if tables:
        valid = [t for t in tables if t in cat["tables"]]
        unknown = [t for t in tables if t not in cat["tables"]]
        if not valid:
            return f"Unknown tables: {unknown}. Available: {sorted(cat['tables'])}"
        chosen = schema.expand_with_join_paths(cat, valid)  # adds bridge tables for joins
    else:
        chosen = schema.select_tables(question, cat)
    return schema.render(cat, chosen)


def full_schema_text():
    """Whole schema as prompt text if it is small enough to inline, else None."""
    cat = schema.load_catalog()
    if len(cat["tables"]) > config.FULL_SCHEMA_MAX_TABLES:
        return None
    return schema.render(cat, list(cat["tables"]))


def _validate(sql: str) -> str:
    # guard.make_safe raises guard.UnsafeSQL on rejection, else returns clean SQL.
    return guard.make_safe(sql)


def _execute(sql: str):
    # db.run_query returns (columns, rows, truncated); rows are tuples.
    cols, rows, truncated = db.run_query(sql)
    return cols, [list(r) for r in rows], truncated
# -------------------------------------------------------------------------


TOOLS = [
    {
        "name": "get_schema",
        "description": (
            "Get table and column descriptions, keys, and sample values for the "
            "university database. Call this before writing SQL. Optionally pass "
            "specific table names to get only those."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "question": {"type": "string", "description": "What you are trying to find out; used to pick relevant tables."},
                "tables": {"type": "array", "items": {"type": "string"}, "description": "Optional exact table names."},
            },
        },
    },
    {
        "name": "run_sql",
        "description": (
            "Run ONE read-only PostgreSQL SELECT query and get the rows back. "
            "Queries are validated; writes, multiple statements and system "
            "schemas are rejected. Rows are capped. Aggregate in SQL."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "sql": {"type": "string"},
                "purpose": {"type": "string", "description": "One sentence: what this query is meant to establish."},
            },
            "required": ["sql", "purpose"],
        },
    },
]


class ToolRunner:
    """Per-investigation state: error budget and an evidence log."""

    def __init__(self):
        self.sql_errors = 0
        self.evidence = []  # every run_sql attempt, for traceability

    def dispatch(self, name: str, args: dict) -> dict:
        t0 = time.perf_counter()
        log.info("Tool started: %s", name)
        try:
            if name == "get_schema":
                out = {"schema": _schema_text(args.get("tables"), args.get("question", ""))}
            elif name == "run_sql":
                out = self._run_sql(args.get("sql", ""), args.get("purpose", ""))
            else:
                out = {"error": f"Unknown tool: {name}"}
        except Exception as e:  # never let a tool crash the loop
            log.exception("tool %s failed", name)
            out = {"error": f"{type(e).__name__}: {e}"}
        out["_ms"] = round((time.perf_counter() - t0) * 1000)
        status = "failed" if "error" in out else "completed"
        log.info("Tool %s: %s in %.1fs", status, name, out["_ms"] / 1000)
        return out

    def _run_sql(self, sql: str, purpose: str) -> dict:
        record = {"purpose": purpose, "sql": sql, "ok": False}
        self.evidence.append(record)
        if self.sql_errors >= MAX_SQL_ERRORS:
            record["error"] = "error budget exhausted"
            return {"error": "Too many failed queries. Stop querying and answer with what you have, stating what could not be established."}
        try:
            sql = _validate(sql)
            cols, rows, truncated = _execute(sql)
        except Exception as e:
            self.sql_errors += 1
            record["error"] = str(e)
            return {"error": str(e), "hint": "Fix the query and try again, or check get_schema."}
        record.update(ok=True, columns=cols, rows=rows, row_count=len(rows), truncated=truncated)
        shown = rows[:MODEL_ROW_CAP]
        out = {"columns": cols, "rows": shown, "row_count": len(rows)}
        if len(rows) > len(shown):
            out["note"] = f"Showing first {len(shown)} of {len(rows)} rows. Aggregate in SQL instead."
        if truncated:
            out["warning"] = "Result hit the server row limit and is incomplete. Aggregate in SQL instead."
        if not rows:
            out["note"] = "Query returned no rows. Check filters, value spellings and join paths before concluding anything."
        return out