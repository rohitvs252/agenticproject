<div align="center">

# 🎓 University Intelligence Agent

### Ask questions about a university database in plain English. Inspect the SQL behind every answer.

<p>
  <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python 3.10 or later">
  <img src="https://img.shields.io/badge/Gemini-3.5_Flash_Lite-4285F4?style=for-the-badge&logo=google" alt="Gemini 3.5 Flash Lite">
  <img src="https://img.shields.io/badge/PostgreSQL-Neon-008CC1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL on Neon">
  <img src="https://img.shields.io/badge/FastAPI-local_web_demo-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI local web demo">
</p>

**Course project · Database Systems · Grove School of Engineering · Fall 2026**

[How it works](#how-it-works) · [Run locally](#run-locally) · [Project structure](#project-structure) · [Safety](#safety-and-limitations)

</div>

---

## The idea

University databases hold useful answers, but getting them often means knowing SQL and the schema. This project explores an agentic approach: ask a question in everyday language, let Gemini work with a database catalog and read-only query tool, then show the answer alongside the SQL evidence so a person can check it.

The included loader generates a **synthetic university dataset** in PostgreSQL. The project currently has both an interactive terminal CLI and a small local browser interface.

> **Prototype, not production software.** Use synthetic data only. Review the safety notes before running or sharing the web interface.

## Try a question

For example, using the included seeded dataset:

```text
> How many departments are in the database?

SQL evidence:
  SELECT COUNT(*) AS department_count FROM departments;

Answer:
  There are 12 departments in the demo dataset.
```

The result can differ if you load a different database. The CLI prints whether each query succeeded; only treat an answer as verified when its evidence includes a successful query (`[ok]`).

## How it works

```mermaid
flowchart TD
    U[Question] --> I[CLI or local web UI]
    I --> A[Agent loop]
    C[Schema catalog] --> A
    A <--> G[Gemini]
    G -->|run_sql tool call| V[SQLGlot guard]
    V -->|accepted SELECT| D[Read-only PostgreSQL transaction]
    V -->|rejected query or error| G
    D -->|rows and query evidence| G
    G -->|answer and evidence| I
```

1. **Schema context:** `catalog.json` contains table and column descriptions, keys, selected values, and sample rows. With the current 13-table demo schema, the whole catalog fits in the prompt.
2. **Tool-calling agent:** Gemini requests the `run_sql` tool to answer the question. The agent can try to repair a query when the database or guard returns an error.
3. **SQL guard:** SQLGlot parses the statement. The guard accepts a single `SELECT` or set-operation query and rejects disallowed operations and selected system schemas/functions.
4. **Database execution:** accepted SQL runs in a read-only transaction with a statement timeout. Results are capped before they are returned to the model.
5. **Answer and evidence:** the agent returns a natural-language answer, and the CLI/web interface displays the SQL attempts and whether they succeeded.

The model may make several sequential calls for a question, especially when it needs to repair SQL or answer a multi-part request. It is not a single prompt-to-SQL call.

## Features

| | |
|---|---|
| 💬 Natural-language questions | Ask about students, courses, instructors, enrollments, departments, and more |
| 🧠 Tool-calling agent | Gemini can query the schema and run SQL through defined tools |
| 🛡️ Query guard | Rejects multiple statements and disallowed SQL operations |
| 🔎 Verifiable answers | Displays generated SQL, purpose, errors, and successful query evidence |
| ⏱️ Bounded execution | Configurable statement timeout and result-row cap |
| 🖥️ Two local interfaces | Interactive CLI and a lightweight FastAPI/HTML chat page |
| 🧪 Synthetic data | Faker-based loader creates a repeatable university dataset |

## Project structure

```text
.
├── load_neon.py                 # Create and seed the PostgreSQL demo database
├── requirements.txt             # Python dependencies
├── .env.example                 # Template only; put real credentials in .env
└── text2sql/
    ├── __init__.py              # Python package marker
    ├── agent.py                 # Tool-calling investigation loop
    ├── build_catalog.py         # Introspect the DB and generate catalog.json
    ├── catalog.json             # Generated schema snapshot and sample values
    ├── check_llm.py             # Gemini request diagnostics
    ├── cli.py                   # Interactive terminal chat
    ├── config.py                # Environment-backed settings
    ├── db.py                    # PostgreSQL connection and query execution
    ├── descriptions.json        # Handwritten meanings for tables and columns
    ├── guard.py                 # SQL parsing and safety checks
    ├── index.html               # Browser chat UI
    ├── llm.py                   # Gemini API wrapper
    ├── main.py                  # FastAPI app for local use
    ├── schema.py                # Catalog loading and prompt rendering
    ├── tools.py                 # Schema and SQL tools
    └── try_*.py                 # Manual development probes
```

## Setup

### 1. Install

Requires Python 3.10 or later, PostgreSQL, and a Gemini API key.

```bash
python -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Edit `.env` and replace the placeholders. The application reads:

```dotenv
GEMINI_API_KEY=your-gemini-api-key
LLM_MODEL=gemini-3.5-flash-lite
DATABASE_URL=postgresql://read_only_user:password@host/database?sslmode=require
DATABASE_URL_UNPOOLED=postgresql://read_only_user:password@host/database?sslmode=require
MAX_ROWS=100
QUERY_TIMEOUT_SECONDS=5
```

`LLM_MODEL` defaults to `gemini-3.5-flash-lite`. `DATABASE_URL_UNPOOLED` is used only when `DATABASE_URL` is unset. Never commit `.env` or paste its contents into an issue.

### 2. Create the synthetic database

`load_neon.py` creates 13 tables and fills them with Faker-generated data. It requires database credentials with permission to create tables and insert data. Use an owner/admin URL only for setup; use a separate restricted account when running the app.

```bash
python load_neon.py
```

The default dataset has 3,500 students and 300 instructors. If the project tables already exist, the loader stops without changing them. **`--reset` drops and recreates the 13 tables**, so only use it when you intend to replace the dataset:

```bash
python load_neon.py --students 3000
python load_neon.py --reset
```

### 3. Build the schema catalog

Run this after the tables are created or their schema changes:

```bash
python -m text2sql.build_catalog
```

It writes `text2sql/catalog.json` using the connection in `DATABASE_URL`. The catalog includes sample rows and distinct text values; generate and share it only with synthetic data.

## Run locally

Run commands from the **repository root**.

### Terminal

```bash
python -m text2sql.cli
```

Type a question at the prompt. Press **Ctrl-C** to quit. Logs show the selected model, request timings, retries, and tool execution status.

### Browser

```bash
uvicorn text2sql.main:app --reload
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). The API currently provides `/api/health`, `/api/chat`, `/api/conversations`, and `/api/conversations/{cid}`.

## Safety and limitations

- **Synthetic data only.** Schema descriptions, sample values, questions, and query results are sent to Gemini. Do not use real student records, credentials, or confidential data.
- Use a dedicated database role with only the `SELECT` permissions the application needs. `conn.read_only = True` and `HIDDEN_COLUMNS` are defense-in-depth; hidden columns are not automatically protected by database permissions.
- The SQL guard is not a security boundary by itself. Keep database permissions, statement timeouts, and result limits in place.
- The web API currently has **no authentication or conversation ownership checks**. Anyone who can reach it may be able to list or read conversations. Keep it on your own machine; do not expose it to the internet until authentication, ownership checks, and resource limits are implemented.
- Conversation history is held in process memory and is not persistent.
- The agent can return unsupported text even if its SQL attempts fail. Check the displayed evidence and make sure at least one relevant query succeeded.
- There is no comprehensive evaluation suite yet. The `try_*.py` files are manual probes, not automated regression tests.

## Development and diagnostics

```bash
python -m text2sql.check_llm
python -m text2sql.try_guard
python -m text2sql.try_schema
```

`check_llm` sends test requests to Gemini and may incur API usage. `try_db.py` connects to the configured database and prints student rows; run it only against the synthetic demo database.

## Roadmap

- [x] Generate a synthetic PostgreSQL university dataset
- [x] Build a schema catalog with table and column descriptions
- [x] Add SQL validation and read-only query execution
- [x] Add a Gemini tool-calling agent
- [x] Provide CLI and local browser interfaces
- [ ] Add automated tests and a measured evaluation set
- [ ] Require successful query evidence before presenting database claims
- [ ] Add authentication, conversation ownership, and resource limits before any hosted deployment
- [ ] Enforce sensitive-column restrictions with database grants

## Tech stack

**Python** · **Gemini (`google-genai`)** · **PostgreSQL / Neon** · **Psycopg** · **SQLGlot** · **FastAPI** · **HTML/CSS/JavaScript**

## Author

**Rohit V. Shastry** · M.S. Computer Science · Grove School of Engineering, CUNY
