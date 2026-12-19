"""FinCrime AI analyst workbench (Streamlit, Day 8).

Pages: sign in (mock Entra user picker, or Microsoft Entra ID with MSAL when AUTH_MODE=entra), case queue,
case detail (findings, risk + SHAP, network graph, cited report, decision, rating),
audit trail and metrics/cost dashboard.

Run:  uv run fincrime ui        (the API must be running: uv run fincrime serve)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import pandas as pd
import streamlit as st

from fincrime.ui import charts
from fincrime.ui.api import Api, ApiError, new_key

st.set_page_config(page_title="FinCrime AI", page_icon=":material/policy:", layout="wide")

RECOMMENDATION = {
    "close_false_positive": "Close as false positive",
    "escalate_l2": "Escalate to L2",
    "draft_sar": "Draft a SAR",
}
STATUS_ICON = {
    "new": "⚪",
    "in_analysis": "🔵",
    "awaiting_approval": "🟠",
    "awaiting_mlro": "🟠",
    "escalated": "🟣",
    "sar_drafted": "🔴",
    "closed": "🟢",
    "failed": "⚫",
}
TIER_ICON = {"high": "🔴 high", "medium": "🟠 medium", "low": "🟢 low"}
AGENTS = {
    "investigator": "Transaction & Network Investigator",
    "kyc_screening": "KYC & Screening",
    "compliance_reporting": "Compliance & Reporting",
}


# ----------------------------------------------------------------------------- session helpers
def api() -> Api:
    return Api(st.session_state.get("token"))


def me() -> dict[str, Any]:
    return st.session_state.get("me") or {}


def can(permission: str) -> bool:
    return permission in me().get("permissions", [])


def show_error(e: ApiError) -> None:
    if e.status == 401:
        st.session_state.pop("token", None)
        st.warning("Your session expired. Please sign in again.")
        st.rerun()
    elif e.status == 403:
        st.error(f"Not permitted: {e.detail}")
    elif e.status == 0:
        st.error(f"{e.detail}. Start it with `uv run fincrime serve`, or `docker compose up`.")
    else:
        st.error(f"{e.status}: {e.detail}")


def open_case(case_id: str) -> None:
    st.session_state["case_id"] = case_id
    st.switch_page(PAGES["case"])


def _when(ts: Any) -> str:
    if not ts:
        return ""
    try:
        return datetime.fromisoformat(str(ts)).strftime("%d %b %Y %H:%M")
    except ValueError:
        return str(ts)


# ----------------------------------------------------------------------------- 8.1 sign in
def entra_login_page() -> None:
    """Stretch S.1: sign in with Microsoft Entra ID (MSAL auth-code flow)."""
    from fincrime.ui import entra

    st.title("FinCrime AI")
    missing = entra.configured()
    if missing:
        st.error("Entra sign-in is not configured. Set: " + ", ".join(missing) + " (see docs/19).")
        return
    q = {k: st.query_params[k] for k in st.query_params}
    if "state" in q:
        st.query_params.clear()
        try:
            token = entra.finish(q)
            st.session_state["token"] = token
            st.session_state["me"] = Api(token).get("/me")
            st.rerun()
        except (ValueError, ApiError) as e:
            st.error(f"Sign-in failed: {getattr(e, 'detail', e)}")
    st.caption("Sign in with your organisation account. Your roles come from Entra ID app roles.")
    st.link_button("Sign in with Microsoft", entra.start(), type="primary")


def login_page() -> None:
    from fincrime.config import get_settings

    if get_settings().auth_mode == "entra":
        entra_login_page()
        return
    st.title("FinCrime AI")
    st.caption(
        "Local sign-in: pick a mock Entra ID user. The API signs an Entra-shaped token for them; "
        "every screen then shows only what that user may see."
    )
    try:
        users = Api().dev_users()
    except ApiError as e:
        if e.status == 404:
            st.error("Dev login is switched off on this API (AUTH_DEV_LOGIN=false).")
        else:
            show_error(e)
        return
    cols = st.columns(3)
    for i, u in enumerate(users):
        with cols[i % 3].container(border=True):
            st.markdown(f"**{u['display_name']}**  \n`{u['user_id']}` · {', '.join(u['roles'])}")
            scope = f"region **{u['region']}**, business unit **{u['business_unit']}**"
            flags = [x for x, on in (("PII", u["pii_access"]), ("PEP clearance", u["pep_clearance"])) if on]
            st.caption(scope + (f" · {', '.join(flags)}" if flags else " · no PII access"))
            if st.button("Sign in", key=f"login-{u['user_id']}", width="stretch"):
                try:
                    token = Api().dev_token(u["user_id"])
                    st.session_state["token"] = token
                    st.session_state["me"] = Api(token).get("/me")
                    st.session_state.pop("case_id", None)
                    st.rerun()
                except ApiError as e:
                    show_error(e)


def sidebar() -> None:
    u = me()
    with st.sidebar:
        st.markdown(f"**{u.get('name')}**  \n`{u.get('user_id')}` · {', '.join(u.get('roles', []))}")
        st.caption(
            f"Region {u.get('region')} · {u.get('business_unit')} · "
            + ("PII visible" if u.get("pii_access") else "names masked")
            + (" · PEP cleared" if u.get("pep_clearance") else "")
        )
        if st.button("Sign out", width="stretch"):
            for k in ("token", "me", "case_id"):
                st.session_state.pop(k, None)
            st.rerun()
        st.divider()
        st.caption(
            "Synthetic data only. Internal use: never share case content with customers (tipping-off)."
        )


# ----------------------------------------------------------------------------- 8.2 case queue
def queue_page() -> None:
    st.title("Case queue")
    if not can("cases:read"):
        st.info("Your role has no access to case data.")
        return
    c1, c2 = st.columns([1, 3])
    status = c1.selectbox(
        "Show",
        ["all", "awaiting", "new", "in_analysis", "escalated", "sar_drafted", "closed", "failed"],
        format_func=lambda s: {"all": "All cases", "awaiting": "Waiting for a decision"}.get(s, str(s)),
    )
    try:
        rows = api().get("/cases", status=None if status == "all" else status)
    except ApiError as e:
        show_error(e)
        return
    if not rows:
        st.info("No cases you may see with this filter.")
        return
    awaiting = sum(r["awaiting"] for r in rows)
    c2.metric("Cases", len(rows))
    c2.caption(f"{awaiting} waiting for a decision")
    df = pd.DataFrame(
        [
            {
                "case": r["case_id"],
                "status": f"{STATUS_ICON.get(r['status'], '')} {r['status']}",
                "risk": TIER_ICON.get(r["risk_tier"] or "", ""),
                "score": r["risk_score"],
                "recommendation": RECOMMENDATION.get(r["recommendation"] or "", ""),
                "typology": r["primary_typology"] or "",
                "subjects": ", ".join(r["subject_customer_ids"]),
                "alerts": len(r["alert_ids"]),
                "region": r["region"],
                "unit": r["business_unit"],
                "class": r["classification"],
                "assigned": r["assigned_name"] or r["assigned_to"] or "",
                "updated": _when(r["updated_at"]),
            }
            for r in rows
        ]
    )
    ev = st.dataframe(
        df,
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "score": st.column_config.ProgressColumn("score", min_value=0, max_value=100, format="%.0f")
        },
    )
    sel = ev.selection.rows if ev and ev.selection else []
    if sel:
        open_case(df.iloc[sel[0]]["case"])
    c1, c2, _ = st.columns([2, 1, 3], vertical_alignment="bottom")
    pick = c1.selectbox("Select a row above, or pick a case", list(df["case"]), key="pick-case")
    if c2.button("Open case", width="stretch"):
        open_case(pick)

    if can("cases:create"):
        with st.expander("Open a new case from alerts"):
            try:
                alerts = api().get("/alerts", status="open", limit=200)
            except ApiError as e:
                show_error(e)
                return
            if not alerts:
                st.caption("No open alerts you may see.")
                return
            labels = {
                a["alert_id"]: f"{a['alert_id']} · {a['rule_id']} · {a['customer_id']} · {a['severity']}"
                for a in alerts
            }
            picked = st.multiselect("Alerts", list(labels), format_func=lambda k: labels[k])
            if st.button("Create case", disabled=not picked):
                try:
                    case = api().post("/cases", {"alert_ids": picked}, idempotency_key=new_key())
                    st.success(f"Created {case['case_id']}")
                    open_case(case["case_id"])
                except ApiError as e:
                    show_error(e)


# ----------------------------------------------------------------------------- 8.3 / 8.4 case detail
def case_page() -> None:
    case_id = st.session_state.get("case_id")
    if not case_id:
        st.title("Case")
        st.info("Open a case from the queue.")
        return
    a = api()
    try:
        case = a.get(f"/cases/{case_id}")
    except ApiError as e:
        show_error(e)
        return
    try:
        run = a.get(f"/cases/{case_id}/run")
    except ApiError as e:
        run = None
        if e.status != 404:
            show_error(e)
    try:
        report = a.get(f"/cases/{case_id}/report")
    except ApiError:
        report = None

    st.title(f"{case_id}  {STATUS_ICON.get(case['status'], '')} {case['status']}")
    st.caption(
        f"Subjects {', '.join(case['subject_customer_ids'])} · alerts {', '.join(case['alert_ids'])} · "
        f"{case['region']} / {case['business_unit']} · {case['classification']}"
    )
    if report:
        st.warning(report["banner"], icon=":material/lock:")

    _run_controls(case, run)
    awaiting = bool(run and run.get("awaiting_approval"))
    names = ["Findings", "Risk score", "Network", "Report", "Audit trail"]
    names = ["Decision", *names] if awaiting else names
    tabs = dict(zip(names, st.tabs(names), strict=True))
    if awaiting and run:
        with tabs["Decision"]:
            _decision_panel(case_id, run)
    with tabs["Findings"]:
        _findings(run, report)
    with tabs["Risk score"]:
        _risk(case_id, run, report)
    with tabs["Network"]:
        _network(case_id)
    with tabs["Report"]:
        _report(case_id, report)
    with tabs["Audit trail"]:
        _case_audit(case_id)
    if run and run.get("recommendation"):
        _feedback(case_id)


def _run_controls(case: dict[str, Any], run: dict[str, Any] | None) -> None:
    if not can("cases:investigate"):
        return
    status = case["status"]
    first = run is None
    label = "Run the agents" if first else "Re-run from scratch"
    if run and run.get("awaiting_approval"):
        return
    if not first and status not in ("in_analysis", "failed", "new"):
        return
    with st.container(border=True):
        c1, c2 = st.columns([3, 1])
        c1.markdown(
            "**Investigate with the agents.** Supervisor, Investigator and KYC in parallel, then "
            "Compliance & Reporting and validation; the case then waits for a human decision. "
            "A live run takes about 1-2 minutes."
        )
        if c2.button(label, type="primary", width="stretch"):
            _stream_run(case["case_id"], fresh=not first)


def _stream_run(case_id: str, fresh: bool) -> None:
    names = {
        "preprocess": "Pre-processing: rules, screening, graph metrics, risk score",
        "triage": "Triage",
        "supervisor": "Supervisor routing",
        "investigator": "Transaction & Network Investigator",
        "kyc_screening": "KYC & Screening",
        "compliance_reporting": "Compliance & Reporting",
        "validate": "Validation (citations, evidence, guardrails)",
        "prepare_approval": "Preparing the approval request",
        "human_approval": "Waiting for a human decision",
        "resume": "Resuming an unfinished run",
    }
    with st.status("Running the agents ...", expanded=True) as box:
        try:
            last: dict[str, Any] = {}
            for ev in api().stream_run(case_id, fresh=fresh):
                last = ev
                node = ev.get("node", "")
                if node == "end":
                    break
                line = names.get(node, node)
                if ev.get("next"):
                    line += f" → {', '.join(ev['next'])}"
                if ev.get("typologies"):
                    line += f" · {', '.join(ev['typologies'])}"
                st.write(line)
            if last.get("status") == "failed":
                box.update(label=f"Run failed: {last.get('error', '')}", state="error")
            else:
                box.update(label=f"Done: {last.get('status', '')}", state="complete", expanded=False)
        except ApiError as e:
            box.update(label="Run not started", state="error")
            show_error(e)
            return
    st.rerun()


def _decision_panel(case_id: str, run: dict[str, Any]) -> None:
    pause = run.get("pause") or {}
    stage = pause.get("stage", "review")
    rec = pause.get("recommendation")
    with st.container(border=True):
        if stage == "mlro":
            st.subheader("Four-eyes approval (MLRO)")
            st.markdown(
                f"SAR draft approved by **{pause.get('maker')}**. A different MLRO must approve it before "
                "the case is marked SAR drafted."
            )
        else:
            st.subheader("Decision")
            st.markdown(
                f"The agents recommend: **{RECOMMENDATION.get(rec or '', rec)}** "
                f"(risk {pause.get('risk_tier') or 'n/a'})."
            )
        v = pause.get("validation") or {}
        for w in (v.get("issues") or []) + (v.get("warnings") or []):
            st.caption(f"⚠ {w}")
        with st.form(f"decide-{case_id}-{stage}"):
            choice = st.radio(
                "Your decision",
                ["approve", "reject", "more_info"],
                format_func={
                    "approve": "Approve the recommendation",
                    "reject": "Reject (back to the analyst)",
                    "more_info": "Ask the agents for more information",
                }.get,
                horizontal=True,
            )
            reason = st.text_area(
                "Reason",
                placeholder="Required to reject, to close a case, or for more information (your question)",
            )
            submitted = st.form_submit_button("Submit decision", type="primary")
        if submitted:
            # One key per submitted form: a double click or a retry cannot decide twice.
            key = st.session_state.setdefault(f"key-{case_id}-{stage}-{choice}-{reason}", new_key())
            try:
                with st.spinner(
                    "Recording the decision ..." if choice != "more_info" else "Agents re-checking ..."
                ):
                    res = api().post(
                        f"/cases/{case_id}/decision",
                        {"decision": choice, "reason": reason},
                        idempotency_key=key,
                    )
                st.success(f"Decision recorded. Case status: {res['status']}")
                st.rerun()
            except ApiError as e:
                show_error(e)


def _findings(run: dict[str, Any] | None, report: dict[str, Any] | None) -> None:
    if not run:
        st.info("The agents have not run on this case yet.")
        return
    c1, c2, c3 = st.columns(3)
    rec = run.get("recommendation")
    c1.metric("Recommendation", RECOMMENDATION.get(rec or "", rec or "none"))
    comp = run["findings"].get("compliance_reporting") or {}
    typ = (report or {}).get("typologies") or comp.get("typologies") or []
    c2.metric("Typology", typ[0] if typ else "none")
    c3.metric("Confidence", f"{comp['confidence']:.0%}" if comp.get("confidence") is not None else "n/a")
    for agent, f in run["findings"].items():
        with st.container(border=True):
            ok = "✅" if f.get("complete") else "⚠️"
            st.markdown(f"**{ok} {AGENTS.get(agent, agent)}** · confidence {f.get('confidence', 0):.0%}")
            if f.get("typologies"):
                st.caption("Typologies: " + ", ".join(f["typologies"]))
            st.write(f.get("summary") or "")
            if f.get("error"):
                st.error(f["error"])
    if run.get("routing"):
        with st.expander("Supervisor routing"):
            st.dataframe(
                pd.DataFrame(
                    [
                        {
                            "next": ", ".join(d.get("next", [])),
                            "reason": d.get("reason"),
                            "source": d.get("source"),
                        }
                        for d in run["routing"]
                    ]
                ),
                hide_index=True,
                width="stretch",
            )
    v = run.get("validation") or {}
    if v:
        with st.expander("Validation " + ("passed" if v.get("passed") else "flagged")):
            for i in v.get("issues", []):
                st.error(i)
            for w in v.get("warnings", []):
                st.warning(w)
            if v.get("passed") and not v.get("warnings"):
                st.write("Citations, evidence ids and guardrail checks passed.")
    b = run.get("budget") or {}
    if b:
        tokens = b.get("input_tokens", 0) + b.get("output_tokens", 0)
        st.caption(
            f"Run: {b.get('steps', 0)} steps · {b.get('tool_calls', 0)} tool calls · "
            f"{tokens:,} tokens · {b.get('elapsed_s', 0):.0f} s"
        )
    if run.get("approvals"):
        with st.expander("Decisions so far"):
            st.dataframe(pd.DataFrame(run["approvals"]), hide_index=True, width="stretch")


def _risk(case_id: str, run: dict[str, Any] | None, report: dict[str, Any] | None) -> None:
    risk = (report or {}).get("risk") or (run or {}).get("risk")
    if not risk:
        try:
            risk = api().get(f"/cases/{case_id}/risk")
        except ApiError as e:
            show_error(e)
            return
    if not risk:
        st.info("No risk score yet.")
        return
    c1, c2, c3 = st.columns(3)
    c1.metric("Risk score", f"{risk['score']:.0f} / 100")
    c2.metric("Tier", TIER_ICON.get(risk["tier"], risk["tier"]))
    c3.metric("Model", risk.get("model_version", ""))
    if risk.get("scored_account_id"):
        st.caption(f"Scored on account {risk['scored_account_id']}, month {risk.get('scored_month')}")
    if risk.get("override"):
        st.warning(f"Override: {risk['override']}")
    if risk.get("shap_factors"):
        st.markdown("**Why this score (SHAP).** Red raises the risk, blue lowers it.")
        st.plotly_chart(charts.shap_bar(risk["shap_factors"]), width="stretch")
    elif risk.get("top_factors"):
        st.markdown("**Top factors:** " + "; ".join(risk["top_factors"]))


def _network(case_id: str) -> None:
    if not can("transactions:read"):
        st.info("Your role cannot see transaction flows.")
        return
    try:
        g = api().get(f"/cases/{case_id}/graph")
    except ApiError as e:
        show_error(e)
        return
    if not g["nodes"]:
        st.info("No graph for this case.")
        return
    st.plotly_chart(charts.network(g), width="stretch")
    st.caption(
        "Two hops around the subjects (large dots). Red = cited as evidence by the agents; grey = outside "
        "your access; gold ring = PEP. Hover the diamonds for amounts."
        + (" Showing the largest flows only." if g.get("truncated") else "")
    )


def _report(case_id: str, report: dict[str, Any] | None) -> None:
    if not report:
        st.info("No report yet.")
        return
    a = api()  # files are fetched (and audited as an export) only when a button is clicked
    c1, c2 = st.columns(2)
    c1.download_button(
        "Download Markdown",
        lambda: a.download(f"/cases/{case_id}/report", format="md"),
        file_name=f"{case_id}_report.md",
        mime="text/markdown",
        on_click="ignore",
        width="stretch",
    )
    c2.download_button(
        "Download PDF",
        lambda: a.download(f"/cases/{case_id}/report", format="pdf"),
        file_name=f"{case_id}_report.pdf",
        mime="application/pdf",
        on_click="ignore",
        width="stretch",
    )
    st.markdown(f"**{report['recommendation_text']}**" + (" (draft)" if report.get("is_draft") else ""))
    if report.get("summary"):
        st.write(report["summary"])
    for section, text in (report.get("narrative") or {}).items():
        st.markdown(f"##### {section.capitalize()}")
        st.write(text)
    if report.get("subjects"):
        st.markdown("##### Subjects")
        st.dataframe(pd.DataFrame(report["subjects"]), hide_index=True, width="stretch")
    if report.get("evidence"):
        st.markdown("##### Evidence")
        st.dataframe(pd.DataFrame(report["evidence"]), hide_index=True, width="stretch")
    if report.get("citations"):
        st.markdown("##### Citations")
        st.dataframe(pd.DataFrame(report["citations"]), hide_index=True, width="stretch")
    with st.expander("Provenance"):
        st.json(report.get("provenance") or {})


def _case_audit(case_id: str) -> None:
    try:
        rows = api().get(f"/cases/{case_id}/audit")
    except ApiError as e:
        show_error(e)
        return
    _audit_table(rows)


def _feedback(case_id: str) -> None:
    if not can("cases:investigate"):
        return
    st.divider()
    try:
        fb = api().get(f"/cases/{case_id}/feedback")
    except ApiError:
        fb = {}
    mine = (fb or {}).get("mine") or {}
    st.markdown("**How useful was the AI output on this case?**")
    with st.form(f"fb-{case_id}"):
        stars = st.feedback("stars", key=f"stars-{case_id}")
        comment = st.text_input("Comment (optional)", value=mine.get("comment", ""))
        sent = st.form_submit_button("Send rating")
    if mine:
        st.caption(
            f"Your rating: {mine['rating']}/5 · team average {fb.get('average')} from {fb.get('count')}"
        )
    if sent:
        if stars is None:
            st.warning("Pick 1 to 5 stars first.")
            return
        try:
            api().post(f"/cases/{case_id}/feedback", {"rating": stars + 1, "comment": comment})
            st.success("Thanks, rating saved.")
        except ApiError as e:
            show_error(e)


# ----------------------------------------------------------------------------- 8.5 audit trail
def _audit_table(rows: list[dict[str, Any]]) -> None:
    if not rows:
        st.info("No audit entries.")
        return
    df = pd.DataFrame(rows)
    df["ts"] = df["ts"].map(_when)
    df["resource_ids"] = df["resource_ids"].map(lambda x: ", ".join(x or [])[:120])
    cols = ["audit_id", "ts", "actor_type", "actor_id", "on_behalf_of", "action", "tool", "outcome"]
    cols += ["case_id", "resource_ids", "model", "prompt_version", "params_hash"]
    st.dataframe(
        df[[c for c in cols if c in df]],
        hide_index=True,
        width="stretch",
        column_config={"params_hash": st.column_config.TextColumn("params hash", width="small")},
    )
    st.caption("Append-only and hash-chained. Parameters are stored as hashes, never in clear.")


def audit_page() -> None:
    st.title("Audit trail")
    if not can("audit:read"):
        st.info("The full audit log needs the auditor, MLRO or admin role. Each case shows its own trail.")
        return
    c1, c2, c3, c4 = st.columns(4)
    actor = c1.text_input("Actor id", placeholder="USR-001 or an agent")
    action = c2.text_input("Action", placeholder="get_customer, case_decision ...")
    outcome = c3.selectbox("Outcome", ["any", "success", "denied", "error", "rejected"])
    limit = c4.number_input("Rows", 10, 2000, 200, step=50)
    try:
        rows = api().get(
            "/audit",
            actor_id=actor or None,
            action=action or None,
            outcome=None if outcome == "any" else outcome,
            limit=int(limit),
        )
    except ApiError as e:
        show_error(e)
        return
    if st.button("Verify hash chain"):
        try:
            v = api().get("/audit/verify")
            if v["ok"]:
                st.success(f"Hash chain intact over {v['rows']:,} entries.")
            else:
                st.error(f"Hash chain broken at entry {v['first_bad_audit_id']}.")
        except ApiError as e:
            show_error(e)
    _audit_table(rows)


# ----------------------------------------------------------------------------- 8.9 dashboard
def dashboard_page() -> None:
    st.title("Metrics and cost")
    try:
        m = api().get("/metrics/summary")
    except ApiError as e:
        show_error(e)
        return
    c = m["cases"]
    cost = m["cost"]
    lat = m["latency_s"]
    sat = m["satisfaction"]
    k1, k2, k3, k4, k5 = st.columns(5)
    k1.metric(
        "Cases visible", c["total"], f"{c['run']} run by the agents", delta_color="off", delta_arrow="off"
    )
    k2.metric("Cost per case", f"${cost['per_case_usd']:.3f}" if cost["per_case_usd"] is not None else "n/a")
    k3.metric("Run time P50 / P95", f"{lat['p50'] or 0:.0f} / {lat['p95'] or 0:.0f} s")
    k4.metric(
        "Override rate",
        f"{m['decisions']['override_rate']:.0%}" if m["decisions"]["override_rate"] is not None else "n/a",
        f"{m['decisions']['decided']} decided",
        delta_color="off",
        delta_arrow="off",
    )
    k5.metric(
        "Satisfaction",
        f"{sat['average']}/5" if sat["average"] else "n/a",
        f"{sat['ratings']} ratings",
        delta_color="off",
        delta_arrow="off",
    )
    st.caption(
        f"Cost uses {cost['model']} at ${cost['price_per_mtok'][0]} / ${cost['price_per_mtok'][1]} per 1M "
        f"input / output tokens · {cost['tokens_total']:,} tokens in total (${cost['total_usd']:.2f})."
    )
    left, right = st.columns(2)
    if c["by_status"]:
        left.plotly_chart(charts.bars(c["by_status"], "Cases by status"), width="stretch")
    if m["recommendations"]:
        right.plotly_chart(charts.bars(m["recommendations"], "Agent recommendations"), width="stretch")
    if m["per_case"]:
        st.plotly_chart(charts.scatter_cost(m["per_case"]), width="stretch")

    ev = m.get("latest_eval")
    st.subheader("Latest evaluation")
    if not ev:
        st.info("No evaluation report yet. Run `uv run fincrime eval --mode mock` (or `--mode live`).")
        return
    st.markdown(
        f"**{ev['mode']} run** {_when(ev.get('started_at'))} · commit `{ev.get('commit') or '?'}` · "
        + ("✅ all gates passed" if ev["passed"] else f"❌ failed: {', '.join(ev['gate_failures'])}")
    )
    st.dataframe(
        pd.DataFrame(ev["thresholds"])[["metric", "value", "op", "target", "status"]]
        if ev["thresholds"]
        else pd.DataFrame(),
        hide_index=True,
        width="stretch",
    )


# ----------------------------------------------------------------------------- navigation
PAGES = {
    "queue": st.Page(queue_page, title="Case queue", icon=":material/inbox:", url_path="queue", default=True),
    "case": st.Page(case_page, title="Case", icon=":material/folder_open:", url_path="case"),
    "audit": st.Page(audit_page, title="Audit trail", icon=":material/receipt_long:", url_path="audit"),
    "dashboard": st.Page(dashboard_page, title="Metrics", icon=":material/monitoring:", url_path="metrics"),
}


def main() -> None:
    if not st.session_state.get("token"):
        st.navigation([st.Page(login_page, title="Sign in", icon=":material/login:")]).run()
        return
    sidebar()
    st.navigation(list(PAGES.values())).run()


main()
