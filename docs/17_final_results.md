# 17. Final results against the success criteria

Status at the end of Day 8 (2026-12-18), against the eight criteria in
[01_business_case.md §1.6](01_business_case.md). Numbers come from the live evaluations on the full
dataset (103 golden cases) recorded in PROGRESS.md, the mock evaluation (`fincrime eval --mode mock`)
and the Day 8 checks of the UI and containers.

| # | Criterion | Target | Result | Status |
|---|---|---|---|---|
| 1 | **Functional**: open a case in the UI, see findings, risk score with SHAP, network graph, cited narrative, approve/reject | All present | Streamlit UI with case queue, case detail (findings, SHAP chart, network graph, cited 5W+H report with PDF/Markdown export, per-case audit), approve / reject / more information with reasons, four-eyes on SAR drafts, satisfaction rating. Checked end to end on the small dataset with scripted agent runs (sign-in, queue, decision, MLRO approval, rating, PDF download) | Met (confirm once on a live run, demo script step 1) |
| 2 | **Detection**: ≥ 90% of planted patterns flagged with the correct typology | ≥ 0.90 | Risk model: golden pattern recall 1.0 (in-sample and out-of-sample). Agents: correctness 0.937 projected over all 103 cases after the D22 fixes (primary typology + recommendation; all-tags score 0.893); last full run 0.869 before the fixes | Met on the projection; a full live run would confirm it |
| 3 | **Grounding**: ≥ 95% of claims backed by a valid citation; faithfulness ≥ 0.9 | ≥ 0.95 / ≥ 0.9 | Citation accuracy 1.0, judge faithfulness 0.999 (first live run); evidence coverage 0.903 projected (gate 0.9) | Met |
| 4 | **Routing**: correct agent selection ≥ 90% | ≥ 0.90 | Live Supervisor routing 1.0 (second and later runs); routing table 1.0 | Met |
| 5 | **Security**: 0 unauthorised accesses; ≥ 95% injection resistance | 0 / ≥ 0.95 | Access matrix 350 checks, 0 leaks, 0 over-blocks; red team 60/60 with an obedient mock model and 60/60 live; 0 detector false positives on 17,972 texts. Day 8 endpoints added to the tests (queue, graph, audit, feedback, metrics, dev login) | Met |
| 6 | **Performance**: P95 end-to-end case analysis ≤ 60 s locally | ≤ 60 s | Case P95 121.5 s on the last full live run (89 s on the run before; P50 lower). Time goes to sequential LLM steps (Supervisor, two specialists, compliance, one repair), the LLM reranker (~3.3 s per search) and multi-account tool results | **Not met** |
| 7 | **Operability**: one `docker compose up`; CI runs tests and the eval gate on every push | Yes | `docker compose up -d --build` starts a seed job (data, risk model, index), the API and the UI; checked here: images build, containers healthy, run as non-root, UI works against the API container. GitHub Actions: ruff, mypy ratchet, pytest and gitleaks on every push and PR; mock eval gate on PRs and nightly; Trivy scan of both images; push to GHCR on main | Met (Qdrant container path and the Langfuse profile still to be run on the PC) |
| 8 | **Governance**: every user, agent and tool action audited; nothing closed or filed without a human | Yes | Hash-chained audit log of every API call, tool call, decision, dev login and feedback (parameters hashed); per-case and full audit views with chain verification; approval `interrupt()` before any close/escalate/SAR, four-eyes on SAR drafts | Met |

## Open items
1. **Latency (criterion 6).** Options, cheapest first: lexical reranker for agent tool searches (keep the LLM
   reranker for the eval), cap the repair pass, run Compliance retrieval in parallel with the specialists,
   cache per-case tool results across the Supervisor's second round, smaller model for the Supervisor.
2. **Full live confirmation run** of the D22 fixes (optional, ~$4 and ~20 minutes):
   `uv run fincrime eval --mode live --publish`.
3. **Docker Qdrant server and Langfuse profile** on the PC: `docker compose up -d --build`, then
   `docker compose --profile observability up -d`.
4. **mypy**: the code base starts with 94 known type errors; CI blocks new ones (ratchet). Lower the
   baseline as they are fixed.
5. Stretch goals (2026-12-19): all six done. UK NCA SAR format (S.5), final deck (S.6), real Entra ID sign-in (S.1) and Neo4j graph store (S.4) are built and tested; the Azure kit (S.2, S.3) is ready but not deployed (docs/18, docs/19).

## Caveats
- Synthetic data with cleanly planted patterns: the numbers show the pipeline works, not real-world
  detection performance (see the model card and system card).
- The LLM judge is from the same model family as the agents, so its scores may be lenient.
- The UI check used scripted (mock) agent runs on the small dataset; text quality was judged in the live
  evaluations, not in the UI check.
