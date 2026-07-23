"""Local Streamlit demo for the shared AccessOps decision entry point."""

import json
import os
from html import escape
from pathlib import Path
from uuid import uuid4

import streamlit as st

from app.config import MODEL
from app.decide import decide


PROJECT_DIR = Path(__file__).resolve().parent


def _users() -> list[tuple[str, str]]:
    org = json.loads((PROJECT_DIR / "sandbox" / "org.json").read_text(encoding="utf-8"))
    return [(user["id"], user["name"]) for user in org["users"]]


def _decision_banner(decision: str) -> None:
    messages = {
        "approve": ("approve", "Approved", "Verified auto-approval path"),
        "deny": ("deny", "Denied", "Policy prohibition"),
        "escalate": ("escalate", "Escalated", "Human review required"),
        "needs_info": ("needs-info", "Needs information", "Request is incomplete or ambiguous"),
    }
    tone, title, subtitle = messages.get(decision, ("needs-info", decision, "Decision completed"))
    st.markdown(
        f"""
        <div class="decision-banner {tone}">
          <span class="decision-dot"></span>
          <div><strong>{escape(title)}</strong><small>{escape(subtitle)}</small></div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _detail_cards(final: dict) -> None:
    permission = ", ".join(final.get("permission_sets") or []) or "Not assigned"
    expiry = f"{final['expiry_days']} day(s)" if final.get("expiry_days") else "Not set"
    details = [
        ("Resource", final.get("resource_id") or "Not resolved"),
        ("Environment", final.get("environment") or "Not specified"),
        ("Permission", permission),
        ("Approver", final.get("approver") or "Not assigned"),
        ("Expiry", expiry),
    ]
    cards = "".join(
        f'<div class="detail-card"><span>{escape(label)}</span><strong title="{escape(str(value))}">{escape(str(value))}</strong></div>'
        for label, value in details
    )
    st.markdown(f'<div class="detail-grid">{cards}</div>', unsafe_allow_html=True)


st.set_page_config(page_title="AccessOps", page_icon="🔐", layout="wide")
st.markdown(
    """
    <style>
      .block-container {max-width: 1180px; padding-top: 2.2rem; padding-bottom: 4rem;}
      h1 {letter-spacing: -0.035em; font-weight: 750 !important;}
      [data-testid="stCaptionContainer"] {color: color-mix(in srgb, currentColor 68%, transparent);}
      .decision-banner {
        display: flex; align-items: center; gap: .85rem; margin: .35rem 0 1rem;
        padding: 1rem 1.1rem; border: 1px solid; border-radius: 14px;
        box-shadow: 0 8px 26px rgba(0,0,0,.08);
      }
      .decision-banner strong {display: block; font-size: 1.08rem; line-height: 1.25;}
      .decision-banner small {display: block; margin-top: .18rem; opacity: .76; font-size: .86rem;}
      .decision-dot {width: .72rem; height: .72rem; border-radius: 50%; flex: 0 0 auto; box-shadow: 0 0 0 5px rgba(255,255,255,.10);}
      .decision-banner.approve {background: rgba(25,135,84,.13); border-color: rgba(46,204,113,.35); color: #42d983;}
      .decision-banner.approve .decision-dot {background: #42d983;}
      .decision-banner.deny {background: rgba(220,53,69,.12); border-color: rgba(255,99,115,.35); color: #ff7185;}
      .decision-banner.deny .decision-dot {background: #ff7185;}
      .decision-banner.escalate {background: rgba(255,170,0,.12); border-color: rgba(255,190,64,.38); color: #ffc04d;}
      .decision-banner.escalate .decision-dot {background: #ffc04d;}
      .decision-banner.needs-info {background: rgba(43,124,255,.12); border-color: rgba(90,155,255,.36); color: #6fa8ff;}
      .decision-banner.needs-info .decision-dot {background: #6fa8ff;}
      .detail-grid {display: grid; grid-template-columns: repeat(5, minmax(0,1fr)); gap: .75rem; margin-bottom: 1.25rem;}
      .detail-card {
        min-width: 0; padding: .9rem 1rem; border: 1px solid rgba(128,128,128,.22);
        border-radius: 12px; background: rgba(128,128,128,.055);
      }
      .detail-card span {display: block; margin-bottom: .42rem; font-size: .76rem; font-weight: 650; letter-spacing: .045em; text-transform: uppercase; opacity: .62;}
      .detail-card strong {display: block; font-size: 1rem; line-height: 1.35; overflow-wrap: anywhere; word-break: break-word;}
      [data-testid="stForm"] {border-radius: 16px; border-color: rgba(128,128,128,.22); padding: 1.2rem;}
      [data-testid="stTabs"] button {font-weight: 600;}
      @media (max-width: 900px) {.detail-grid {grid-template-columns: repeat(2, minmax(0,1fr));}}
      @media (max-width: 520px) {.detail-grid {grid-template-columns: 1fr;}}
    </style>
    """,
    unsafe_allow_html=True,
)
st.title("AccessOps decision console")
st.caption(
    "Policy-grounded recommendation → deterministic guardrails → ticket and audit record. "
    "This application recommends access; it never grants it."
)

if not os.getenv("OPENAI_API_KEY"):
    st.error("OPENAI_API_KEY is not set in the terminal that launched Streamlit.")
    st.stop()

st.sidebar.subheader("Runtime")
st.sidebar.code(MODEL)
st.sidebar.caption("The API key is read from the process environment and is never displayed.")

user_options = _users()
user_labels = {
    user_id: f"{user_id} — {name}"
    for user_id, name in user_options
}

with st.form("access_request"):
    left, right = st.columns(2)
    with left:
        system = st.selectbox("System", ["agent", "baseline"], index=0)
    with right:
        requester = st.selectbox(
            "Requester", [user_id for user_id, _ in user_options],
            format_func=lambda user_id: user_labels[user_id],
        )
    request_text = st.text_area(
        "Access request",
        value=(
            "Need read access to dev payment-service logs for three days to debug "
            "a failed integration test."
        ),
        height=120,
    )
    submitted = st.form_submit_button("Evaluate request", type="primary")

if submitted:
    if not request_text.strip():
        st.warning("Enter an access request.")
    else:
        request_id = f"UI-{uuid4().hex[:8].upper()}"
        try:
            with st.spinner("Checking identity, registry facts, policies, and guardrails…"):
                st.session_state["accessops_result"] = decide(
                    system,
                    request_id,
                    request_text.strip(),
                    requester,
                    write_audit=True,
                )
        except Exception as exc:  # UI boundary: show the error without losing the form
            st.exception(exc)

result = st.session_state.get("accessops_result")
if result:
    final = result["final_decision"]
    pre = result["pre_guardrail"]
    st.divider()
    _decision_banner(final["decision"])
    _detail_cards(final)

    final_tab, guardrail_tab, trace_tab, ticket_tab, raw_tab = st.tabs(
        ["Final decision", "Guardrail", "Tool trace", "Ticket", "Full record"]
    )
    with final_tab:
        st.write(final.get("reasoning", ""))
        st.write("**Policy evidence:**", ", ".join(final.get("cited_policies") or []) or "None")
        if final.get("missing_info"):
            st.write("**Missing information:**", ", ".join(final["missing_info"]))
    with guardrail_tab:
        before, after = st.columns(2)
        before.subheader("Before guardrails")
        before.json(pre)
        after.subheader("After guardrails")
        after.json(final)
        st.subheader("Override record")
        if result["overrides"]:
            st.json(result["overrides"])
        else:
            st.caption("No deterministic guardrail override fired.")
    with trace_tab:
        if result["tool_trace"]:
            for index, event in enumerate(result["tool_trace"], 1):
                name = event.get("tool", "tool")
                with st.expander(f"{index}. {name}", expanded=index == 1):
                    st.write("**Arguments**")
                    st.json(event.get("args", {}))
                    st.write("**Result**")
                    st.json(event.get("result"))
        else:
            st.caption("The zero-tool baseline has no tool trace.")
    with ticket_tab:
        st.json(result["ticket"])
    with raw_tab:
        st.json(result)
