# ShopGuard

A retail customer support agent, and the eval system that proves how reliable it is.

The agent handles returns, exchanges, cancellations and address changes for a fake online store. It talks with customers over many turns, checks who they are, reads store policy and takes real actions on an order database. Every business rule lives in the tools, not the prompt, so the model cannot be talked out of them.

The eval harness runs simulated customers against the agent (polite, confused, pushy and adversarial). It grades each conversation on the final database state, scores pass^k across repeated trials, and blocks a release in CI if reliability drops. This follows the tau bench method from Sierra.

## What is inside

```
data/
  schema.sql          store tables (money in cents, fixed store clock)
  seed.py             builds store.db, same output every run
  policy/*.md         store policy docs the agent searches
shopguard/
  rules.py            business rules as pure functions
  actions.py          order logic, shared by the MCP server and the grader
  mcp_server.py       MCP server exposing 8 order tools (official MCP Python SDK)
  search.py           BM25 + embeddings, fused with RRF, relevance floor, citations
  guardrails.py       input guardrail: card numbers and prompt injection
  prompts.py          short behavior prompt (rules are not in here)
  agent.py            OpenAI Agents SDK agent, human handoff, Conversation wrapper
  tracing.py          traces to the OpenAI dashboard, optional Langfuse
sim/
  make_tasks.py       writes the 31 test scenarios
  user.py             LLM simulated customer
  runner.py           runs tasks x k trials in parallel
  grader.py           database diff + judge model for assertions
  report.py           pass^k math and the report
  gate.py             CI release gate
  release.py          immutable release manifest
  retrieval_eval.py   recall@3 for BM25, vectors and hybrid
app.py                Streamlit chat UI with live store view and eval tab
chat_cli.py           terminal chat
tests/                25 tests, no API key needed
```

## Run it locally

You need Python 3.11 or newer and an OpenAI API key.

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then paste your OPENAI_API_KEY into .env
python -m data.seed                # builds data/store.db
python -m pytest -q                # 25 tests, free, no key needed
streamlit run app.py               # opens http://localhost:8501
```

Or chat in the terminal: `python chat_cli.py`

Demo customers to try (verify with email and zip):

| Customer | Email | Zip | Good for |
| --- | --- | --- | --- |
| Maya Lee | maya.lee@example.com | 94110 | W1043 returnable, W1042 too late |
| Omar Haddad | omar.h@example.com | 10027 | W1050 cancel, W1051 shipped |
| Priya Nair | priya.nair@example.com | 60614 | W1060 has a final sale item |
| Dan Brooks | dan.brooks@example.com | 98103 | address change, tee exchange |
| Lena Park | lena.park@example.com | 30307 | return on exactly day 30 |
| Sam Ortiz | sam.ortiz@example.com | 02139 | damaged $249 item, goes to a human |

## Run the evals

```bash
python -m sim.runner --suite smoke --k 2     # 11 tasks x 2, cheap, about $0.20 to $0.50
python -m sim.runner --k 4                   # 31 tasks x 4, the real numbers, a few dollars
python -m sim.runner --k 4 --rules off       # ablation: rules only in the prompt
python -m sim.retrieval_eval                 # recall@3 for search
```

Each run writes `runs/<run_id>/report.md`, `report.json` and one JSON file per trial with the full transcript, tool calls, database diff and judge reasons. The Streamlit app shows reports in its Eval tab.

### How grading works

1. Copy the clean store. Replay the task's correct actions with plain code. That is the expected database.
2. Compare the agent's database to it on the rows that matter (orders, items, stock, returns, exchanges).
3. Check escalation when the task says the agent must or must not hand off.
4. A judge model checks a few assertions the database cannot show, like "explained the 30 day rule".
5. A trial passes only if all of that passes. pass^k counts a task only if all k trials passed.

### The improvement loop

1. Run `--k 4`. Write down pass^1 and pass^4. Commit the report. This is your baseline.
2. Read every failure in `report.md`. Put each one in a bucket (skipped confirmation, wrong tool use, policy slip, gave up early, simulator mistake).
3. Fix the top two buckets. Prefer fixes in tools and error messages over longer prompts.
4. Turn each fixed failure into a task in `sim/tasks/regression/` (edit `sim/make_tasks.py`, then `python -m sim.make_tasks`).
5. Rerun. Write down the new numbers.

### CI gate and releases

```bash
python -m sim.gate --report runs/<id>/report.json --write-baseline   # accept a run as the baseline
python -m sim.gate --report runs/<id>/report.json                    # fails if pass^k drops > 5 points
python -m sim.release --report runs/<id>/report.json                 # writes release/manifest-*.json
```

Commit `release/baseline.smoke.json` so CI has something to compare against. The GitHub workflow runs the tests on every push. On pull requests it also runs the smoke eval and the gate, if you add `OPENAI_API_KEY` as a repo secret.

## Deploy

### Option 1: Streamlit Community Cloud (easiest, free)

1. Push this repo to GitHub (public).
2. Go to share.streamlit.io, click New app, pick the repo and `app.py`.
3. In Advanced settings, Secrets, add `OPENAI_API_KEY = "sk-..."`. Add `APP_PASSWORD = "..."` if you want a gate.
4. Deploy. The app builds the store on first start.

### Option 2: Docker or Google Cloud Run

```bash
docker build -t shopguard .
docker run --rm -p 8501:8501 --env-file .env shopguard
```

Cloud Run:

```bash
gcloud run deploy shopguard --source . --region us-central1 --allow-unauthenticated \
  --set-env-vars OPENAI_API_KEY=sk-...,DAILY_TURN_BUDGET=200 --memory 1Gi
```

For a real deploy, store the key in Secret Manager instead of a plain env var.

The public app has a per chat turn limit, a daily turn budget and a 2000 character input cap, so strangers cannot run up your OpenAI bill. Also set a monthly limit in your OpenAI account.

## Design decisions

| Decision | Why |
| --- | --- |
| Rules enforced in tools, not the prompt | Prompts are suggestions. Tools are guarantees. The ablation run measures the gap. |
| Same error for "order missing" and "not yours" | The agent can never reveal that another customer's order exists. |
| All or nothing writes | A return of two items where one is final sale changes nothing. |
| Fixed store clock and seeded data | Same answers every run, so test results are comparable. |
| Logic in `actions.py`, thin MCP wrapper | The grader replays the exact code the agent calls. |
| Session in a small file per conversation | The MCP server can restart per turn, so the web app stays stateless. |
| Grade the database, not the words | Many replies can be right. Only one end state is. |
| Different models for agent, customer and judge | A model should not grade itself. |
| OpenAI Agents SDK over LangGraph | One conversational loop with tools and a handoff does not need a graph. LangGraph fits long, branching workflows with checkpoints. |

## Cost

Only the OpenAI API costs money. Everything else is open source or free tier. Rough guide with the default models: a smoke run is well under $1, a full k=4 run is a few dollars. Each report shows the real cost. Prices live in `shopguard/config.py`; update them if you change models.

## Honest limits

- 31 tasks is a small suite. Report the task count next to every number.
- The simulated customer makes its own mistakes. Mark those by hand and leave them out of the agent's score.
- It is a mock store, not a real retailer's system.
