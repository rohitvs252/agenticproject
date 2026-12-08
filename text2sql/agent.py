"""Tool-calling investigation loop (provider-neutral; Gemini specifics live in llm.py)."""
import logging
from dataclasses import dataclass, field

from . import llm, tools
from .tools import TOOLS, ToolRunner

log = logging.getLogger("text2sql.agent")

MAX_STEPS = 10

SYSTEM_TEMPLATE = """You are a data analyst for a university, answering questions from staff by querying a PostgreSQL database through tools.

Process:
@@STEP1@@
2. For multi-part questions, work out the steps first, then run one query per step. Use earlier results to shape later queries.
3. Use the run_sql tool for every number you report, one SELECT per call. Never write SQL in your reply instead of calling the tool. Aggregate in SQL; never ask for raw rows to total them yourself.
4. If a query errors or returns nothing, diagnose it (wrong value spelling, join path, filter) and retry. Do not conclude 'no data' from one empty result.
5. Before answering, check the results actually answer the question asked.

Statistics:
- Test relationships at the individual level (e.g. per student with corr()), not by comparing group averages, which can mislead.
- Report sample sizes. Describe associations as associations. Never claim one thing causes another from this data alone.

Answer format:
- Lead with the direct answer and key figures.
- Then a short 'How I got this' section: what was counted, how terms like 'dropout' were defined, and any assumptions.
- Then caveats: data gaps, small samples, ambiguity.
- If the question is genuinely ambiguous in a way that changes the answer, state the interpretation you chose and what the alternative would be.
- Only state what the query results support. Do not output student names or other personal identifiers; use aggregates.
- You only have read access. If asked to change data, say you cannot."""

STEP1_INLINE = "1. The full database schema is given below. Read the table and column descriptions; they flag preferred columns and known data quirks. Use only tables and columns that appear there."
STEP1_TOOL = "1. Call get_schema before writing SQL. Read the table and column descriptions; they flag preferred columns and known data quirks."


def build_system(schema_text: str | None) -> str:
    if schema_text:
        return SYSTEM_TEMPLATE.replace("@@STEP1@@", STEP1_INLINE) + "\n\nDATABASE SCHEMA (PostgreSQL):\n" + schema_text
    return SYSTEM_TEMPLATE.replace("@@STEP1@@", STEP1_TOOL)


@dataclass
class AgentResult:
    answer: str
    evidence: list = field(default_factory=list)  # every run_sql attempt
    steps: int = 0
    tool_calls: int = 0
    hit_step_limit: bool = False


def run(question: str, history: list | None = None, llm_call=llm.chat, runner: ToolRunner | None = None) -> AgentResult:
    """Run one investigation.

    history: prior turns as plain [{"role": "user"|"assistant", "content": str}].
    llm_call: injectable so tests can pass a fake model.
    """
    runner = runner or ToolRunner()
    schema_text = tools.full_schema_text()  # None when the schema is too big to inline
    system = build_system(schema_text)
    tool_defs = [t for t in TOOLS if t["name"] != "get_schema"] if schema_text else TOOLS

    messages = [{"role": m["role"], "content": m["content"]} for m in (history or [])]
    messages.append({"role": "user", "content": question})
    tool_calls, nudged = 0, False

    for step in range(1, MAX_STEPS + 1):
        log.info("Agent step %d/%d: waiting for model response", step, MAX_STEPS)
        resp = llm_call(system, messages, tool_defs)
        messages.append({"role": "assistant", "content": resp.text, "tool_calls": resp.tool_calls, "raw": resp.raw})
        log.info("Agent step %d: model returned %d tool call(s)", step, len(resp.tool_calls))

        if not resp.tool_calls:
            if not resp.text and not nudged:
                # Flash occasionally returns nothing after tool results; ask once more.
                nudged = True
                messages.append({"role": "user", "content": "Please give your final answer now, based on the results so far."})
                continue
            log.info("Agent finished after %d step(s)", step)
            return AgentResult(resp.text, runner.evidence, step, tool_calls)

        results = []
        for call in resp.tool_calls:  # Gemini may issue several calls in one turn
            tool_calls += 1
            out = runner.dispatch(call.name, call.args)
            results.append({"id": call.id, "name": call.name, "content": _jsonable(out)})
        messages.append({"role": "tool", "results": results})

    log.warning("step limit reached for question=%r", question)
    messages.append({"role": "user", "content": "Step limit reached. Answer now using only the results you have, and state clearly what you could not establish."})
    log.info("Requesting final response after reaching the step limit")
    resp = llm_call(system, messages, [])
    return AgentResult(resp.text, runner.evidence, MAX_STEPS, tool_calls, hit_step_limit=True)


def _jsonable(obj):
    """Gemini needs plain JSON types in function responses (no Decimal/date objects)."""
    import json
    return json.loads(json.dumps(obj, default=str))