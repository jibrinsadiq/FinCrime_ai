# 03. Agent Architecture, Autonomy, Orchestration, Failure Handling, Framework, Tools

## 3.1 Agents (maximum 4: 1 supervisor + 3 specialists)
Design constraint (Day 1): **no more than 4 agents**. Work that does not need an LLM is done by deterministic services, so the agents stay few and focused.

| # | Agent | Responsibility | Tools (allowlist) | Output into case state |
|---|---|---|---|---|
| 1 | **Supervisor** | Reads the case and pre-computed facts, decides which specialists to call and in what order, decides when evidence is sufficient, merges findings, resolves conflicts between agents | `route_to_agent`, `get_case_summary` (no data tools) | Plan, routing decisions with reasons, merged findings |
| 2 | **Transaction & Network Investigator** | How the money moved and who it connects: structuring, velocity, pass-through, round-tripping, high-risk geographies, mule rings, shell-company layering, paths to sanctioned/high-risk entities | `get_transactions`, `run_typology_rules`, `get_account_profile`, `get_entity_graph`, `find_cycles`, `shortest_path_to_risk` (+ `graph_rag_query` on Day 5) | Typology flags, supporting transaction IDs, network findings + subgraph for the UI |
| 3 | **KYC & Screening** | Who the customer is: profile consistency, expected vs actual activity, sanctions/PEP screening, adverse media, overdue reviews, UBO/director links | `get_customer_kyc`, `screen_sanctions_pep`, `search_adverse_media` | KYC risk view, screening hits with match scores, KYC gaps |
| 4 | **Compliance & Reporting** | What it means and what to write: maps findings to FATF typologies and internal policy (RAG with citations), checks thresholds, recommends a disposition, drafts the 5W+H SAR-style narrative and evidence table | `search_regulations`, `search_policies`, `search_past_cases` (keyword search until Day 5 RAG), `get_risk_score`, `get_case_state` | Regulatory mapping with citations, recommendation, draft report with a citation per claim |

Not agents (deterministic services): rules engine, sanctions/PEP screening engine, graph metrics, XGBoost scorer + SHAP, report template renderer, PII redactor, validators, audit logger.

**Why these 4:**
- Each specialist owns one question an investigator asks: *how did the money move* (Transaction & Network), *who is the customer* (KYC & Screening), *what does it mean and what do we file* (Compliance & Reporting).
- Transaction and graph analysis share the same data (transactions are the graph's edges), so one agent with both toolsets avoids passing large transaction lists between agents.
- Compliance mapping and narrative drafting both depend on regulation/policy retrieval and citations, so they share an agent and its RAG tools.
- Permissions stay separated where it matters: only the KYC agent sees KYC files and screening tools; only the Investigator sees raw transactions and the graph; the Compliance & Reporting agent works from the case state and the knowledge base.
- Trade-off: the Investigator has a larger toolset (7 tools), so its prompt is longer and tool-selection accuracy must be watched in evaluation. If it drops below target, split prompts into two modes (transaction mode, network mode) within the same agent rather than adding an agent.

## 3.2 Autonomy levels
| Level | Description | Used for |
|---|---|---|
| L0 Deterministic | No LLM | Rules, screening, scoring, validation |
| L1 Assist | LLM summarises/explains, no tool choice | Narrative drafting step of Compliance & Reporting |
| L2 Bounded autonomy | LLM picks tools from a fixed allowlist, max N steps, read-only | Investigator, KYC & Screening, Compliance & Reporting |
| L3 Orchestration autonomy | LLM chooses which agents to call and when to stop, within a step and cost budget | Supervisor |
| L4 Action autonomy | Agent changes the outside world | **Not allowed**. All state-changing actions (close, escalate, file) need human approval |

Budgets per case (configurable): max 8 supervisor steps, max 8 tool calls per specialist invocation, max token budget (e.g. 60k), max wall-clock 90 s.

## 3.3 Orchestration
- **Pattern:** supervisor / hierarchical, built as a LangGraph `StateGraph`.
- **Flow:**
  1. `preprocess` node (deterministic): load data, run rules, screening, graph metrics, risk score.
  2. `triage` node (deterministic): low-risk + no hits → straight to Compliance & Reporting with "likely false positive"; otherwise to supervisor.
  3. `supervisor` node: chooses the next agent(s) or `FINISH`. Investigator and KYC & Screening are independent, so they can run in parallel (fan-out) and join.
  4. Specialist nodes return findings into the shared state.
  5. `compliance_reporting` node: always runs last; maps findings to typologies/policy and drafts the narrative.
  6. `validate` node (deterministic): schema, citations exist and resolve, PII policy, consistency with risk score. On failure, one repair pass back to Compliance & Reporting.
  7. `human_approval` node: LangGraph `interrupt()` pauses until an analyst decides.
  8. `finalise` node: writes decision, audit record, closes case.
- **Routing:** structured output (`{"next": ["investigator", "kyc_screening"], "reason": "..."}`) validated against the enum `investigator | kyc_screening | compliance_reporting | FINISH`; invalid output → retry once, then deterministic fallback route (rules hits → Investigator; screening hits or KYC gaps → KYC & Screening; always end with Compliance & Reporting).

## 3.4 Failure handling
| Concern | Design |
|---|---|
| **Retries** | Exponential backoff with jitter (e.g. `tenacity`): 3 attempts for LLM/API transient errors (429, 5xx, timeouts). No retry on 4xx validation/auth errors. |
| **Idempotency** | Every tool call carries an idempotency key `hash(case_id, agent, tool, params)`. Results cached in the case state / tool-result store, so a retried or resumed step does not re-execute or double-write. State-changing endpoints (`/cases/{id}/decision`) require an `Idempotency-Key` header. |
| **Timeouts** | Per tool call (e.g. 10 s), per LLM call (e.g. 30 s), per agent (e.g. 45 s), per case (e.g. 90 s). |
| **Fallbacks** | Primary LLM → secondary LLM/model tier; LLM routing → deterministic routing table; RAG failure → proceed with "no regulatory citation available" flag; agent failure → mark section "incomplete" and continue, never silently drop. |
| **Loop / runaway protection** | Max steps, max repeated same-agent calls, token budget; exceeding any → stop and send to human with partial findings. |
| **Checkpointing / resume** | LangGraph checkpointer (SQLite locally, Postgres in cloud). A crashed case resumes from the last completed node. |
| **Output validation** | Pydantic schemas for every agent output; one repair retry with the validation error; then fail-safe. |
| **Dead-letter** | Cases that fail after all fallbacks go to a "needs manual investigation" queue with the error recorded. |
| **Circuit breaker** | If an external dependency fails repeatedly, skip it for a cool-down period and flag affected cases. |

## 3.5 Framework
**Recommended: LangGraph** (single framework end to end).
- Explicit state graph = predictable, testable control flow (good for regulated use).
- Built-in checkpointing, `interrupt()` for human-in-the-loop, parallel branches, streaming.
- Works with any LLM provider via LangChain integrations; traceable via LangSmith or OpenTelemetry.

Alternatives considered: Microsoft AutoGen / Semantic Kernel (good Azure fit, less explicit graph control), CrewAI (fast to prototype, less control), OpenAI/Claude Agent SDKs (provider-tied). Decision: LangGraph (D5).

## 3.6 Tool access
- Tools are typed Python functions with Pydantic input/output schemas, exposed to agents via a **tool registry**.
- Each agent receives **only its allowlisted tools** (see 3.1). The registry enforces the allowlist server-side; the LLM cannot call a tool it was not given.
- All data tools are **read-only**. The only write tools (`record_decision`) are not available to any agent, only to the human approval API.
- Tools call the FastAPI service layer (not the DB directly), so the same auth, ABAC filters and audit apply to agents and humans.
- Tool calls run **on behalf of the user** (user's identity/claims propagated), so an agent never sees data the analyst could not see.
- Parameter validation: ranges, ID formats, max date windows, max rows returned.
- Optional: expose tools over MCP later for reuse by other clients.

## 3.7 As built on Day 3
- Every specialist also gets one extra tool, `submit_findings`, whose arguments are the agent's output schema (`src/fincrime/agents/schemas.py`). A deterministic validator rejects ids that do not exist, that the user cannot see, or that the agent never saw in its tool results; the agent gets the errors back and up to 2 repairs.
- The report is rendered deterministically from the Compliance & Reporting submission (full report on Day 6), so `render_report` is not an agent tool.
- Tools also enforce **case scoping**: an agent can only query the case's subjects, their accounts and linked parties from the graph.
- Budgets: 8 tool calls per agent, 90 s per agent, 30 s per LLM call with 3 client retries; a nudge if the model stops without submitting. Failures mark the agent's section incomplete instead of failing the case.

## 3.8 As built on Day 4
Code: `src/fincrime/orchestrator/` (`supervisor.py`, `graph.py`, `run.py`), prompt `prompts/supervisor.md`.

```
preprocess ─► triage ─┬──────────────────────────────► compliance_reporting ─► validate ─┬► prepare_approval
                      └► supervisor ─┬► investigator ──┐          ▲   one repair pass  │   human_approval (interrupt)
                           ▲         └► kyc_screening ─┤          └────────────────────┤   finalise
                           └───────────────────────────┘                               └► dead_letter
                      supervisor ─FINISH─► compliance_reporting
```
- **Supervisor:** one forced `route_to_agent` call per step, validated by Pydantic (`next` ∈ investigator | kyc_screening | FINISH, FINISH alone, max 2 runs per specialist), with an optional follow-up question per specialist. Invalid output gets one retry with the errors; then the deterministic routing table decides. A provider failure tries the secondary model first.
- **Routing table (fallback):** investigator always; KYC & Screening when `kyc_reasons()` finds a signal: screening hit, PEP subject, R6 fan-in/fan-out hit, 3+ related subjects, or an R5 turnover deviation on a low-income occupation (student, unemployed, retired). 27/27 on the small golden set.
- **Supervisor prompt v1.1:** the first live run (v1.0) sent KYC on every case (routing accuracy 37%): it treated R5 deviations, overdue reviews, missing UBOs and graph fan-in counts as identity questions. v1.1 gives the model the same `kyc_signals` and lists what is not a reason for KYC on its own.
- **Triage:** no rule, screening or graph signal and a low risk score → straight to Compliance & Reporting.
- **Parallel fan-out:** when both specialists are chosen they run in the same graph step (separate threads and DB sessions) and join at the Supervisor. Shared lists (evidence, tool calls, errors, plan) use LangGraph reducers so parallel agents append rather than overwrite. Audit writes are serialised so the hash chain never forks.
- **Rounds and budgets:** at most 2 specialist rounds (the first plus one follow-up), 4 Supervisor steps, 250k tokens and 300 s of agent time per case; a guard sends the case on to Compliance & Reporting and the validator warns the human. Each specialist run gets its own 8-call tool budget; repeated tool calls are served from the per-case cache (idempotency keys).
- **Retries:** OpenAI client retries (3, exponential backoff) inside each LLM call; LangGraph `RetryPolicy` (3 attempts, backoff with jitter) on nodes for transient DB/connection errors.
- **Fallbacks:** secondary model `gpt-4o-mini` for any agent turn whose primary call fails; routing table for the Supervisor; incomplete specialist sections are flagged, not dropped; a follow-up run that fails keeps the earlier findings.
- **Validator:** report complete with recommendation and narrative; a strong sanctions match (score ≥ 95) or a high risk score cannot be closed as a false positive without a repair pass; typologies not raised by any specialist and incomplete sections become warnings. One repair pass back to Compliance & Reporting; if the report is still missing, the case goes to the dead-letter queue, otherwise to the human with the issues flagged.
- **Checkpointing and resume:** `SqliteSaver` in `checkpoints.db` next to the data, thread id = case id, synchronous checkpoint after every step. A crashed run is put in the dead-letter queue as resumable; `fincrime run --resume` (or running the case again) continues from the last completed step, and finished steps and parallel results already saved are not repeated.
- **Human approval:** `interrupt()` pauses the graph with status `awaiting_approval`; `fincrime decide` resumes it (approve → closed / escalated / sar_drafted by recommendation; reject or more info → back to the analyst). The decision API, role checks and four-eyes rule come on Day 7.
- **API:** `POST /cases/{id}/run` (sync JSON, or `?stream=true` for server-sent events, one per step; `?fresh=true` to start over) and `GET /cases/{id}/run` (latest state). New permission `cases:investigate` (L1, L2, MLRO; not auditors or admins).
