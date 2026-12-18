# 16. Demo script

Four golden cases end to end in the analyst UI, about 20 minutes. Uses the **full** dataset and the live
LLM (about $0.04 and 1-2 minutes per case run). Every step can also be done with the API or the CLI.

## Before the demo (once)
```powershell
git pull; uv sync
$env:DATA_SIZE="full"          # or DATA_SIZE=full in .env
uv run fincrime seed           # data, risk model and index, only what is missing
uv run fincrime serve          # terminal 1: API on http://127.0.0.1:8000
uv run fincrime ui             # terminal 2: UI on http://127.0.0.1:8501
```
Or with Docker: `docker compose up -d --build`, then open http://localhost:8501 (set `DATA_SIZE=full` and
`APP_MODE=live` in `.env` first). Add `--profile observability` to watch the traces in Langfuse on
http://localhost:3000 (login `admin@fincrime.local` / `fincrime-local-only`; set
`LANGFUSE_PUBLIC_KEY=pk-lf-fincrime-local` and `LANGFUSE_SECRET_KEY=sk-lf-fincrime-local` in `.env`).

Tip: run the four cases once before the audience arrives (button **Run the agents**), so the demo does not
wait on the model. The decision steps below still work on runs made earlier.

## 1. Money mule network: SAR with four-eyes approval (CASE-00022)
Shows: agent findings, SHAP, network graph, cited report, two-person approval.
1. Sign in as **Bradley Newman** (USR-003, L2 analyst). The queue shows only what he may see; PEP cases are absent.
2. Open **CASE-00022** and press **Run the agents**. Watch the steps stream in: pre-processing (rules,
   screening, graph metrics, XGBoost score), Supervisor routing, Investigator and KYC in parallel,
   Compliance & Reporting, validation, then the pause for a human.
3. **Findings**: recommendation *Draft a SAR*, typology *mule network*, each agent's summary, the Supervisor's
   routing reasons and the validation result.
4. **Risk score**: score, tier and the SHAP bars (red raises risk, blue lowers it).
5. **Network**: many senders paying into the subject's accounts (fan-in), flows cited as evidence in red.
6. **Report**: the 5W+H narrative with `[TXN-…]` / `[DOC-…]` citations, evidence table, citations table;
   download the PDF.
7. **Decision** tab: approve. The case moves to *awaiting MLRO*: a SAR draft needs a second person.
8. Still as Bradley, try the MLRO approval: refused (an L2 analyst has no `sar:approve`).
9. Sign in as **Sian Cox** (USR-004, MLRO), open CASE-00022, approve. Status: *SAR drafted*. Rate the output.
   Had Sian been the maker, her own second approval would be refused and **Priya Shah** (USR-007, deputy
   MLRO) would be the checker.

## 2. Round-tripping: the graph does the work (CASE-00015)
1. As **Bradley**, run CASE-00015.
2. **Network**: money leaves the subject, passes through offshore counterparties and comes back. The cycle
   was found by the deterministic graph service, and the agents cite its legs.
3. **Decision**: choose *Ask the agents for more information*, ask e.g. "Is any leg a genuine trade
   payment?". The specialists re-run once with the question and the report comes back for approval.
4. Approve (Bradley as maker), then Sian as checker, or reject with a reason to send it back.

## 3. Clean case: closing a false positive (CASE-00064)
1. As **Bradley**, run CASE-00064. The alert looks unusual, but the KYC profile and documents explain it;
   the agents recommend *Close as false positive*.
2. Try to approve without a reason: refused (closing needs a reason). Add the reason and approve:
   status *closed*.
3. Point out: nothing is closed or filed without a person, and an L1 analyst could not close it if the
   risk tier were high.

## 4. Access control and audit (CASE-00043, PEP)
1. As **Ruth Griffiths** (USR-001, L1, north / personal banking, no PII): the queue holds only her region and
   business unit; names in reports are masked (e.g. `J*** S****`); restricted customers in the graph appear as
   `restricted-1`, `restricted-2`.
2. As **Bradley** (no PEP clearance): CASE-00043 is not in the queue.
3. As **Sian** (MLRO, PEP cleared): CASE-00043 is visible; run and review it.
4. As **Janice Hopkins** (USR-005, auditor): **Audit trail** page, filter by `case_decision` or by
   outcome `denied` or `rejected` (Bradley's refused MLRO approval is there); press **Verify hash chain**.
5. **Metrics** page: cases by status, cost per case, P50/P95 run time, override rate, satisfaction and the
   latest eval gates.

## If something goes wrong
- "API not reachable": start `uv run fincrime serve` (or `docker compose ps` to check the `api` container).
- A run fails or times out: press **Re-run from scratch**; failed runs are in `uv run fincrime dead-letters`.
- "LLM not configured": `OPENAI_API_KEY` missing in `.env`, or `APP_MODE=mock`.
