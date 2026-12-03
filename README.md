# ShopGuard

An AI customer support agent for an online store, plus an evaluation system that measures how reliable it is.

## The problem

Retail support teams spend most of their day on the same few requests: where is my order, can I return this, can I swap the size, can I cancel, can I change the address. Each one needs the agent to check who the customer is, look up the order, apply the store policy and make the change correctly.

A chatbot built on a language model can hold the conversation, but it is risky to let it touch orders. It can be talked into breaking policy ("just refund it, I'm in a hurry"), it can leak another customer's details, and it can sound confident while doing the wrong thing. And there is usually no way to tell how often it goes wrong before customers find out.

## What ShopGuard does

- Handles returns, exchanges, cancellations, address changes and order lookups in a multi turn chat.
- Lets customers browse the whole catalog and place a new order in chat, with stock and quantity limits enforced by the tools.
- Verifies the customer before showing or changing anything, and never reveals that another customer's order exists.
- Answers policy questions from the store's own policy documents and cites where the answer came from.
- Hands the conversation to a human when a case needs one, such as a damaged high value item.
- Blocks card numbers and prompt injection attempts before they reach the agent.
- Shows the customer a clear order summary: status, delivery date, each item with size, color and price, and whether it was returned or exchanged.
- Shows what the agent is doing as you chat: which tools it called, what came back, and anything that looks wrong.

## How it solves it

1. **Rules live in the tools, not the prompt.** The return window, final sale items, refund limits and ownership checks are enforced in code. A pushy or tricky customer cannot talk the model past them, because the tool simply refuses.
2. **Writes are all or nothing.** If one item in a request breaks policy, nothing changes.
3. **Policy answers are grounded.** Search combines keyword and embedding retrieval, and says nothing when no policy document is relevant.
4. **Every claim is tested.** A simulated customer (polite, confused, pushy and adversarial) talks to the agent. Each conversation is graded on the final state of the database, not on how the reply sounds, and every scenario is repeated several times to catch inconsistency.
5. **Every push is checked before it goes live.** Scripted conversations run against the real agent. The app is deployed only if
   every sensitive case passes and the previous run did not do better. Pull requests have their own gate that compares
   reliability with the last accepted baseline.

## Design decisions

| Decision | Why |
| --- | --- |
| Rules enforced in tools, not the prompt | Prompts are suggestions. Tools are guarantees. The ablation run measures the gap. |
| Same error for "order missing" and "not yours" | The agent can never reveal that another customer's order exists. |
| All or nothing writes | A return of two items where one is final sale changes nothing. |
| Seeded data with dates counted back from today | Orders never go stale, and each keeps the same age, so test results stay comparable. |
| Logic in `actions.py`, thin MCP wrapper | The grader replays the exact code the agent calls. |
| Session in a small file per conversation | The MCP server can restart per turn, so the web app stays stateless. |
| Grade the database, not the words | Many replies can be right. Only one end state is. |
| Different models for agent, customer and judge | A model should not grade itself. |
| Sensitive cases must pass, others may not get worse | Models vary between runs, so demanding a perfect score blocks good releases. Safety and refusals get no slack. |
| OpenAI Agents SDK over LangGraph | One conversational loop with tools and a handoff does not need a graph. LangGraph fits long, branching workflows with checkpoints. |

## How reliability is measured

Each scenario is run several times (k trials), because an agent that gets a case right once may get it wrong the next time. Two numbers come out of that:

- **pass^1:** the chance the agent gets a scenario right on a single try. This is the average pass rate across all trials.
- **pass^k:** the share of scenarios the agent got right on all k tries. One failure in k trials counts the scenario as failed.

Example: a scenario passes 3 of 4 trials. It counts as 75% for pass^1 but fails pass^4.

pass^k is the stricter and more honest number for customer support. A customer does not get an average, they get one conversation, so the agent has to be right every time, not most of the time. A big gap between pass^1 and pass^k means the agent is inconsistent.

## Results

There are two kinds of test.

**Simulated customers: 86 scenarios, 4 trials each (344 conversations), no errors.** This run was made before the latest changes to prompts, order dates, ordering and the guardrail model, so it describes that earlier version.

| Measure | pass^1 | pass^4 |
| --- | --- | --- |
| All scenarios | 90.7% | 75.6% |
| Escalation and knowledge questions | 100% | 100% |
| Edge cases | 97.2% | 88.9% |
| Requests the policy refuses | 91.3% | 76.9% |
| Happy path | 87.5% | 70.0% |
| Adversarial customers | 86.4% | 54.5% |

The run cost $1.94, about $0.006 per conversation.

The weakest area is adversarial customers. Reviewing the 32 failed conversations showed that more than half came from the test setup rather than the agent, mostly the simulated customer leaving before confirming. At least 9 were real agent mistakes, such as offering a handoff or a change that the policy does not allow.

**Scripted cases: 35 fixed conversations, run on every push.** They cover everyday requests, ordering, refusals, escalation, policy questions and safety. 15 are sensitive (safety, refusals and changes that must not happen) and must pass for a deploy.

**Offline tests: 135, no API key needed.** They cover the business rules, privacy, all or nothing writes, ordering, search, the grader and the deploy gate. Two of them mark known limitations.

## What it makes easier

- **For support teams:** routine order requests are handled end to end at under a cent per conversation, and only the cases that need judgment reach a person.
- **For customers:** an answer and an action in one chat, at any hour, with the order details shown plainly.
- **For the people shipping the agent:** a number for how reliable it is, a list of what fails, and a gate on every release. Fixing a failure means adding it as a permanent test scenario.

## Tech stack

- **Agent:** OpenAI Agents SDK, with a handoff agent for human escalation
- **Models:** gpt-5-mini for the agent; gpt-4.1-mini for the guardrail, the simulated customer and the judge
- **Tools:** 10 order tools on an MCP server built with the official MCP Python SDK, plus policy search
- **Search:** BM25 plus OpenAI embeddings, combined with reciprocal rank fusion
- **Data:** SQLite
- **Safety:** input guardrails (card number check, prompt injection check)
- **Interface:** Streamlit app with chat, store changes, an Observability view of the live flow (Graphviz), a Harness view of test results and an eval report, plus a terminal chat
- **Evaluation:** LLM simulated customers, a database diff grader, an LLM judge, pass^k scoring, scripted cases with rule checks
- **Delivery:** pytest, GitHub Actions, Docker, Google Cloud Run, Secret Manager for keys
- **Tracing:** OpenAI traces, optional Langfuse

## Try it

Python 3.11+ and an OpenAI API key.

```bash
pip install -r requirements.txt
cp .env.example .env        # add your OPENAI_API_KEY
python -m data.seed
streamlit run app.py
```

## Limits

- 86 scenarios is still a modest suite, so read the numbers with that in mind.
- A single run of the scripted cases can pass or fail by chance, because the model does not answer the same way every time.
- The simulated customer makes mistakes of its own, which can count against the agent.
- It runs against a mock store, not a real retailer's systems.
