# 05. Memory and State Management

## 5.1 Shared state: the `InvestigationCase` object
All agents read from and write to one typed state object (Pydantic / LangGraph state). This is the single source of truth for a case.

```python
class InvestigationCase(BaseModel):
    case_id: str
    alert_ids: list[str]
    subject_customer_ids: list[str]
    status: Literal["new", "in_analysis", "awaiting_approval", "closed", "escalated", "sar_drafted", "failed"]
    requested_by: UserContext            # user id, roles, attributes (for ABAC)
    deterministic: DeterministicFindings # rules hits, screening hits, graph metrics
    risk: RiskScore                      # score, tier, model_version, shap_top_factors
    plan: list[RoutingDecision]          # supervisor decisions with reasons
    findings: dict[str, AgentFinding]    # keyed by agent name
    evidence: list[EvidenceItem]         # txn ids, doc chunks, graph paths, each with source
    report: Optional[DraftReport]
    validation: Optional[ValidationResult]
    human_decision: Optional[HumanDecision]
    tool_calls: list[ToolCallRecord]     # idempotency key, params, status, latency, tokens
    budget: BudgetUsage                  # steps, tokens, cost, elapsed
    errors: list[ErrorRecord]
```
Agents append; they do not overwrite each other's sections (reducers in LangGraph enforce this).

## 5.2 Memory types
| Type | Scope | Storage (local → cloud) | Contents |
|---|---|---|---|
| **Working memory** | One agent step | In-prompt | Current task, relevant slice of case state |
| **Short-term / case memory** | One case | LangGraph checkpointer: SQLite → Postgres | Full `InvestigationCase`, every node's checkpoint |
| **Long-term / institutional memory** | Across cases | Case store + vector index of closed cases | Past case summaries and outcomes, retrievable via RAG |
| **Analyst feedback memory** | Across cases | Postgres table | Approve/reject reasons, edits to narratives (used for evaluation and prompt improvement, not for automatic learning) |
| **Semantic knowledge** | Global | Vector DB + graph | Regulations, policy, entity graph |

## 5.3 Rules
- Agents receive only the **slice** of state they need (context minimisation, lower cost, less PII exposure).
- No cross-case memory leaks: retrieval of past cases is ACL-filtered like any other document.
- State is versioned per checkpoint, enabling replay and audit ("what did the agent see when it decided?").
- PII in state is stored encrypted at rest; traces store redacted copies.
- Retention: case state kept per record-retention policy (e.g. 5+ years for AML records; to confirm with jurisdiction).

## 5.4 As built on Day 4
- The graph state stores the case as plain JSON: the pre-processed case (`base`) plus reducer fields for `findings` (merge by agent), `evidence`, `tool_calls`, `errors` and `plan` (append), `budget` (sum) and the tool-result cache (merge). `to_case()` rebuilds the `InvestigationCase` for each node.
- Short-term case memory is the LangGraph SQLite checkpointer (`data/generated/<size>/checkpoints.db`), one thread per case. The case row in the main database is updated at the approval pause, at the end and on failure.
- `InvestigationCase` gained `validation` and `human_decision`; `RoutingDecision` gained `source` (triage, llm, fallback_table, guard, validator) and `round`.
