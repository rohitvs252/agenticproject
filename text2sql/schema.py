"""Turns the catalog into prompt text, and picks relevant tables when the schema is large."""
import json
import re
from collections import deque

from . import config


def load_catalog() -> dict:
    if not config.CATALOG_PATH.exists():
        raise FileNotFoundError("catalog.json not found. Run: python -m text2sql.build_catalog")
    return json.loads(config.CATALOG_PATH.read_text())


def _graph(catalog):
    g = {t: set() for t in catalog["tables"]}
    for t, e in catalog["tables"].items():
        for fk in e["foreign_keys"]:
            if fk["ref_table"] in g:
                g[t].add(fk["ref_table"])
                g[fk["ref_table"]].add(t)
    return g


def _path(g, a, b):
    prev, q = {a: None}, deque([a])
    while q:
        x = q.popleft()
        if x == b:
            out = []
            while x is not None:
                out.append(x)
                x = prev[x]
            return out
        for n in g[x]:
            if n not in prev:
                prev[n] = x
                q.append(n)
    return []


def _paths(g, a, b, extra=1, limit=50):
    """All simple paths from a to b that are at most `extra` hops longer than the shortest one."""
    shortest = len(_path(g, a, b)) - 1
    if shortest < 0:
        return []
    found, stack = [], [(a, [a])]
    while stack and len(found) < limit:
        node, path = stack.pop()
        if node == b:
            found.append(path)
            continue
        if len(path) - 1 >= shortest + extra:
            continue
        for n in g[node]:
            if n not in path:
                stack.append((n, path + [n]))
    return found


def expand_with_join_paths(catalog, tables):
    """Add bridge tables so the chosen tables can be joined. The shortest join path is not always the
    meaningful one, so near-shortest paths are included too; extra tables are harmless, missing ones are not."""
    g, result = _graph(catalog), list(tables)
    for i, a in enumerate(tables):
        for b in tables[i + 1:]:
            for path in _paths(g, a, b):
                for t in path:
                    if t not in result:
                        result.append(t)
    return result


def select_tables(question: str, catalog: dict) -> list:
    from . import llm  # imported late so this script works before the LLM is configured
    names = list(catalog["tables"])
    if len(names) <= config.FULL_SCHEMA_MAX_TABLES:
        return names
    listing = "\n".join(f"- {n}: {catalog['tables'][n]['description']}" for n in names)
    reply = llm.complete(
        f"Tables:\n{listing}\n\nQuestion: {question}\n\n"
        "Return a JSON array with the names of the 3 to 8 tables needed to answer the question, "
        "including any link tables needed to join them. "
        "Return only the JSON array.")
    m = re.search(r"\[.*?\]", reply, re.S)
    try:
        chosen = [t for t in json.loads(m.group(0)) if t in catalog["tables"]] if m else []
    except json.JSONDecodeError:
        chosen = []
    return expand_with_join_paths(catalog, chosen) if chosen else names  # fall back to everything


def render(catalog: dict, tables: list) -> str:
    """Compact schema text for the SQL-writing prompt."""
    out = []
    for t in tables:
        e = catalog["tables"][t]
        out.append(f"TABLE {t}" + (f" -- {e['description']}" if e["description"] else ""))
        single_fk = {fk["columns"][0]: f"{fk['ref_table']}.{fk['ref_columns'][0]}"
                     for fk in e["foreign_keys"] if len(fk["columns"]) == 1}
        for c in e["columns"]:
            line = f"  {c['name']} {c['type']}"
            if c["name"] in e["primary_key"]:
                line += " PRIMARY KEY" if len(e["primary_key"]) == 1 else " (part of primary key)"
            if c["name"] in single_fk:
                line += f" -> {single_fk[c['name']]}"
            notes = []
            if c["description"]:
                notes.append(c["description"].rstrip("."))
            if c["values"]:
                notes.append("values: " + " | ".join(str(v) for v in c["values"]))
            if notes:
                line += " -- " + "; ".join(notes)
            out.append(line)
        for fk in e["foreign_keys"]:
            if len(fk["columns"]) > 1:
                out.append(f"  FOREIGN KEY ({', '.join(fk['columns'])}) -> {fk['ref_table']}({', '.join(fk['ref_columns'])})")
        if e["sample_rows"]:
            out.append("  example rows: " + json.dumps(e["sample_rows"][:2], default=str))
        out.append("")
    return "\n".join(out).strip()