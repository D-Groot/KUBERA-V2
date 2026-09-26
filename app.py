"""
app.py — KUBERA v2 Decision Console (Streamlit)

Redesigned to match the KUBERA UI mockups:

  Mockup 1 (Start / New Application):
      sidebar nav | header + hero | 4-step stepper | upload zone
      | required-document cards | right rail (How KUBERA Helps,
      Decision Indicators, Source Traceability)

  Mockup 2 (Application Detail):
      breadcrumb + actions | decision banner with confidence ring
      | stat tiles | Evidence by Category table | tabs (Evidence
      Analysis / Application Details / Reasoning / Source Traceability)
      | right rail (Decision Insights, Reasoning, Request for
      Additional Information, Status Timeline, Assistant)

Still a thin UI layer: talks to app_core.py / db.py only.
"""

from __future__ import annotations
import os
import tempfile
import uuid

import streamlit as st

import app_core
import db
import seed_corpus

# ---------------------------------------------------------------------------
# Page setup
# ---------------------------------------------------------------------------

st.set_page_config(
    page_title="KUBERA — Trustworthy Decision Intelligence",
    layout="wide",
)

STATE_COLORS = {
    "sufficient": "#1a7f37",
    "incomplete": "#b7791f",
    "conflicting": "#cf222e",
    "questionable_quality": "#bf3989",
    "needs_more_info": "#0969da",
    "cannot_conclude": "#57606a",
}
STATE_LABELS = {
    "sufficient": "Sufficient Evidence",
    "incomplete": "Incomplete Evidence",
    "conflicting": "Conflicting Information",
    "questionable_quality": "Questionable Quality",
    "needs_more_info": "Additional Information Required",
    "cannot_conclude": "No Reliable Conclusion",
}
STATE_ICON = {
    "sufficient": "ok",
    "incomplete": "warn",
    "conflicting": "bad",
    "questionable_quality": "warn",
    "needs_more_info": "info",
    "cannot_conclude": "muted",
}

ACCENT = "#2f6feb"
NAVY = "#0f1e3d"

st.markdown(f"""
<style>
    :root {{
        --kb-accent: {ACCENT};
        --kb-accent-soft: rgba(47, 111, 235, 0.12);
        --kb-navy: {NAVY};
        --kb-radius: 12px;
        --kb-border: rgba(128, 128, 128, 0.22);
        --kb-green: #1a7f37;
        --kb-amber: #b7791f;
        --kb-red: #cf222e;
        --kb-blue: #0969da;
        --kb-grey: #57606a;
    }}

    /* ---------------- Sidebar: dark navy brand nav ---------------- */
    [data-testid="stSidebar"] {{
        background: var(--kb-navy);
    }}
    [data-testid="stSidebar"] * {{
        color: #dbe4f5 !important;
    }}
    [data-testid="stSidebar"] .kb-brand-title {{
        color: #ffffff !important;
        font-size: 1.35rem; font-weight: 800; letter-spacing: 0.02em;
        margin: 0;
    }}
    [data-testid="stSidebar"] .kb-brand-sub {{
        color: #8fa3cc !important;
        font-size: 0.78rem; margin-top: 2px;
    }}
    [data-testid="stSidebar"] .kb-nav-note {{
        color: #8fa3cc !important; font-size: 0.78rem; line-height: 1.5;
        border-top: 1px solid rgba(255,255,255,0.12);
        padding-top: 12px; margin-top: 18px;
    }}
    [data-testid="stSidebar"] .stButton > button {{
        background: rgba(255,255,255,0.06);
        border: 1px solid rgba(255,255,255,0.14);
        color: #dbe4f5 !important;
        text-align: left;
    }}
    [data-testid="stSidebar"] .stButton > button:hover {{
        background: rgba(255,255,255,0.14);
        border-color: rgba(255,255,255,0.3);
    }}
    [data-testid="stSidebar"] .stButton > button[kind="primary"] {{
        background: var(--kb-accent) !important;
        border-color: var(--kb-accent) !important;
        color: #ffffff !important;
    }}
    [data-testid="stSidebar"] hr {{ border-color: rgba(255,255,255,0.12) !important; }}

    /* ---------------- Generic surfaces ---------------- */
    .kb-card {{
        background: var(--secondary-background-color);
        border: 1px solid var(--kb-border);
        border-radius: var(--kb-radius);
        padding: 16px 18px;
        margin-bottom: 12px;
        color: var(--text-color) !important;
    }}
    .kb-card * {{ color: var(--text-color) !important; }}
    .kb-card h1, .kb-card h2, .kb-card h3, .kb-card h4 {{ margin-top: 0; }}

    .kb-hero {{
        background: linear-gradient(100deg, var(--kb-accent-soft), rgba(47,111,235,0.04));
        border: 1px solid rgba(47, 111, 235, 0.28);
        border-radius: var(--kb-radius);
        padding: 22px 26px;
        margin-bottom: 16px;
        color: var(--text-color) !important;
    }}
    .kb-hero * {{ color: var(--text-color) !important; }}

    .kb-page-title {{
        font-size: 1.7rem; font-weight: 800; letter-spacing: -0.01em;
        color: var(--text-color); margin-bottom: 2px;
    }}
    .kb-page-sub {{
        color: var(--text-color); opacity: 0.65; margin-bottom: 1.1rem; font-size: 0.95rem;
    }}
    .kb-step-label {{
        font-size: 0.74rem; font-weight: 700; letter-spacing: 0.09em;
        color: var(--kb-accent) !important; text-transform: uppercase; margin-bottom: 4px;
    }}
    .kb-breadcrumb {{
        font-size: 0.82rem; color: var(--text-color); opacity: 0.6; margin-bottom: 6px;
    }}

    /* ---------------- Pills / badges ---------------- */
    .kb-pill {{
        display: inline-block; padding: 4px 12px; margin: 3px 4px 3px 0;
        border-radius: 999px; font-size: 0.8rem; font-weight: 600;
        background: var(--kb-accent-soft); color: var(--kb-accent) !important;
        border: 1px solid rgba(47, 111, 235, 0.35);
    }}
    .kb-badge {{
        display: inline-flex; align-items: center; gap: 6px;
        padding: 4px 12px; border-radius: 999px;
        font-size: 0.78rem; font-weight: 700; letter-spacing: 0.02em;
        color: #ffffff !important;
    }}
    .kb-dot {{ width: 8px; height: 8px; border-radius: 50%; background: #ffffff; display: inline-block; }}

    .kb-status {{
        display: inline-flex; align-items: center; gap: 6px;
        padding: 4px 12px; border-radius: 999px;
        font-size: 0.78rem; font-weight: 700;
    }}
    .kb-status-ok    {{ background: rgba(26,127,55,0.12);  color: var(--kb-green) !important; }}
    .kb-status-warn  {{ background: rgba(183,121,31,0.14); color: var(--kb-amber) !important; }}
    .kb-status-bad   {{ background: rgba(207,34,46,0.12);  color: var(--kb-red) !important; }}
    .kb-status-info  {{ background: rgba(9,105,218,0.12);  color: var(--kb-blue) !important; }}
    .kb-status-muted {{ background: rgba(87,96,106,0.14);  color: var(--kb-grey) !important; }}

    /* ---------------- Stepper ---------------- */
    .kb-stepper {{ display: flex; align-items: center; gap: 10px; margin: 14px 0 18px 0; flex-wrap: wrap; }}
    .kb-step {{ display: flex; align-items: center; gap: 8px; }}
    .kb-step-circle {{
        width: 28px; height: 28px; border-radius: 50%;
        display: inline-flex; align-items: center; justify-content: center;
        font-size: 0.8rem; font-weight: 800;
        border: 2px solid var(--kb-border); color: var(--text-color); opacity: 0.55;
        flex-shrink: 0;
    }}
    .kb-step-active .kb-step-circle {{
        background: var(--kb-accent); border-color: var(--kb-accent); color: #ffffff !important; opacity: 1;
    }}
    .kb-step-done .kb-step-circle {{
        background: var(--kb-green); border-color: var(--kb-green); color: #ffffff !important; opacity: 1;
    }}
    .kb-step-title {{ font-size: 0.85rem; font-weight: 600; color: var(--text-color); opacity: 0.75; }}
    .kb-step-active .kb-step-title, .kb-step-done .kb-step-title {{ opacity: 1; }}
    .kb-step-line {{ width: 34px; height: 2px; background: var(--kb-border); }}

    /* ---------------- Required doc tiles ---------------- */
    .kb-doc-tile {{
        background: var(--secondary-background-color);
        border: 1px solid var(--kb-border);
        border-radius: var(--kb-radius);
        padding: 12px 14px; height: 100%;
        color: var(--text-color) !important;
    }}
    .kb-doc-tile * {{ color: var(--text-color) !important; }}
    .kb-doc-name {{ font-weight: 700; font-size: 0.9rem; }}
    .kb-doc-hint {{ font-size: 0.76rem; opacity: 0.6; margin-top: 2px; }}

    /* ---------------- Decision banner ---------------- */
    .kb-decision-banner {{
        border: 1px solid var(--kb-border);
        border-left: 6px solid var(--kb-green);
        border-radius: var(--kb-radius);
        background: var(--secondary-background-color);
        padding: 20px 24px; margin-bottom: 14px;
        color: var(--text-color) !important;
    }}
    .kb-decision-banner.is-warn  {{ border-left-color: var(--kb-amber); }}
    .kb-decision-banner.is-bad   {{ border-left-color: var(--kb-red); }}
    .kb-decision-banner.is-info  {{ border-left-color: var(--kb-blue); }}
    .kb-decision-banner.is-muted {{ border-left-color: var(--kb-grey); }}
    .kb-decision-banner * {{ color: var(--text-color) !important; }}
    .kb-reco {{ font-size: 1.6rem; font-weight: 800; letter-spacing: -0.01em; margin: 4px 0 6px 0; }}

    /* Confidence ring */
    .kb-ring {{
        --p: 0; --ring: var(--kb-green);
        width: 118px; height: 118px; border-radius: 50%;
        background: conic-gradient(var(--ring) calc(var(--p) * 1%), rgba(128,128,128,0.18) 0);
        display: flex; align-items: center; justify-content: center;
        margin: 0 auto;
    }}
    .kb-ring-inner {{
        width: 88px; height: 88px; border-radius: 50%;
        background: var(--secondary-background-color);
        display: flex; flex-direction: column; align-items: center; justify-content: center;
    }}
    .kb-ring-value {{ font-size: 1.45rem; font-weight: 800; color: var(--text-color) !important; }}
    .kb-ring-label {{ font-size: 0.68rem; opacity: 0.6; color: var(--text-color) !important; }}

    /* ---------------- Stat tiles ---------------- */
    .kb-stat {{
        background: var(--secondary-background-color);
        border: 1px solid var(--kb-border);
        border-radius: var(--kb-radius);
        padding: 14px 16px; text-align: left; height: 100%;
        color: var(--text-color) !important;
    }}
    .kb-stat * {{ color: var(--text-color) !important; }}
    .kb-stat-num {{ font-size: 1.7rem; font-weight: 800; line-height: 1.1; }}
    .kb-stat-lbl {{ font-size: 0.78rem; opacity: 0.65; margin-top: 2px; }}
    .kb-stat-bar {{ height: 4px; border-radius: 2px; margin-top: 10px; }}

    /* ---------------- Tables ---------------- */
    .kb-table-row {{
        display: grid; grid-template-columns: 2.2fr 1.1fr 2.4fr 0.7fr;
        gap: 10px; align-items: center;
        padding: 12px 14px;
        border: 1px solid var(--kb-border);
        border-radius: var(--kb-radius);
        margin-bottom: 8px;
        background: var(--secondary-background-color);
        color: var(--text-color) !important;
    }}
    .kb-table-row * {{ color: var(--text-color) !important; }}
    .kb-table-head {{
        display: grid; grid-template-columns: 2.2fr 1.1fr 2.4fr 0.7fr;
        gap: 10px; padding: 4px 14px;
        font-size: 0.74rem; font-weight: 700; letter-spacing: 0.06em; text-transform: uppercase;
        color: var(--text-color); opacity: 0.55;
    }}
    .kb-row-name {{ font-weight: 700; font-size: 0.9rem; }}
    .kb-row-hint {{ font-size: 0.74rem; opacity: 0.6; }}
    .kb-row-detail {{ font-size: 0.82rem; opacity: 0.85; }}

    /* ---------------- Timeline ---------------- */
    .kb-tl-item {{
        display: flex; gap: 12px; align-items: flex-start; margin-bottom: 14px;
        color: var(--text-color) !important;
    }}
    .kb-tl-item * {{ color: var(--text-color) !important; }}
    .kb-tl-dot {{
        width: 14px; height: 14px; border-radius: 50%; margin-top: 3px; flex-shrink: 0;
        background: var(--kb-green); box-shadow: 0 0 0 3px rgba(26,127,55,0.18);
    }}
    .kb-tl-dot.pending {{ background: var(--kb-grey); box-shadow: 0 0 0 3px rgba(87,96,106,0.18); }}
    .kb-tl-title {{ font-weight: 700; font-size: 0.88rem; }}
    .kb-tl-time {{ font-size: 0.76rem; opacity: 0.6; }}
    .kb-tl-line {{ width: 2px; flex: 1; background: var(--kb-border); margin-left: 6px; }}

    /* ---------------- Insight list / misc ---------------- */
    .kb-insight {{
        display: flex; gap: 10px; align-items: flex-start; margin-bottom: 10px;
        font-size: 0.86rem; color: var(--text-color) !important;
    }}
    .kb-insight * {{ color: var(--text-color) !important; }}
    .kb-insight-mark {{ font-weight: 800; flex-shrink: 0; width: 18px; text-align: center; }}

    .kb-fact {{
        background: var(--secondary-background-color);
        border: 1px solid var(--kb-border);
        border-left: 4px solid var(--kb-accent);
        border-radius: var(--kb-radius);
        padding: 14px 18px; margin-bottom: 10px;
        color: var(--text-color) !important;
    }}
    .kb-fact * {{ color: var(--text-color) !important; }}

    .kb-request {{
        border: 1px solid rgba(207, 34, 46, 0.35);
        background: rgba(207, 34, 46, 0.06);
        border-radius: var(--kb-radius);
        padding: 14px 16px; margin-bottom: 12px;
        color: var(--text-color) !important;
    }}
    .kb-request * {{ color: var(--text-color) !important; }}
    .kb-request-title {{ color: var(--kb-red) !important; font-weight: 800; font-size: 0.86rem; margin-bottom: 6px; }}

    .kb-assistant {{
        border: 1px dashed rgba(47, 111, 235, 0.5);
        border-radius: var(--kb-radius);
        padding: 14px 16px; margin-top: 14px;
        color: var(--text-color) !important;
        background: var(--kb-accent-soft);
    }}
    .kb-assistant * {{ color: var(--text-color) !important; }}

    /* Buttons */
    .stButton > button {{
        border-radius: var(--kb-radius); font-weight: 600;
        border: 1px solid rgba(128,128,128,0.3);
    }}
    .stButton > button[kind="primary"] {{
        background: var(--kb-accent); border-color: var(--kb-accent); color: #ffffff !important;
    }}

    div[data-testid="stMetricValue"] {{ font-size: 1.9rem; color: var(--text-color) !important; }}
    div[data-testid="stMetricLabel"] {{ color: var(--text-color) !important; opacity: 0.7; }}
    .stCaption, [data-testid="stCaptionContainer"] {{ opacity: 0.85 !important; }}
    details summary, .streamlit-expanderHeader {{ color: var(--text-color) !important; }}
    hr {{ border-color: var(--kb-border) !important; }}
    label[data-testid="stWidgetLabel"] p {{ color: var(--text-color) !important; opacity: 0.9; }}
    .stCheckbox label p {{ color: var(--text-color) !important; }}
    .stCodeBlock, code {{ color: var(--text-color) !important; }}

    [data-testid="stFileUploader"] {{
        border: 2px dashed rgba(47, 111, 235, 0.4);
        border-radius: var(--kb-radius);
        padding: 6px;
    }}
</style>
""", unsafe_allow_html=True)

# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

db.init_db()
seed_corpus.seed_if_needed()

DOC_TYPE_OPTIONS = list(app_core.DOC_TYPE_TO_REQUIREMENT.keys()) + ["other"]

if "case_id" not in st.session_state:
    st.session_state.case_id = None
if "decision" not in st.session_state:
    st.session_state.decision = None
if "view" not in st.session_state:
    st.session_state.view = "start"          # "start" | "detail" | "list"
if "nav" not in st.session_state:
    st.session_state.nav = "Home"

LOAN_HINTS = {
    "income_proof": "Salary slips, ITR, Form 16",
    "kyc": "PAN, Aadhaar, Passport",
    "address_proof": "Utility bill, Rental agreement",
    "bank_statement": "Last 6 months",
    "property_documents": "Title deed, NOC, EC",
    "credit_report": "CIBIL / Credit history",
}

def req_hint(req: str) -> str:
    for key, hint in LOAN_HINTS.items():
        if req.startswith(key):
            return hint
    return "Applicant document"


def pretty(text: str) -> str:
    return text.replace("_", " ").title()


def status_class(state: str) -> str:
    return {
        "sufficient": "kb-status-ok",
        "incomplete": "kb-status-warn",
        "conflicting": "kb-status-bad",
        "questionable_quality": "kb-status-warn",
        "needs_more_info": "kb-status-info",
        "cannot_conclude": "kb-status-muted",
    }.get(state, "kb-status-muted")


def banner_class(state: str) -> str:
    return {
        "sufficient": "",
        "incomplete": "is-warn",
        "conflicting": "is-bad",
        "questionable_quality": "is-warn",
        "needs_more_info": "is-info",
        "cannot_conclude": "is-muted",
    }.get(state, "is-muted")


def badge_html(state: str) -> str:
    color = STATE_COLORS.get(state, "#57606a")
    return (f'<span class="kb-badge" style="background:{color};">'
            f'<span class="kb-dot"></span>{STATE_LABELS.get(state, state)}</span>')

# ---------------------------------------------------------------------------
# Sidebar — brand + navigation + case controls
# ---------------------------------------------------------------------------

with st.sidebar:
    st.markdown(
        '<p class="kb-brand-title">KUBERA</p>'
        '<p class="kb-brand-sub">Trustworthy Decision Intelligence</p>',
        unsafe_allow_html=True,
    )
    st.divider()

    nav = st.radio(
        "Navigation",
        options=["Home", "New Application", "Applications", "Evidence Library", "Reports", "Settings"],
        key="nav",
        label_visibility="collapsed",
    )

    st.divider()

    if nav in ("Home", "New Application"):
        st.markdown('<p class="kb-step-label">Loan Type</p>', unsafe_allow_html=True)

        active_case_before = db.get_case(st.session_state.case_id) if st.session_state.case_id else None
        if active_case_before and st.session_state.get("loan_type_select") != active_case_before["loan_type"]:
            st.session_state["loan_type_select"] = active_case_before["loan_type"]

        loan_type = st.selectbox(
            "Loan type",
            options=list(app_core.LOAN_REQUIREMENTS.keys()),
            format_func=pretty,
            key="loan_type_select",
            label_visibility="collapsed",
        )

        required_preview = app_core.LOAN_REQUIREMENTS.get(loan_type, [])
        pills = "".join(f'<span class="kb-pill">{pretty(req)}</span>' for req in required_preview)
        st.markdown(
            f'<div style="font-size:0.8rem; opacity:0.85; margin-bottom:4px;">Required for '
            f'<b>{pretty(loan_type)}</b></div>{pills}',
            unsafe_allow_html=True,
        )
        st.divider()

        active_case = db.get_case(st.session_state.case_id) if st.session_state.case_id else None
        active_matches = active_case and active_case["loan_type"] == loan_type

        if nav == "New Application":
            st.session_state.case_id = None
            st.session_state.decision = None
            st.session_state.view = "start"

        if not active_matches or nav == "New Application":
            if active_case and nav != "New Application":
                st.caption(
                    f"Active case {st.session_state.case_id} is a "
                    f"{pretty(active_case['loan_type'])}. Starting a new case will not change it."
                )
            if st.button("Start Application", use_container_width=True, type="primary"):
                st.session_state.case_id = app_core.create_case(loan_type)
                st.session_state.decision = None
                # Do not initialize/overwrite the file_uploader widget state here.
                # Streamlit owns the widget state for key=f"uploads_{case_id}".
                st.session_state.view = "start"
                st.rerun()
        else:
            st.caption(f"Active case: {st.session_state.case_id}")
            if st.button("Open Decision Dashboard", use_container_width=True, type="primary"):
                st.session_state.view = "detail"
                st.rerun()

    elif nav == "Applications":
        saved_cases = db.get_cases()
        if saved_cases:
            st.markdown(f'<p class="kb-step-label">{len(saved_cases)} Saved Case(s)</p>',
                        unsafe_allow_html=True)
            for item in saved_cases:
                label = f"{item['case_id']} — {pretty(item['loan_type'])}"
                if st.button(label, use_container_width=True, key=f"open_{item['case_id']}"):
                    st.session_state.case_id = item["case_id"]
                    st.session_state.decision = None
                    st.session_state.view = "detail"
                    st.rerun()
        else:
            st.caption("No saved cases yet. Start an application first.")

    else:
        st.caption("This section is part of the KUBERA console rollout. "
                   "Case decisioning is available under Home / New Application.")

    st.markdown(
        '<p class="kb-nav-note"><b>Evidence-aware decisions,</b><br>'
        'not just confident answers.</p>',
        unsafe_allow_html=True,
    )

# ---------------------------------------------------------------------------
# Placeholder pages
# ---------------------------------------------------------------------------

if nav in ("Evidence Library", "Reports", "Settings"):
    st.markdown(f'<p class="kb-page-title">{nav}</p>', unsafe_allow_html=True)
    st.markdown(
        '<p class="kb-page-sub">This module ships in a later KUBERA rollout. '
        'Decisioning is available from Home or New Application.</p>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="kb-card"><b>Coming soon</b>'
        '<p style="opacity:0.7; margin-bottom:0;">The pipeline, evidence states and audit '
        'trail are fully operational in the Decision Console today.</p></div>',
        unsafe_allow_html=True,
    )
    st.stop()

if nav == "Applications" and st.session_state.view != "detail":
    st.markdown('<p class="kb-page-title">Applications</p>', unsafe_allow_html=True)
    st.markdown('<p class="kb-page-sub">Open a saved case to review its decision evidence.</p>',
                unsafe_allow_html=True)
    saved = db.get_cases()
    if not saved:
        st.info("No applications yet. Start one from the sidebar.")
    else:
        for item in saved:
            c1, c2 = st.columns([3, 1])
            with c1:
                st.markdown(
                    f'<div class="kb-card" style="padding:12px 16px; margin-bottom:8px;">'
                    f'<b>{item["case_id"]}</b> &nbsp; <span class="kb-pill">{pretty(item["loan_type"])}</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with c2:
                if st.button("Open", key=f"list_open_{item['case_id']}", use_container_width=True):
                    st.session_state.case_id = item["case_id"]
                    st.session_state.decision = None
                    st.session_state.view = "detail"
                    st.rerun()
    st.stop()

# ---------------------------------------------------------------------------
# STEP FLOW 1 — Start / Upload (Mockup 1)
# ---------------------------------------------------------------------------

def render_start(case_id):
    case = db.get_case(case_id)
    loan_type = case["loan_type"]
    required = app_core.LOAN_REQUIREMENTS.get(loan_type, [])
    existing_docs = db.get_documents(case_id)
    decision = st.session_state.decision

    main_col, rail_col = st.columns([0.72, 0.28])

    # ------------------------------ main column ------------------------------
    with main_col:
        st.markdown(f'<p class="kb-page-title">{pretty(loan_type)} Application</p>',
                    unsafe_allow_html=True)
        st.markdown(
            '<p class="kb-page-sub">Upload your documents and let KUBERA analyze the evidence, '
            'assess risks and provide a trustworthy decision with clear explanations.</p>',
            unsafe_allow_html=True,
        )

        st.markdown(
            '<div class="kb-hero"><h3 style="margin-top:0;">Smarter Decisions, Greater Confidence</h3>'
            '<p style="opacity:0.8; margin-bottom:0;">KUBERA analyzes your documents, checks for '
            'inconsistencies, assesses risk and tells you when more information is needed — so you '
            'can move forward with confidence.</p></div>',
            unsafe_allow_html=True,
        )

        # Stepper
        done_upload = len(existing_docs) > 0
        done_analysis = decision is not None
        steps = [
            ("1", "Upload Documents", done_upload),
            ("2", "Analyze Evidence", done_analysis),
            ("3", "Get Decision", done_analysis),
            ("4", "View Report", False),
        ]
        parts = []
        for i, (num, title, done) in enumerate(steps):
            cls = "kb-step-done" if done else ("kb-step-active" if i == 0 or (i == 1 and done_upload) else "")
            parts.append(f'<div class="kb-step {cls}"><span class="kb-step-circle">{num}</span>'
                         f'<span class="kb-step-title">{title}</span></div>')
            if i < len(steps) - 1:
                parts.append('<div class="kb-step-line"></div>')
        st.markdown(f'<div class="kb-stepper">{"".join(parts)}</div>', unsafe_allow_html=True)

        # Upload
        st.markdown('<p class="kb-step-label">Step 1 — Upload Documents</p>', unsafe_allow_html=True)
        st.caption("Use the uploader's add control to attach files. Each document is integrity-checked "
                   "and tagged automatically.")

        uploaded_files = st.file_uploader(
            "Applicant documents (PDF, image, DOCX, JSON, CSV, TXT)",
            accept_multiple_files=True,
            type=["pdf", "png", "jpg", "jpeg", "docx", "json", "csv", "txt"],
            key=f"uploads_{case_id}",
            label_visibility="collapsed",
        )

        attached_key = f"attached_names_{case_id}"
        if attached_key not in st.session_state:
            st.session_state[attached_key] = set()

        pending = [f for f in (uploaded_files or []) if f.name not in st.session_state[attached_key]]

        if pending:
            active_case = db.get_case(case_id)
            required_for_loan = app_core.LOAN_REQUIREMENTS[active_case["loan_type"]]
            required_bank = next((r for r in required_for_loan if r.startswith("bank_statement_")), None)
            eligible = ["other"] + [
                dt for dt, req in app_core.DOC_TYPE_TO_REQUIREMENT.items()
                if (req in required_for_loan and not req.startswith("bank_statement_"))
                or req == "bank_statement"
            ]
            if required_bank:
                eligible.append(required_bank)
            eligible = list(dict.fromkeys(eligible))

            doc_type_map = {}
            cols = st.columns(min(3, len(pending)))
            for i, f in enumerate(pending):
                with cols[i % len(cols)]:
                    doc_type_map[f.name] = st.selectbox(
                        f"Type for {f.name}", eligible, key=f"doctype_{case_id}_{f.name}"
                    )

            upload_dir = os.path.join(tempfile.gettempdir(), "kubera_uploads", case_id)
            os.makedirs(upload_dir, exist_ok=True)
            results = []
            tampered_count = 0
            for f in pending:
                save_path = os.path.join(upload_dir, f"{uuid.uuid4().hex}_{os.path.basename(f.name)}")
                with open(save_path, "wb") as out:
                    out.write(f.getbuffer())
                result = app_core.add_document(case_id, save_path, doc_type_map[f.name])
                result["saved_path"] = save_path
                results.append(result)
                if result["integrity_result"].get("is_tampered"):
                    tampered_count += 1
                st.session_state[attached_key].add(f.name)

            prev_tampered = st.session_state.get(f"tampered_{case_id}", 0)
            st.session_state[f"tampered_{case_id}"] = prev_tampered + tampered_count

            st.success(f"Attached {len(results)} document(s).")
            for r in results:
                is_tampered = r["integrity_result"].get("is_tampered")
                flag = "ATTENTION: possible tamper" if is_tampered else "Verified clean"
                st.caption(f"{flag} — {r['filename']} | text extracted: {r['text_extracted']}")
                ela_path = r["integrity_result"].get("ela_image_path")
                if is_tampered and ela_path and os.path.exists(ela_path):
                    with st.expander(f"Tamper-detection evidence: {r['filename']}"):
                        ic1, ic2 = st.columns(2)
                        with ic1:
                            st.image(r["saved_path"], caption="Original upload")
                        with ic2:
                            st.image(ela_path, caption="ELA diff (brighter = more likely edited)")
                        st.caption("Issues: " + (", ".join(r["integrity_result"].get("issues", [])) or "none listed"))
            st.rerun()

        if existing_docs:
            with st.expander(f"{len(existing_docs)} document(s) attached to this case", expanded=False):
                for d in existing_docs:
                    st.markdown(
                        f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                        f'<b>{d["filename"]}</b> &nbsp; <span class="kb-pill">{d["doc_type"]}</span>'
                        f' &nbsp; via {d["extraction_method"]}</div>',
                        unsafe_allow_html=True,
                    )

        st.divider()

        # Required documents
        st.markdown('<p class="kb-step-label">Required Documents</p>', unsafe_allow_html=True)
        missing_now = set(decision["missing_evidence"]) if decision else set()
        req_cols = st.columns(3)
        for i, req in enumerate(required):
            with req_cols[i % 3]:
                state_cls = "kb-status-warn" if req in missing_now else "kb-status-ok"
                state_txt = "Needed" if req in missing_now else "Provided"
                st.markdown(
                    f'<div class="kb-doc-tile">'
                    f'<div class="kb-doc-name">{pretty(req)}</div>'
                    f'<div class="kb-doc-hint">{req_hint(req)}</div>'
                    f'<div style="margin-top:8px;"><span class="kb-status {state_cls}">'
                    f'<span class="kb-dot" style="background:currentColor;"></span>{state_txt}</span></div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
        st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)

        # Proceed to analysis
        if existing_docs:
            if st.button("Proceed to Analysis", type="primary", use_container_width=True):
                with st.status("Running KUBERA pipeline", expanded=True) as status:
                    st.write("Analyzing documents: OCR, text extraction, field extraction.")
                    extraction = app_core.run_extraction(case_id)
                    st.write(f"  {extraction['claims_extracted']} claims extracted from "
                             f"{extraction['documents_processed']} document(s).")
                    st.write("Cross-checking income and identity across documents.")
                    st.write("Matching policy clauses and historical cases.")
                    st.write("Finalizing deterministic evidence assessment.")
                    decision = app_core.get_decision(case_id)
                    status.update(label="Analysis complete.", state="complete")
                st.session_state.decision = decision
                st.session_state.view = "detail"
                st.rerun()
        else:
            st.button("Proceed to Analysis", use_container_width=True, disabled=True)
            st.caption("Upload at least one document to enable analysis.")

    # ------------------------------ right rail -------------------------------
    with rail_col:
        st.markdown(
            '<div class="kb-card"><h4 style="margin-top:0;">How KUBERA Helps</h4>'
            '<p style="font-size:0.85rem; margin-bottom:6px;"><b>Checks document validity</b><br>'
            '<span style="opacity:0.7;">Verifies authenticity and completeness.</span></p>'
            '<p style="font-size:0.85rem; margin-bottom:6px;"><b>Detects inconsistencies</b><br>'
            '<span style="opacity:0.7;">Finds conflicts and unusual patterns.</span></p>'
            '<p style="font-size:0.85rem; margin-bottom:6px;"><b>Assesses risk</b><br>'
            '<span style="opacity:0.7;">Evaluates financial and behavioural signals.</span></p>'
            '<p style="font-size:0.85rem; margin-bottom:6px;"><b>Explains the decision</b><br>'
            '<span style="opacity:0.7;">Shows why and how the decision was made.</span></p>'
            '<p style="font-size:0.85rem; margin-bottom:0;"><b>Requests more information</b><br>'
            '<span style="opacity:0.7;">Only when needed, with clear reasons.</span></p></div>',
            unsafe_allow_html=True,
        )

        st.markdown(
            '<div class="kb-card"><h4 style="margin-top:0;">Decision Indicators</h4>'
            + "".join(
                f'<div class="kb-insight"><span class="kb-insight-mark" style="color:{STATE_COLORS[s]};">'
                f'{"+" if s == "sufficient" else ("x" if s == "conflicting" else "!")}</span>'
                f'<span><b>{STATE_LABELS[s]}</b><br>'
                f'<span style="opacity:0.65; font-size:0.78rem;">{desc}</span></span></div>'
                for s, desc in [
                    ("sufficient", "All checks passed. Ready for decision."),
                    ("incomplete", "Some documents are missing or unclear."),
                    ("conflicting", "Documents or data do not match."),
                    ("questionable_quality", "Document quality or source is uncertain."),
                    ("needs_more_info", "More details needed for a reliable decision."),
                    ("cannot_conclude", "Current information is not sufficient for a decision."),
                ]
            )
            + '</div>',
            unsafe_allow_html=True,
        )

        st.markdown(
            '<div class="kb-card"><h4 style="margin-top:0;">Source Traceability</h4>'
            '<p style="font-size:0.82rem; opacity:0.75; margin-bottom:0;">Every decision is backed '
            'by verifiable sources and document references.</p></div>',
            unsafe_allow_html=True,
        )

# ---------------------------------------------------------------------------
# STEP FLOW 2 — Decision dashboard (Mockup 2)
# ---------------------------------------------------------------------------

def build_report(case_id, decision, docs) -> str:
    lines = [
        "KUBERA DECISION REPORT",
        "=" * 46,
        f"Case ID:        {case_id}",
        f"Loan type:      {decision.get('loan_type', 'n/a')}",
        f"Trust score:    {decision['trust_score']} / 100",
        f"Evidence state: {decision['evidence_state']}",
        f"Recommendation: {decision['recommendation']}",
        f"Tamper level:   {decision.get('tamper_level', 'unknown')}",
        "",
        "EXPLANATION",
        "-" * 46,
        decision["explanation"],
        "",
    ]
    if decision.get("info_request"):
        lines += ["REQUEST TO APPLICANT", "-" * 46, decision["info_request"], ""]
    lines += ["DOCUMENTS", "-" * 46]
    for d in docs:
        lines.append(f"- {d['filename']} ({d['doc_type']}, via {d['extraction_method']})")
    lines += ["", "CONTRADICTIONS", "-" * 46]
    if decision["contradictions"]:
        for c in decision["contradictions"]:
            lines.append(f"- {c.get('field')}: {c.get('source_a')}={c.get('value_a')} vs "
                         f"{c.get('source_b')}={c.get('value_b')} [{c.get('severity')}]")
    else:
        lines.append("None detected.")
    lines += ["", "MISSING EVIDENCE", "-" * 46]
    lines += [f"- {m}" for m in decision["missing_evidence"]] or ["None."]
    lines += ["", "CITATIONS", "-" * 46]
    lines += [f"- [{c['type']}] {c['ref']}" for c in decision["citations"]] or ["None."]
    lines += ["", "AUDIT TRAIL", "-" * 46]
    for e in decision["audit_trail"]:
        lines.append(f"- {e['timestamp']} | {e['step']} -> {e['result']} | {e['detail']}")
    return "\n".join(lines)


def render_detail(case_id):
    decision = st.session_state.decision
    docs = db.get_documents(case_id)
    case = db.get_case(case_id)

    if decision is None:
        # Recompute on first open so a reopened case still shows its decision.
        if docs:
            app_core.run_extraction(case_id)
            decision = app_core.get_decision(case_id)
            st.session_state.decision = decision
        else:
            st.info("This case has no documents yet. Add documents from the start screen.")
            if st.button("Go to upload"):
                st.session_state.view = "start"
                st.rerun()
            st.stop()

    state = decision["evidence_state"]
    trust = decision["trust_score"]
    total_docs = len(docs)
    tampered = st.session_state.get(f"tampered_{case_id}", 0)
    verified = max(total_docs - tampered, 0)
    conflicts = len(decision["contradictions"])
    missing = len(decision["missing_evidence"])
    needs_attention = missing + tampered

    ring_color = STATE_COLORS.get(state, "#57606a")
    if state in ("sufficient",):
        ring_color = "#1a7f37"
    elif state in ("incomplete", "questionable_quality"):
        ring_color = "#b7791f"
    elif state == "conflicting":
        ring_color = "#cf222e"

    # ------------------------- header / breadcrumb ---------------------------
    st.markdown(
        f'<p class="kb-breadcrumb">Home &nbsp;/&nbsp; Applications &nbsp;/&nbsp; {case_id}</p>',
        unsafe_allow_html=True,
    )
    h1, h2 = st.columns([0.6, 0.4])
    with h1:
        st.markdown(
            f'<p class="kb-page-title" style="margin-bottom:0;">'
            f'{pretty(case["loan_type"])} Application &nbsp; {badge_html(state)}</p>',
            unsafe_allow_html=True,
        )
        meta1, meta2, meta3 = st.columns(3)
        meta1.metric("Applicant case", case_id)
        meta2.metric("Documents", total_docs)
        meta3.metric("Loan type", pretty(case["loan_type"]))
    with h2:
        b1, b2 = st.columns(2)
        with b1:
            st.download_button(
                "Download Report",
                data=build_report(case_id, decision, docs),
                file_name=f"kubera_report_{case_id}.txt",
                use_container_width=True,
            )
        with b2:
            if st.button("View Documents", use_container_width=True):
                st.session_state[f"show_docs_{case_id}"] = True
    st.markdown("<div style='height:6px;'></div>", unsafe_allow_html=True)

    main_col, rail_col = st.columns([0.7, 0.3])

    # ------------------------------ main column ------------------------------
    with main_col:
        # Decision banner
        b_cls = banner_class(state)
        st.markdown(
            f'<div class="kb-decision-banner {b_cls}">'
            f'<div style="display:flex; gap:24px; align-items:center; flex-wrap:wrap;">'
            f'<div style="flex:1; min-width:260px;">'
            f'<div class="kb-step-label">Decision Recommendation</div>'
            f'<div class="kb-reco">{decision["recommendation"]}</div>'
            f'<p style="opacity:0.75; font-size:0.88rem; margin-bottom:0;">'
            f'KUBERA grades the evidence so a human officer can decide. '
            f'It never approves or rejects on its own.</p>'
            f'</div>'
            f'<div class="kb-ring" style="--p:{trust}; --ring:{ring_color};">'
            f'<div class="kb-ring-inner"><span class="kb-ring-value">{trust}%</span>'
            f'<span class="kb-ring-label">Trust Score</span></div></div>'
            f'<div style="min-width:200px;">'
            f'<div style="margin-bottom:6px;">{badge_html(state)}</div>'
            f'<div style="margin-bottom:6px;"><span class="kb-status '
            f'{"kb-status-warn" if missing else "kb-status-ok"}">'
            f'{"Minor gaps found" if missing else "No gaps found"}</span></div>'
            f'<div style="margin-bottom:6px;"><span class="kb-status '
            f'{"kb-status-info" if decision.get("info_request") else "kb-status-muted"}">'
            f'{"Additional info required" if decision.get("info_request") else "No extra info requested"}'
            f'</span></div>'
            f'<div><span class="kb-status {"kb-status-bad" if conflicts else "kb-status-ok"}">'
            f'{"Conflicts detected" if conflicts else "No conflicts detected"}</span></div>'
            f'</div></div></div>',
            unsafe_allow_html=True,
        )

        # Stat tiles
        s1, s2, s3, s4 = st.columns(4)
        tiles = [
            (s1, total_docs, "Total Documents", ACCENT),
            (s2, verified, "Valid and Verified", "#1a7f37"),
            (s3, needs_attention, "Needs Attention", "#b7791f"),
            (s4, conflicts, "Conflicts Found", "#cf222e" if conflicts else "#57606a"),
        ]
        for col, num, lbl, bar in tiles:
            with col:
                st.markdown(
                    f'<div class="kb-stat"><div class="kb-stat-num">{num}</div>'
                    f'<div class="kb-stat-lbl">{lbl}</div>'
                    f'<div class="kb-stat-bar" style="background:{bar};"></div></div>',
                    unsafe_allow_html=True,
                )
        st.markdown("<div style='height:10px;'></div>", unsafe_allow_html=True)

        # Tabs
        tab_ev, tab_app, tab_reason, tab_src = st.tabs(
            ["Evidence Analysis", "Application Details", "Reasoning", "Source Traceability"]
        )

        with tab_ev:
            st.markdown('<p class="kb-step-label">Evidence by Category</p>', unsafe_allow_html=True)
            st.markdown(
                '<div class="kb-table-head"><span>Category</span><span>Status</span>'
                '<span>Details</span><span>Action</span></div>',
                unsafe_allow_html=True,
            )
            loan_reqs = app_core.LOAN_REQUIREMENTS.get(case["loan_type"], [])
            provided_types = {d["doc_type"] for d in docs}
            missing_set = set(decision["missing_evidence"])
            for req in loan_reqs:
                is_missing = req in missing_set
                ok = (not is_missing) and any(
                    req.startswith(dt) or dt.startswith(req) or
                    (req.startswith("bank_statement") and dt == "bank_statement")
                    for dt in provided_types
                )
                if is_missing:
                    cls, txt = "kb-status-warn", "Incomplete"
                    detail = "Not provided yet. Required for a reliable decision."
                elif ok:
                    cls, txt = "kb-status-ok", "Sufficient"
                    detail = "Provided and verified against other sources."
                else:
                    cls, txt = "kb-status-muted", "Pending"
                    detail = "Awaiting analysis or additional checks."
                st.markdown(
                    f'<div class="kb-table-row">'
                    f'<div><div class="kb-row-name">{pretty(req)}</div>'
                    f'<div class="kb-row-hint">{req_hint(req)}</div></div>'
                    f'<div><span class="kb-status {cls}">'
                    f'<span class="kb-dot" style="background:currentColor;"></span>{txt}</span></div>'
                    f'<div class="kb-row-detail">{detail}</div>'
                    f'<div>{"Review" if is_missing else "View"}</div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )

            st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
            st.markdown('<p class="kb-step-label">Document Dates and Recency</p>', unsafe_allow_html=True)
            for item in decision.get("document_recency", []):
                score = item["recency_score"]
                score_txt = "unknown" if score is None else f"{score:.0%}"
                st.markdown(
                    f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                    f'<b>{item["filename"]}</b> &nbsp; date: {item["document_date"] or "not extracted"} '
                    f'&nbsp; recency: {score_txt}</div>',
                    unsafe_allow_html=True,
                )

            if decision["contradictions"]:
                st.markdown('<p class="kb-step-label">Contradictions Found</p>', unsafe_allow_html=True)
                for c in decision["contradictions"]:
                    cc1, cc2 = st.columns(2)
                    with cc1:
                        st.markdown(f"**{c.get('source_a', '?')}**")
                        st.code(str(c.get("value_a", "?")))
                    with cc2:
                        st.markdown(f"**{c.get('source_b', '?')}**")
                        st.code(str(c.get("value_b", "?")))
                    st.caption(f"Field: {c.get('field')} | Severity: {c.get('severity')} | "
                               f"Method: {c.get('method')}")
                    st.divider()

            if decision["missing_evidence"]:
                st.markdown('<p class="kb-step-label">Missing Evidence Checklist</p>',
                            unsafe_allow_html=True)
                for m in decision["missing_evidence"]:
                    st.checkbox(pretty(m), value=False, disabled=True, key=f"missing_{case_id}_{m}")

        with tab_app:
            st.markdown('<p class="kb-step-label">Case Details</p>', unsafe_allow_html=True)
            st.markdown(
                f'<div class="kb-card"><b>Case ID:</b> {case_id}<br>'
                f'<b>Loan type:</b> {pretty(case["loan_type"])}<br>'
                f'<b>Trust score:</b> {decision["trust_score"]} / 100<br>'
                f'<b>Document recency:</b> {decision.get("recency_score", 0.5):.0%}<br>'
                f'<b>Tamper level:</b> {decision.get("tamper_level", "unknown")}</div>',
                unsafe_allow_html=True,
            )
            st.markdown('<p class="kb-step-label">Attached Documents</p>', unsafe_allow_html=True)
            if docs:
                for d in docs:
                    st.markdown(
                        f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                        f'<b>{d["filename"]}</b> &nbsp; <span class="kb-pill">{d["doc_type"]}</span>'
                        f' &nbsp; via {d["extraction_method"]}</div>',
                        unsafe_allow_html=True,
                    )
            else:
                st.caption("No documents attached.")

        with tab_reason:
            st.markdown('<p class="kb-step-label">Explanation</p>', unsafe_allow_html=True)
            st.markdown(f'<div class="kb-fact">{decision["explanation"]}</div>',
                        unsafe_allow_html=True)
            if decision.get("info_request"):
                st.markdown('<p class="kb-step-label">Request to Applicant</p>', unsafe_allow_html=True)
                st.markdown(f'<div class="kb-fact">{decision["info_request"]}</div>',
                            unsafe_allow_html=True)

        with tab_src:
            st.markdown('<p class="kb-step-label">Citations</p>', unsafe_allow_html=True)
            if decision["citations"]:
                for c in decision["citations"]:
                    st.markdown(
                        f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                        f'<span class="kb-pill">{c["type"]}</span> &nbsp; <code>{c["ref"]}</code></div>',
                        unsafe_allow_html=True,
                    )
            else:
                st.caption("No matching policy clauses or historical cases retrieved.")
            st.markdown('<p class="kb-step-label">Audit Trail</p>', unsafe_allow_html=True)
            for entry in decision["audit_trail"]:
                st.markdown(
                    f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                    f'<b>{entry["step"]}</b> &nbsp; <span style="opacity:0.6;">{entry["timestamp"]}</span>'
                    f'<br><span style="opacity:0.8; font-size:0.84rem;">Result: {entry["result"]} — '
                    f'{entry["detail"]}</span></div>',
                    unsafe_allow_html=True,
                )

        # Documents overlay (from View Documents button)
        if st.session_state.pop(f"show_docs_{case_id}", False):
            st.session_state[f"force_docs_{case_id}"] = True
        if st.session_state.get(f"force_docs_{case_id}"):
            with st.expander("Attached documents", expanded=True):
                for d in docs:
                    st.markdown(
                        f'<div class="kb-card" style="padding:10px 14px; margin-bottom:6px;">'
                        f'<b>{d["filename"]}</b> &nbsp; <span class="kb-pill">{d["doc_type"]}</span></div>',
                        unsafe_allow_html=True,
                    )
                if st.button("Close", key=f"close_docs_{case_id}"):
                    st.session_state[f"force_docs_{case_id}"] = False
                    st.rerun()

    # ------------------------------ right rail -------------------------------
    with rail_col:
        # Decision insights
        insights = []
        insights.append((STATE_COLORS.get(state, "#57606a"),
                         f"Evidence state: {STATE_LABELS.get(state, state)}."))
        if conflicts:
            insights.append(("#cf222e", f"{conflicts} contradiction(s) found across sources."))
        else:
            insights.append(("#1a7f37", "No contradictions found across sources."))
        if missing:
            insights.append(("#b7791f", f"{missing} required item(s) still missing."))
        else:
            insights.append(("#1a7f37", "All required document categories are present."))
        insights.append(("#0969da", f"Tamper level: {decision.get('tamper_level', 'unknown')}."))
        insights.append(("#57606a",
                         f"Overall document recency: {decision.get('recency_score', 0.5):.0%}."))
        insights.append((STATE_COLORS.get(state, "#57606a"),
                         f"System recommendation: {decision['recommendation']}."))
        st.markdown(
            '<div class="kb-card"><h4 style="margin-top:0;">Decision Insights</h4>'
            + "".join(
                f'<div class="kb-insight"><span class="kb-insight-mark" style="color:{c};">'
                f'{"+" if c in ("#1a7f37",) else ("x" if c == "#cf222e" else "!")}</span>'
                f'<span>{t}</span></div>'
                for c, t in insights
            )
            + '</div>',
            unsafe_allow_html=True,
        )

        # Reasoning
        st.markdown(
            '<div class="kb-card"><h4 style="margin-top:0;">Reasoning <span style="font-size:0.72rem; '
            'opacity:0.6; font-weight:600;">EXPLAINABLE AI</span></h4>'
            f'<p style="font-size:0.85rem; opacity:0.85;">{decision["explanation"]}</p>'
            '<p style="font-size:0.78rem; opacity:0.6; margin-bottom:0;">Every claim above is '
            'traceable to the citations and audit trail in Source Traceability.</p></div>',
            unsafe_allow_html=True,
        )

        # Request for additional information
        if decision.get("info_request"):
            st.markdown(
                f'<div class="kb-request"><div class="kb-request-title">'
                f'Request for Additional Information</div>'
                f'<p style="font-size:0.85rem; margin-bottom:10px;">{decision["info_request"]}</p></div>',
                unsafe_allow_html=True,
            )
            extra = st.file_uploader(
                "Upload additional document",
                accept_multiple_files=False,
                type=["pdf", "png", "jpg", "jpeg", "docx", "json", "csv", "txt"],
                key=f"extra_{case_id}",
            )
            if extra is not None:
                upload_dir = os.path.join(tempfile.gettempdir(), "kubera_uploads", case_id)
                os.makedirs(upload_dir, exist_ok=True)
                save_path = os.path.join(upload_dir, f"{uuid.uuid4().hex}_{os.path.basename(extra.name)}")
                with open(save_path, "wb") as out:
                    out.write(extra.getbuffer())
                app_core.add_document(case_id, save_path, "other")
                st.success("Document attached. Re-run analysis to update the decision.")
                st.session_state.decision = None
                st.rerun()
            if st.button("Skip for now", key=f"skip_{case_id}", use_container_width=True):
                st.session_state[f"skipped_{case_id}"] = True
                st.rerun()

        # Status timeline
        steps = [("Application submitted", True)]
        steps.append(("Documents analyzed", bool(docs)))
        steps.append(("Decision generated", True))
        steps.append(("Final decision (pending)", bool(decision.get("info_request")) and
                      not st.session_state.get(f"skipped_{case_id}", False)))
        tl = ['<div class="kb-card"><h4 style="margin-top:0;">Decision Status Timeline</h4>']
        for i, (title, done) in enumerate(steps):
            dot = "kb-tl-dot" if done else "kb-tl-dot pending"
            entry_ts = decision["audit_trail"][i]["timestamp"] if i < len(decision["audit_trail"]) else ""
            tl.append(
                f'<div class="kb-tl-item"><span class="{dot}"></span>'
                f'<div><div class="kb-tl-title">{title}</div>'
                f'<div class="kb-tl-time">{entry_ts if done else "Pending"}</div></div></div>'
            )
        tl.append('</div>')
        st.markdown("".join(tl), unsafe_allow_html=True)

        # Assistant (read-only suggestion card)
        st.markdown(
            '<div class="kb-assistant"><b>KUBERA Assistant</b>'
            '<p style="font-size:0.82rem; opacity:0.8; margin-bottom:8px;">Suggested next steps:</p>'
            '<p style="font-size:0.8rem; margin-bottom:4px;">- Show me the missing documents</p>'
            '<p style="font-size:0.8rem; margin-bottom:4px;">- Explain the decision</p>'
            '<p style="font-size:0.8rem; margin-bottom:0;">- What happens if I skip the bank statement?</p>'
            '</div>',
            unsafe_allow_html=True,
        )

        st.markdown("<div style='height:8px;'></div>", unsafe_allow_html=True)
        if st.button("Escalate to Human Review", use_container_width=True):
            app_core.escalate_case(case_id)
            st.warning("Case escalated to human review.")

        if st.button("Back to Application Setup", use_container_width=True):
            st.session_state.view = "start"
            st.rerun()

# ---------------------------------------------------------------------------
# Route
# ---------------------------------------------------------------------------

if st.session_state.case_id is None:
    st.markdown('<p class="kb-page-title">KUBERA Decision Console</p>', unsafe_allow_html=True)
    st.markdown(
        '<p class="kb-page-sub">Evidence-aware loan decision support. Start an application from '
        'the sidebar to begin.</p>',
        unsafe_allow_html=True,
    )
    st.markdown(
        '<div class="kb-hero"><h3 style="margin-top:0;">Smarter Decisions, Greater Confidence</h3>'
        '<p style="opacity:0.8; margin-bottom:0;">KUBERA analyzes your documents, checks for '
        'inconsistencies, assesses risk and tells you when more information is needed — so you '
        'can move forward with confidence.</p></div>',
        unsafe_allow_html=True,
    )
    st.info("Select a loan type in the sidebar and press Start Application.")
    st.stop()

if st.session_state.view == "detail":
    render_detail(st.session_state.case_id)
else:
    render_start(st.session_state.case_id)