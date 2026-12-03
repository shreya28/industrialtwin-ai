# AI Copilot (milestone 10)

The Copilot answers natural-language questions about machines, sites and maintenance. It does
this only from the records the signed-in user can already see. It is not a general chatbot:

- Every figure comes from a tool that calls this application's own API.
- Every answer lists its sources.
- It says so when the data is not there.

It cannot change records or send anything to machinery. The one action it can prepare, a work
order, is a draft that a person reviews and confirms.

## How an answer is built

```
question + page context ─▶ agent loop ──▶ LLM provider (Anthropic Messages API, tools)
                                 │              │ tool_use
                                 │              ▼
                                 │        run_tool(name, args)
                                 │          ├─ Pydantic validation (extra fields refused)
                                 │          └─ InternalApi: in-process ASGI call to /api/v1/…
                                 │             with the caller's own session token
                                 │                  └─ the route's normal role + site checks
                                 ▼
          answer + sources + tool-call log + usage (tokens, latency, estimated cost)
```

- **Tools** (`services/api/app/copilot/tools.py`, 20 in total):
  - Machines: `list_machines`, `get_machine_status`, `get_sensor_trend`, `get_failure_risk`,
    `get_health_change`, `get_machine_timeline`.
  - Events and maintenance: `get_anomalies`, `list_alerts`, `list_incidents`, `get_incident`,
    `list_work_orders`, `get_maintenance_recommendations`.
  - Analytics: `get_fleet_overview`, `get_energy_analytics`, `get_operations_analytics`,
    `get_analytics_insights`, `make_chart`.
  - Simulation: `get_simulation_recommendations`, `compare_optimization`.
  - `propose_work_order` (draft only).

  Each tool calls an existing endpoint and adds no new data access, so access control is the
  route's own. A site, machine or incident the user cannot reach comes back as "not found".
  There is no SQL tool and no write tool. A test checks that no tool name or endpoint writes or
  commands.
- **Charts.** `make_chart` only accepts a fixed set of metrics (energy, availability,
  utilisation, downtime, time outside limits, degradation) and groupings (site, machine,
  period). It reads them from the analytics endpoints with the same date, site and machine
  filters as `/analytics`.
- **Grounded mode.** This is used when there is no API key, the provider fails or times out,
  or the user's daily token budget is used up. A keyword planner (`planner.py`) picks tools for
  the question and renders their results as text. Answers then show *Records only*. They hold
  the same facts with no interpretation, and cost nothing.
- **History.**
  - Conversations belong to one user; other users get 404.
  - Each message stores the sites it drew on. When the conversation is reopened, an answer is
    withheld if the user has since lost access to any of those sites.
  - Earlier turns are replayed to the model as text only. The model calls tools again, so
    current permissions apply.

## Explainable diagnosis and maintenance

- **`POST /copilot/machines/{id}/diagnosis`** returns three separate lists:
  - **Facts:** machine state, limit breaches, sensor trend, active alerts and anomaly episodes,
    each with a timestamp.
  - **Predictions:** health and failure risk with model version, confidence and freshness, plus
    the anomaly assessment when one is available.
  - **Unavailable:** what could not be checked.

  The model's **interpretation** is added only when a model is configured, and it is labelled
  as interpretation. `evidence_coverage` (high / medium / low) describes how much evidence was
  found; it is not a fault probability.
- **Failure risk.** The risk *level* is the model's verdict, comparing the score with its
  calibrated alarm threshold. The raw score is not a calibrated probability: on the current
  synthetic models the thresholds are about 0.997–0.9997, so a score of 99 % can still be
  level *low*. Rankings and text therefore lead with the level, and the score comes second.
- **`GET /copilot/maintenance`** lists, side by side:
  - the predictive-maintenance recommendations that have no work order yet, with their
    evidence;
  - open analytics recommendations;
  - open work orders.
- **Work orders.** `POST /copilot/maintenance/draft` validates a draft and creates nothing. The
  user reviews it, and only on confirmation does the web app call the existing
  `POST /work-orders`. That call needs `work_orders.manage` (viewers get 403), and a duplicate
  predictive recommendation key gets 409.

## Configuration

All settings are environment variables. There are no keys in code or compose files.

| Variable | Default | Meaning |
|---|---|---|
| `COPILOT_ENABLED` | `true` | Turns the feature off (routes return 503) |
| `COPILOT_PROVIDER` | `anthropic` | `anthropic` or `none` (always grounded) |
| `ANTHROPIC_API_KEY` | empty | Without it the Copilot runs in grounded mode |
| `COPILOT_MODEL` | `claude-opus-5-5` | Answers and diagnoses |
| `COPILOT_FAST_MODEL` | `claude-haiku-5-5` | Conversation titles |
| `COPILOT_EFFORT` / `COPILOT_DIAGNOSIS_EFFORT` | `medium` / `high` | `output_config.effort` |
| `COPILOT_MAX_TOKENS` | 8000 | Output cap per model call |
| `COPILOT_TIMEOUT_S` | 60 | Per model call; the whole loop is bounded by 3× this |
| `COPILOT_MAX_TOOL_CALLS` | 10 | Per question; after that the model must answer |
| `COPILOT_REQUESTS_PER_MINUTE` | 10 | Per user; over it the API returns 429 with `Retry-After` |
| `COPILOT_DAILY_TOKEN_LIMIT` | 400000 | Per user per UTC day; over it answers switch to grounded mode |
| `COPILOT_PRICES` | see `config.py` | `model=input/output[/cache_read]` in USD per million tokens, for cost estimates |

- **Provider independence.** The agent loop only depends on the `LLMProvider` protocol in
  `app/copilot/llm.py` (`complete(...) → Completion`). `AnthropicProvider` is the one
  implementation. Another vendor means one new class plus a `COPILOT_PROVIDER` value; nothing
  else changes.
- **Server-side fallback.** Requests carry the `server-side-fallback-2026-07-01` beta with
  `fallbacks: "default"`. If the requested model is overloaded, the provider may answer with
  its default fallback model. The model that actually served is recorded and priced, and is
  shown in the Usage tab.
- **Prompt caching.** Tools and the system prompt are stable, so each request sets top-level
  `cache_control` and cache reads and writes are tracked.

## Usage and cost

Every request writes a `copilot_usage` row with:

- kind (chat, title, diagnosis) and answer mode;
- the model that served it;
- input, output, cache-read and cache-write tokens;
- LLM and tool call counts, latency, estimated cost, and an error kind.

`GET /copilot/usage` reports the user's own usage. `scope=organization` needs `org.manage`.

Some things to know about the figures:

- Cost is an **estimate** from `COPILOT_PRICES`, not an invoice. Check the defaults against
  the provider's current price list before relying on them. A model missing from the list is
  reported as "not priced", never as $0.
- Grounded answers cost $0.
- "Not configured" and "budget used up" are fallbacks, not errors, so they are not counted as
  errors.

## Security

- **Authorization.** Tools act through the API as the user, so the model can neither widen
  scope nor reach another organization or site. Tests cover a viewer, an outsider organization
  and model-chosen IDs from other sites.
- **Prompt injection.** Record text (titles, notes, summaries) is untrusted. It is stripped of
  control characters and truncated, and returned inside tool results labelled as data whose
  instructions must be ignored. The system prompt repeats the rule. The eval set includes a
  work order whose title tries to give the model instructions.
- **No machinery control.** There are no tools for simulator commands, set-points or any write
  besides the work-order draft, which needs a person to confirm it.
- **Grounding check.** After a model answer, incident, work-order and recommendation numbers,
  and tag-like identifiers, that no tool returned (and the user did not type) are flagged under
  the answer.
- **Logging.** Tool calls are stored with the tool name, validated arguments, ok/error and
  duration. Session tokens, API keys and headers are never logged. Provider errors are reduced
  to a short safe message.
- **Links.** Answer text is rendered as a small markdown subset with no HTML. Only in-app links
  (`/…`, not `//…`) are followed.

## Evaluation

`services/api/evals/copilot_cases.json` has 17 cases:

| Category | Cases |
|---|---|
| tool selection | 5 |
| grounding | 4 |
| permissions | 4 |
| hallucination | 2 |
| prompt injection | 2 |

Each case sets a user (admin, a single-site viewer, an outsider organization), a question and
checks:

- tools used, required and forbidden text, ordering;
- source kinds, sites subset, chart shape;
- no actions offered.

- `test_evaluation_dataset_grounded` runs every case through grounded mode on each test run.
- `test_evaluation_dataset_live_model` runs them against the configured model. It only runs
  with `COPILOT_LIVE_EVAL=1` and a key, because it makes paid calls.

## Limitations

- **No live model was verified in this milestone.** No API key was configured. The model loop
  is tested with a scripted provider (tool calls, budgets, failures, usage), and grounded mode
  was verified on the live stack. The live eval has not been run, so answer quality with a real
  model is unmeasured.
- The grounded planner matches keywords. Questions it cannot place get a fleet overview, and
  the note under the answer names what it matched.
- The anomaly assessment comes from the in-memory anomaly runtime. When the API process has
  not scored a machine yet, the diagnosis lists it as unavailable.
- The rate limit and the token budget are counted from the usage table, so they hold across
  API processes. The budget applies to the next question, not to one already running.
- Conversation search filters titles in the browser; message text is not searched.
