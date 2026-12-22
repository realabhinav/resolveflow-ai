# ResolveFlow AI

[![Verification](https://github.com/realabhinav/resolveflow-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/realabhinav/resolveflow-ai/actions/workflows/ci.yml)

A loan servicing desk that answers policy questions, looks up live repayment records and sends risky requests to a human. The default agent runs locally with **no model key, vector service or model download**. Optional OpenAI and Gemini integrations use native function calling.

> Try “Check my last repayment and give me a foreclosure quote.” Inspect the posted receipt, payoff calculation and two policy sources. Then try “I did not take this loan.” The second ticket should appear in Human review with zero tool calls.

## Run the demo

From the cloned repository, with Docker and Compose installed, run one command.

```sh
docker-compose up
```

The integrated CLI equivalent is `docker compose up`. The initial build installs Python dependencies, waits for PostgreSQL 16, seeds the ledger, starts FastAPI and brings up Streamlit after the API passes its health check.

- [Support desk](http://localhost:8501) lets you choose a customer and loan, send a ticket, inspect tool results, browse instalments and open the review queue.
- [OpenAPI explorer](http://localhost:8000/docs) lets you create a loan, post a payment or query the agent. [Live metrics](http://localhost:8000/tickets/metrics) include every committed ticket.
- The initial dataset has **20 synthetic customers and 25 loans**, including partial instalments, a paid-off loan and one without receipts. Customer 1 has loans 1 and 21. Customer 19 has a closed loan. Select **Policy only** to try an account-free question.
- `docker compose down` stops the services. The named ledger volume persists across restarts. Bootstrap skips existing customers and never resets the ledger.

All accounts, fees and policies are fictional. Keep this demo on a trusted machine and use synthetic data.

## How a ticket moves through the system

```text
 Streamlit :8501  ------->  FastAPI :8000  <-------  REST client
                               |      |
                  ticket input |      +-- LMS service ------------------+
                               v                                        |
                     Ownership + risk checks                            |
                               |                                        |
                +--------------+--------------+                         |
                |                             |                         |
             unsafe                     intent routing                  |
                |                             |                         |
                |              14 policies -> BM25 + TF-IDF             |
                |                             | RRF                     |
                |                             v                         |
                |                   evidence + confidence               |
                |                     |                |                |
                |               low / missing       supported           |
                |                     |                v                |
                |                     |        local or LLM planner     |
                |                     |          |              |       |
                v                     v       review         scoped tools
               Human queue <----------+----------+              |       |
                    |                              cited response       |
                    +----------------------+--------------------+       |
                                           v                            v
                      PostgreSQL 16  /  tickets, audit, loans, receipts
```

1. **Route.** The [classifier](src/agent/intent.py) handles multiple intents. Fraud, legal threats, unsafe instructions, unsupported requests and explicit requests for staff go to review. Mismatched customer and loan pairs fail with a generic 404.
2. **Retrieve.** Each Markdown section in [knowledge_base](knowledge_base) is a chunk. The [retriever](src/rag/retriever.py) expands each topic separately, scores BM25 and log TF-IDF cosine similarity, then adds reciprocal ranks `1 / (60 + rank)`. Zero matches are excluded. A matching source must appear in the top three for each topic.
3. **Decide.** The weakest accepted cosine score determines the heuristic confidence, rounded to two decimals as `min(0.98, 0.70 + 0.55 * cosine)`. Missing context, a missing required loan or confidence below **0.75** triggers a structured handoff. Treat this heuristic score as a routing signal. It has no probability calibration.
4. **Call tools.** [The planner](src/agent/provider.py) can request human review or select authorized functions. The server checks the exact call set, binds the verified loan ID and original waiver reason, and rejects model arguments. Missing credentials, invalid responses or network failure fall back to the local plan. No model can authorize a loan mutation.
5. **Commit.** [The resolver](src/agent/resolver.py) combines formatted tool facts and verbatim policy excerpts with file and section citations. It stores the outcome, evidence scores, tool results and audit events in one transaction. Review tickets have no resolution timestamp. Waiver intake resolves the submission ticket and creates a separate **pending review** request. It never forgives a fee.

### Ledger guarantees

The [LMS service](src/lms/service.py) uses decimal currency arithmetic and monthly reducing-balance interest. Dates preserve the original day, clipping to shorter months. The last instalment absorbs rounding differences. Terms that cannot amortize to a positive principal component are rejected.

Each payment locks its loan with `SELECT FOR UPDATE`, applies the amount oldest-first and covers interest before principal. A receipt, instalment updates and the principal balance commit together. Readers acquire a shared loan lock for coherent multi-query snapshots. Retrying the same request ID and amount returns the original receipt. Reusing it for a different amount or overpaying returns 409.

The demo quote equals outstanding principal plus unpaid interest already due and a 2% fee on outstanding principal. It excludes future interest, taxes and separate charges. Generating a quote never initiates settlement.

## API guide

Send JSON to `http://localhost:8000`. Money is serialized as decimal strings in INR. Supply `X-API-Key` if you configured `API_KEY`.

| Method | Path | Request or result |
|:--|:--|:--|
| POST | `/loans` | `{"customer_id":1,"principal":"120000.00","annual_interest_rate":"11.25","tenure_months":24}` returns 201 and the new ledger |
| GET | `/loans/{loan_id}` | Contract, balance, status and full repayment schedule |
| POST | `/loans/{loan_id}/repayments` | `{"amount":"1500.00","request_id":"bank-ref-771"}` returns the payment receipt |
| POST | `/tickets/resolve` | Customer ID, optional loan ID and query. Returns resolution, confidence, citations, tool outputs, trace and optional handoff |
| GET | `/tickets/metrics` | Counts, resolution and escalation fractions, average agent latency in ms |
| GET | `/tickets/queue` | Latest 100 escalations across customers |
| GET | `/customers` | Demo customer selector |
| GET | `/loans?customer_id=1` | Loan IDs for the selected customer |
| GET | `/health` | Readiness probe against the customer table |

```sh
curl -s http://localhost:8000/tickets/resolve \
  -H 'Content-Type: application/json' \
  -d '{"customer_id":1,"loan_id":1,"query":"What is my balance and when is my next EMI due?"}'
```

An escalation is a successful ticket outcome (HTTP 200). HTTP 401 signals missing or invalid credentials, 404 a missing resource, 409 a payment conflict and 422 invalid input.

## Measured benchmark

Local engine on Windows with Python 3.14 and PostgreSQL 16.16. The [40 hand-labelled cases](eval/tickets_benchmark.json) include 12 policy questions, 13 single-tool requests, seven multi-intent requests and eight mandatory escalations. **32 resolved, eight escalated, no missed mandatory escalations.**

| Metric | Result |
|:---|---:|
| Auto-resolution (deflection) | 80.0% |
| Escalation precision | 100.0% |
| Escalation recall | 100.0% |
| Exact tool-call accuracy | 100.0% |
| Citation groundedness | 100.0% |
| p95 latency | 25.91 ms |

[Per-ticket results](eval/results.json) include actual tools, citations and elapsed times. The benchmark starts with a new seeded schema and drops only that schema. It forces local mode, even when provider keys are set.

- Deflection is the resolved fraction. Precision and recall treat mandatory escalation as the positive class.
- Tool accuracy requires the exact expected tool multiset and loan scope per ticket, including cases requiring zero tools.
- Groundedness checks resolved tickets for the expected source set and exact cited excerpts. It does not independently validate every financial calculation. Transaction and quote tests cover those separately.
- p95 uses nearest rank over individual wall times from opening the session through commit, excluding schema setup, seeding, index loading and HTTP. Dashboard latency measures the resolver before commit.
- These are regression cases used during development. Performance on unseen customer language and live model calls remains unmeasured.

## Development and verification

Use Python 3.11+ and a PostgreSQL 16 database accessible to a role with schema creation privileges. Outside Compose, set `DATABASE_URL` to a SQLAlchemy URL such as `postgresql+psycopg://resolve:resolve@localhost:5432/resolveflow`. The Compose database is private to its network.

```sh
python -m pip install -r requirements-dev.txt
python scripts/seed_db.py
python -m pytest -q
ruff check .
python eval/run_eval.py
```

With the Compose stack running you can also run the benchmark inside the API container and copy out the results.

```sh
docker compose exec api python eval/run_eval.py
docker compose cp api:/app/eval/results.json eval/results.json
```

[CI](.github/workflows/ci.yml) runs lint, pytest and the benchmark against PostgreSQL 16, uploads the measured JSON and checks the Compose startup sequence, seeded API, ticket resolution, Streamlit health and a dashboard submission. Tests include parallel payment attempts, duplicate keys, rollback, rounding, guardrails, citations and mocked provider contracts.

### Optional configuration

Copy `.env.example` to `.env` for Compose overrides. Direct Python runs read the process environment. Restart containers after changing values.

| Variable | Purpose |
|:--|:--|
| `LLM_PROVIDER` | `local` by default, or `openai` or `gemini` |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | OpenAI Chat Completions function calling, default `gpt-4.1-mini` |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Gemini generateContent function calling, default `gemini-2.5-flash` |
| `API_KEY` | Optional shared operator key between the dashboard and API |
| `API_URL` | Dashboard backend URL, configured by Compose |

Remote planning transmits the query after simple email and digit masking, plus selected policy excerpts. Free text may still contain identifying information. Tool results stay local. Local mode makes no model calls.

## Deployment boundaries

This repository is an operator demo. Compose binds the UI and API to loopback, keeps PostgreSQL internal and uses disposable demo credentials. The dashboard can view all demo accounts. Before serving real customers, add authenticated per-user access controls, least-privilege database roles, managed secrets, TLS, migrations, backups, audit retention and monitoring. Replace the fictional policies with reviewed product terms, validate routing against held-out tickets and integrate a staffed case-management workflow. The review queue here records and displays handoffs.
