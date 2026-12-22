"""FinTrust Bank - investigation portal (demo UI).

A Streamlit front-end over the case-management API:
  - Customers submit complaints and view case status.
  - Analysts work the human-review queue and record dispositions.
  - Admins can inspect the audit trail and search policy documents.

Run the API first:  uvicorn app.main:app --port 8000
Then:               streamlit run ui/streamlit_app.py
"""
from __future__ import annotations

import os

import httpx
import streamlit as st

API = os.environ.get("API_BASE", "http://localhost:8000")

PERSONAS = {
    "Customer CUST-1024": ("token-customer-1024", "CUST-1024", "customer"),
    "Customer CUST-2048": ("token-customer-2048", "CUST-2048", "customer"),
    "Analyst ANALYST-1": ("token-analyst-1", "ANALYST-1", "analyst"),
    "Analyst ANALYST-2": ("token-analyst-2", "ANALYST-2", "analyst"),
    "Admin": ("token-admin", "ADMIN", "admin"),
}

st.set_page_config(page_title="FinTrust Dispute Investigation", layout="wide")
st.title("FinTrust Bank — Fraud Dispute Investigation (demo)")
st.caption("All records are fictional training data. The AI recommends; "
           "only an authorized analyst decides.")

with st.sidebar:
    st.header("Sign in (demo)")
    persona = st.selectbox("Persona", list(PERSONAS))
    token, persona_user_id, persona_role = PERSONAS[persona]
    st.caption(f"Signed in as `{persona_user_id}` ({persona_role})")
    runtime = st.radio("Investigation runtime", ["langgraph", "adk"])
HEADERS = {"Authorization": f"Bearer {token}"}


def api(method: str, path: str, **kw):
    try:
        r = httpx.request(
            method, f"{API}{path}", headers=HEADERS, timeout=30, **kw
        )
    except httpx.HTTPError as e:
        st.error(f"API unreachable at {API}: {e}")
        return None
    if r.status_code >= 400:
        try:
            detail = r.json().get("detail", r.text)
        except ValueError:
            detail = r.text
        st.error(f"{r.status_code}: {detail}")
        return None
    return r.json()


tab_submit, tab_cases, tab_queue, tab_audit, tab_policy = st.tabs(
    ["Submit complaint", "Case status", "Review queue", "Audit", "Policies"]
)

# --- Submit -----------------------------------------------------------------
with tab_submit:
    st.subheader("New dispute complaint")
    with st.form("complaint"):
        c1, c2, c3 = st.columns(3)
        case_id = c1.text_input("Case ID", "BFS-FRD-1001")
        customer_id = c2.text_input(
            "Customer ID",
            persona_user_id if persona_role == "customer" else "CUST-1024",
            help="Complaints may be filed for any customer; your identity is "
                 "recorded as the submitter",
        )
        txn_id = c3.text_input("Transaction ID", "TXN-98765")
        allegation = st.selectbox(
            "Allegation type",
            ["unknown", "unauthorized", "duplicate", "suspicious_payment"],
        )
        location = st.text_input("Your location at the time", "Bengaluru")
        text = st.text_area(
            "Describe the complaint",
            "I did not make this ₹45,000 online card payment to QuickCart "
            "Electronics. I was in Bengaluru, but it shows Mumbai.",
        )
        submitted = st.form_submit_button("Submit complaint")
    if submitted:
        payload = {
            "case_id": case_id, "customer_id": customer_id,
            "transaction_id": txn_id, "complaint_text": text,
            "allegation_type": allegation, "reported_location": location,
        }
        case = api("POST", "/cases", json=payload)
        if case:
            st.success(f"Case {case['case_id']} created")
            st.json(case["intake"])

# --- Case status -------------------------------------------------------------
with tab_cases:
    st.subheader("Cases")
    cases = api("GET", "/cases")
    if cases:
        st.dataframe(
            [{"case_id": c["case_id"], "customer": c["customer_id"],
              "txn": c["transaction_id"], "status": c["status"],
              "runtime": c["runtime"]} for c in cases]
        )
        pick = st.selectbox("Case", [c["case_id"] for c in cases])
        col1, col2 = st.columns(2)
        if col1.button("Run investigation", type="primary"):
            res = api("POST", f"/cases/{pick}/investigate",
                      params={"runtime": runtime})
            if res:
                r = res["report"]
                st.success(
                    f"{r['recommended_route']} | priority {r['priority']}"
                )
                st.info(
                    "Case is now **AWAITING_REVIEW**. Switch the sidebar "
                    "persona to an **Analyst** and open the **Review queue** "
                    "tab to approve or reject the route."
                )
                st.write("**Evidence IDs:**", r["evidence_ids"])
                with st.expander("Policy citations"):
                    for c in r["policy_citations"]:
                        st.markdown(
                            f"**{c['doc_id']} v{c['version']} — {c['section']}** "
                            f"(`{c['chunk_id']}`, score {c['score']})"
                        )
                        st.caption(c["passage"])
                with st.expander("Rationale"):
                    for line in r["rationale"]:
                        st.write("- " + line)
        if col2.button("Refresh case"):
            st.json(api("GET", f"/cases/{pick}"))

# --- Review queue ------------------------------------------------------------
with tab_queue:
    st.subheader("Human review queue")
    st.caption("Analysts only. Approving applies the recommended route; "
               "rejecting returns the case for analysis.")
    if persona_role == "customer":
        st.warning(
            "This is the analyst work queue - the approve/reject controls "
            "appear here only for **Analyst** personas. Pick one in the "
            "sidebar to continue."
        )
        st.stop()
    queue = api("GET", "/review/queue")
    if queue is not None:
        if not queue:
            st.info("Queue is empty")
        for item in queue:
            with st.expander(
                f"{item['case_id']} — {item['priority']} — "
                f"{item['recommended_route']}"
            ):
                report = api("GET", f"/cases/{item['case_id']}/report")
                if report:
                    st.write("**Evidence:**", report["evidence_ids"])
                    for line in report["rationale"]:
                        st.write("- " + line)
                if persona_role != "analyst":
                    st.info(
                        "View only - recording a disposition requires an "
                        "**Analyst** persona."
                    )
                    continue
                with st.form(f"disp_{item['case_id']}"):
                    action = st.radio("Decision", ["approve", "reject"],
                                      horizontal=True)
                    rationale = st.text_input("Rationale (required)")
                    override = st.selectbox(
                        "Override route (optional)",
                        [""] + [
                            "escalate_full_fraud_review",
                            "route_to_dispute_ops",
                            "request_customer_verification",
                            "standard_dispute_processing",
                            "manual_review_insufficient_evidence",
                        ],
                    )
                    if st.form_submit_button("Record disposition"):
                        if len(rationale) < 5:
                            st.error("Rationale must be at least 5 characters")
                        else:
                            body = {"action": action, "rationale": rationale}
                            if override:
                                body["override_route"] = override
                            res = api(
                                "POST",
                                f"/cases/{item['case_id']}/disposition",
                                json=body,
                            )
                            if res:
                                st.success(
                                    f"{res['case_id']} -> {res['status']} "
                                    f"(route: {res.get('final_route')})"
                                )

# --- Audit -------------------------------------------------------------------
with tab_audit:
    st.subheader("Audit trail")
    case_id = st.text_input("Case ID for audit view", "BFS-FRD-1001")
    if st.button("Load audit events"):
        events = api("GET", f"/cases/{case_id}/audit")
        if events is not None:
            st.dataframe(
                [{"ts": e["ts"], "actor": e["actor"],
                  "event": e["event_type"], "hash": e["hash"][:12] + "…"}
                 for e in events]
            )
            with st.expander("Raw events"):
                st.json(events)
    if st.button("Verify audit chain"):
        res = api("GET", "/audit/verify")
        if res:
            st.write("Chain valid:", res["chain_valid"])

# --- Policies ----------------------------------------------------------------
with tab_policy:
    st.subheader("Policy documents")
    docs = api("GET", "/policies/documents")
    if docs:
        st.dataframe(docs)
    q = st.text_input("Search policies", "unauthorized device location")
    if st.button("Search"):
        res = api("GET", "/policies/search", params={"q": q})
        if res:
            if res["abstained"]:
                st.warning(f"Abstained: {res['abstain_reason']}")
            for c in res["citations"]:
                st.markdown(f"**{c['doc_id']} v{c['version']} — {c['section']}**")
                st.caption(c["passage"])
