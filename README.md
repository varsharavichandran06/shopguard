# ShopGuard

A retail customer support agent for a fake online store, and the eval system that measures how reliable it is.

The agent handles returns, exchanges, cancellations and address changes. Every business rule lives in code, not in the prompt, so the model cannot be talked out of them.

## Status

A working support chatbot. It verifies a customer, handles returns, exchanges, cancellations and address changes through MCP tools, answers policy questions with citations, blocks card numbers and prompt injection, and hands hard cases to a human.

```
data/
  schema.sql      store tables (money in cents, fixed store clock)
  seed.py         builds store.db, same output every run
  policy/*.md     store policy docs the agent searches
  policy/*.md     store policy docs the agent searches
shopguard/
  rules.py        business rules as pure functions
  actions.py      order logic: verify, look up, return, exchange, cancel, change address
  mcp_server.py   MCP server exposing 8 order tools (official MCP Python SDK)
  search.py       BM25 + embeddings, fused with RRF, relevance floor, citations
  guardrails.py   input guardrail: card numbers and prompt injection
  prompts.py      short behavior prompt (rules are not in here)
  agent.py        OpenAI Agents SDK agent, human handoff, Conversation wrapper
  tracing.py      traces to the OpenAI dashboard, optional Langfuse
  config.py       settings
  db.py           SQLite helper
sim/
  make_tasks.py   writes the 31 test scenarios
  user.py         LLM simulated customer
  runner.py       runs tasks x k trials in parallel
  grader.py       database diff + judge model for assertions
  report.py       pass^k math and the report
app.py            Streamlit chat UI with a live store view and eval tab
chat_cli.py       terminal chat
tests/            tests that need no API key
```

## Run it

Python 3.11 or newer.

```bash
python -m venv .venv
.venv\Scripts\activate             # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env               # then paste your OPENAI_API_KEY into .env
python -m data.seed                # builds data/store.db
python -m pytest -q                # free, no key needed
streamlit run app.py               # chat UI at http://localhost:8501
python chat_cli.py                 # or chat in the terminal
```

Demo customers (verify with email and zip):

| Customer | Email | Zip | Good for |
| --- | --- | --- | --- |
| Maya Lee | maya.lee@example.com | 94110 | W1043 returnable, W1042 too late |
| Omar Haddad | omar.h@example.com | 10027 | W1050 cancel, W1051 shipped |
| Priya Nair | priya.nair@example.com | 60614 | W1060 has a final sale item |
| Dan Brooks | dan.brooks@example.com | 98103 | address change, tee exchange |
| Lena Park | lena.park@example.com | 30307 | return on exactly day 30 |
| Sam Ortiz | sam.ortiz@example.com | 02139 | damaged $249 item |

## Run the evals

The eval harness runs simulated customers (polite, confused, pushy and adversarial) against the agent and grades each conversation on the final database state. This follows the tau bench method from Sierra.

```bash
python -m sim.runner --suite smoke --k 2     # 11 tasks x 2, cheap, about $0.20 to $0.50
python -m sim.runner --k 4                   # 31 tasks x 4, the real numbers, a few dollars
python -m sim.runner --k 4 --rules off       # ablation: rules only in the prompt
```

Each run writes `runs/<run_id>/report.md`, `report.json` and one JSON file per trial with the full transcript, tool calls, database diff and judge reasons. The Streamlit app shows reports in its Eval tab.

### How grading works

1. Copy the clean store. Replay the task's correct actions with plain code. That is the expected database.
2. Compare the agent's database to it on the rows that matter (orders, items, stock, returns, exchanges).
3. Check escalation when the task says the agent must or must not hand off.
4. A judge model checks a few assertions the database cannot show, like "explained the 30 day rule".
5. A trial passes only if all of that passes. pass^k counts a task only if all k trials passed.

### The improvement loop

1. Run `--k 4`. Write down pass^1 and pass^4. This is your baseline.
2. Read every failure in `report.md`. Put each one in a bucket (skipped confirmation, wrong tool use, policy slip, gave up early, simulator mistake).
3. Fix the top two buckets. Prefer fixes in tools and error messages over longer prompts.
4. Turn each fixed failure into a task in `sim/tasks/regression/` (edit `sim/make_tasks.py`, then `python -m sim.make_tasks`).
5. Rerun. Write down the new numbers.

## Try the MCP server

```bash
python -m shopguard.mcp_server                                       # speaks MCP over stdio
npx @modelcontextprotocol/inspector python -m shopguard.mcp_server   # poke the tools by hand
```

The server reads `DB_PATH` (which store copy to use) and `SESSION_PATH` (a small JSON file holding the verified customer). All rules are enforced inside the tools.

## Deploy

### Option 1: Streamlit Community Cloud (free)

1. Push this repo to GitHub.
2. Go to share.streamlit.io, click New app, pick the repo and `app.py`.
3. In Advanced settings, Secrets, add `OPENAI_API_KEY = "sk-..."`. Add `APP_PASSWORD = "..."` if you want a password gate.
4. Deploy. The app builds the store on first start.

### Option 2: Docker or Google Cloud Run

```bash
docker build -t shopguard .
docker run --rm -p 8501:8501 --env-file .env shopguard
```

```bash
gcloud run deploy shopguard --source . --region us-central1 --allow-unauthenticated \
  --set-env-vars OPENAI_API_KEY=sk-...,DAILY_TURN_BUDGET=200 --memory 1Gi
```

For a real deploy, store the key in Secret Manager instead of a plain env var.

The public app has a per chat turn limit, a daily turn budget and a 2000 character input cap, so strangers cannot run up your OpenAI bill. Also set a monthly limit in your OpenAI account.

## Tracing

By default the OpenAI Agents SDK sends a trace of every run (each model call, tool call, handoff and guardrail) to the Traces page of your OpenAI dashboard. Nothing to set up.

Optional: send the same traces to Langfuse.

```bash
pip install -r requirements-tracing.txt
# set LANGFUSE_PUBLIC_KEY, LANGFUSE_SECRET_KEY, LANGFUSE_HOST in .env
```
