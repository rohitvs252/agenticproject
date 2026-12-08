"""FastAPI app. Run:  uvicorn text2sql.api:app --reload"""
import uuid
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import agent

app = FastAPI(title="University Intelligence Agent")

STATIC = Path(__file__).resolve().parent.parent / "static"

# In-memory store: fine for v1. Swap for a Postgres table when you want persistence.
# Each conversation keeps plain-text turns only, so follow-ups stay cheap.
CONVERSATIONS: dict[str, dict] = {}


class ChatIn(BaseModel):
    message: str
    conversation_id: str | None = None


def _public_evidence(evidence: list) -> list:
    return [
        {
            "purpose": e.get("purpose"),
            "sql": e.get("sql"),
            "ok": e.get("ok"),
            "error": e.get("error"),
            "row_count": e.get("row_count"),
            "columns": e.get("columns"),
            "rows": (e.get("rows") or [])[:20],
        }
        for e in evidence
    ]


@app.get("/api/health")
def health():
    return {"status": "ok"}


@app.post("/api/chat")
def chat(body: ChatIn):
    msg = body.message.strip()
    if not msg:
        raise HTTPException(400, "Message is empty")
    cid = body.conversation_id or uuid.uuid4().hex
    conv = CONVERSATIONS.setdefault(cid, {"turns": [], "log": []})

    try:
        result = agent.run(msg, history=conv["turns"])
    except Exception as e:
        raise HTTPException(502, f"Agent failed: {type(e).__name__}: {e}")

    # Keep the queries that were run alongside the answer so follow-ups
    # like "compare that with last year" know what "that" was.
    queries = "\n".join(f"- {e['purpose']}: {e['sql']}" for e in result.evidence if e.get("ok"))
    memo = result.answer + (f"\n\n[Queries run:\n{queries}]" if queries else "")
    conv["turns"] += [{"role": "user", "content": msg}, {"role": "assistant", "content": memo}]
    conv["log"].append({"question": msg, "answer": result.answer, "evidence": _public_evidence(result.evidence)})

    return {
        "conversation_id": cid,
        "answer": result.answer,
        "steps": result.steps,
        "tool_calls": result.tool_calls,
        "hit_step_limit": result.hit_step_limit,
        "queries": _public_evidence(result.evidence),
    }


@app.get("/api/conversations")
def list_conversations():
    return [{"id": k, "turns": len(v["log"]), "first": v["log"][0]["question"] if v["log"] else ""} for k, v in CONVERSATIONS.items()]


@app.get("/api/conversations/{cid}")
def get_conversation(cid: str):
    if cid not in CONVERSATIONS:
        raise HTTPException(404, "Not found")
    return {"id": cid, "log": CONVERSATIONS[cid]["log"]}


@app.get("/")
def index():
    return FileResponse("text2sql/index.html")