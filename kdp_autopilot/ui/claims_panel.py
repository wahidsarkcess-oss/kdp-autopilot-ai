"""The "Claims to verify" tab of Quality Control: the owner's verdict and source for each factual claim."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme

SHOW_OPEN = 40


def render_claims(ctx: AppContext, project_id: str, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = session.get(ManuscriptVersion, version_id)
        statuses = svc.claims_for_version(session, version)
        clinical = svc.is_clinical(session, project_id)
    st.caption("The app finds sentences with a figure, a promise, a research claim or a health statement. It never "
               "decides whether one is true: you check each against a trusted source and say where. Health, medical, "
               "research and science claims must be verified before the book can be approved.")
    wanted = st.toggle("This book has clinical or health material (nursing, medicine, first aid, nutrition)",
                       value=clinical, key=f"claims_clinical_{project_id}",
                       help="Then every figure in it must be verified too, not only health and research statements.")
    if wanted != clinical:
        with session_scope(ctx.session_factory) as session:
            svc.set_clinical(session, project_id, wanted)
        st.rerun()

    def strict(status: svc.ClaimStatus) -> bool:
        return status.claim.strict or (clinical and qc.STATISTIC in status.claim.kinds)

    open_ = [s for s in statuses if not s.settled]
    blocking = [s for s in open_ if strict(s)]
    settled = [s for s in statuses if s.settled]
    a, b, c = st.columns(3)
    a.metric("Must verify", len(blocking))
    b.metric("Other open", len(open_) - len(blocking))
    c.metric("Done", len(settled))
    if not statuses:
        st.success("No claims found in this version by the rule-based screen. It misses plainly worded facts, so "
                   "still read every fact yourself.")
        return
    if not open_:
        st.success("Every claim found has your verdict. Run the quality review again to update the report.")
    for status in sorted(open_, key=lambda s: not strict(s))[:SHOW_OPEN]:
        _claim_form(ctx, version_id, status, strict(status))
    if len(open_) > SHOW_OPEN:
        st.caption(f"{len(open_) - SHOW_OPEN} more open claim(s) show once these have a verdict.")
    if settled:
        with st.expander(f"Claims with a verdict ({len(settled)})", icon=":material/task_alt:"):
            for status in settled:
                _settled(ctx, version_id, status)


def _kinds(claim: qc.Claim) -> str:
    return " ".join(theme.pill(qc.KIND_LABELS[k], "wait" if k in qc.STRICT_KINDS else "") for k in claim.kinds)


def _claim_form(ctx: AppContext, version_id: int, status: svc.ClaimStatus, must: bool) -> None:
    claim = status.claim
    with st.container(border=True):
        st.html(f'<div class="kdp-muted">{theme.esc(claim.chapter)}</div><div style="margin:0.3rem 0">'
                f"{_kinds(claim)}</div>")
        st.markdown(f"> {theme.md(claim.text)}")
        if claim.cited:
            st.caption("The sentence cites a source. Open it and check that it says this.")
        with st.form(f"claim_{version_id}_{claim.key}"):
            options = [svc.VERIFIED] if must else [svc.VERIFIED, svc.NOT_A_CLAIM]
            verdict = st.radio("Verdict", options, format_func=lambda v: svc.VERDICT_LABELS[v], horizontal=True,
                               key=f"claim_v_{claim.key}")
            source = st.text_input("Where you checked it (book, article, guideline or page, with its date)",
                                   max_chars=svc.MAX_SOURCE, key=f"claim_s_{claim.key}")
            note = st.text_input("Note (optional; needed for 'not a factual claim')", max_chars=svc.MAX_NOTE,
                                 key=f"claim_n_{claim.key}")
            if must:
                st.caption("If you can't find a trusted source, reword or remove the sentence in the Manuscript Editor.")
            if st.form_submit_button("Save verdict", type="primary"):
                _save(ctx, version_id, claim.key, verdict, source, note)


def _settled(ctx: AppContext, version_id: int, status: svc.ClaimStatus) -> None:
    claim = status.claim
    st.html(f'<div class="kdp-muted">{theme.esc(claim.chapter)}</div><div style="margin:0.3rem 0">{_kinds(claim)} '
            f'{theme.pill(svc.VERDICT_LABELS[status.verdict], "done")}</div>')
    st.markdown(f"> {theme.md(claim.text)}")
    if status.source:
        st.caption(f"Source: {theme.md(status.source)}")
    if status.note:
        st.caption(f"Note: {theme.md(status.note)}")
    if st.button("Reopen", key=f"claim_reopen_{version_id}_{claim.key}"):
        _save(ctx, version_id, claim.key, svc.REOPENED, None, None)


def _save(ctx: AppContext, version_id: int, key: str, verdict: str, source: str | None, note: str | None) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            svc.record_verdict(session, version_id, key, verdict, source=source, note=note)
    except svc.ClaimError as exc:
        st.error(str(exc))
        return
    st.rerun()
