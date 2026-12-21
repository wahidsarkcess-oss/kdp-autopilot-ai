"""The "Claims to verify" tab of Quality Control: every claim found, with filters, the reason it was found, its
severity, the sources attached to it (supplied or checked) and the owner's verdict."""

from __future__ import annotations

from datetime import date

import streamlit as st

from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import quotations as quotes_svc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.services.source_check import SourceCheckError
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.research_pages import _flash

PAGE_SIZE = 25
MISSED_SHOWN = 40
ALL = "All"
STATUS_FILTERS = {
    "open": "Open (no verdict yet)", "must": "Must verify, still open", "supplied": "Source supplied, not checked",
    "verified": "Verified", "not_claim": "Not a factual claim", "teaching": "Teaching material",
    "all": "All claims",
}
NEW_SOURCE = -1


def render_claims(ctx: AppContext, project_id: str, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = session.get(ManuscriptVersion, version_id)
        statuses = svc.claims_for_version(session, version)
        clinical = svc.is_clinical(session, project_id)
        evidence = ev.evidence_by_claim(session, project_id)
        sources = [(s.id, ev.format_citation(s)) for s in ev.list_sources(session)]
        chapters, _, _ = og.version_texts(session, version)
        missed = qc.possible_missed_claims(chapters, [s.claim for s in statuses])
        chapter_ids = {c.title: corr.chapter_id_for(session, version, c.title) for c in chapters}
        candidates = svc.teaching_candidates(session, version)
    st.caption("The app finds sentences with a figure, a promise, a research claim or a health statement. It never "
               "decides whether one is true: you open a trusted source, confirm it says this, and record where. "
               "Health, medical, research and science claims (and every figure in clinical material) must be "
               "verified with a checked source before the book can be approved. A citation in the text is not proof.")
    wanted = st.toggle("This book has clinical or health material (nursing, medicine, first aid, nutrition)",
                       value=clinical, key=f"claims_clinical_{project_id}",
                       help="Then every figure in it must be verified too, not only health and research statements.")
    if wanted != clinical:
        with session_scope(ctx.session_factory) as session:
            svc.set_clinical(session, project_id, wanted)
        st.rerun()

    def must(status: svc.ClaimStatus) -> bool:
        return qc.must_verify(status.claim, clinical)

    def settled(status: svc.ClaimStatus) -> bool:
        return qc.settled_by(status.verdict, status.claim, clinical)

    open_ = [s for s in statuses if not settled(s)]
    blocking = [s for s in open_ if must(s)]
    a, b, c, d = st.columns(4)
    a.metric("Must verify", len(blocking))
    b.metric("Other open", len(open_) - len(blocking))
    c.metric("Done", len(statuses) - len(open_))
    d.metric("Possible misses", len(missed), help="Sentences the screen did not count that you may want to check.")
    if not statuses:
        st.success("No claims found in this version by the rule-based screen. It misses plainly worded facts, so "
                   "still read every fact yourself.")
    elif not open_:
        st.success("Every claim found has your verdict. Run the quality review again to update the report.")

    if candidates:
        _teaching_together(ctx, version_id, candidates)

    if statuses:
        query = st.text_input("Search claims", key=f"claims_q_{version_id}", placeholder="A word from the sentence")
        f1, f2, f3 = st.columns(3)
        chapter_names = list(dict.fromkeys(s.claim.chapter for s in statuses))
        chapter = f1.selectbox("Chapter", [ALL, *chapter_names], key=f"claims_ch_{version_id}")
        kind = f2.selectbox("Claim type", [ALL, *qc.KIND_LABELS], format_func=lambda k: qc.KIND_LABELS.get(k, k),
                            key=f"claims_kind_{version_id}")
        wanted_status = f3.selectbox("Status", list(STATUS_FILTERS), format_func=STATUS_FILTERS.get,
                                     key=f"claims_st_{version_id}")

        def keep(s: svc.ClaimStatus) -> bool:
            rows = evidence.get(s.claim.key, [])
            by_status = {
                "open": not settled(s), "must": not settled(s) and must(s),
                "supplied": not settled(s) and bool(rows) and not any(r.status == ev.CHECKED for r in rows),
                "verified": s.verdict == svc.VERIFIED, "not_claim": s.verdict == svc.NOT_A_CLAIM,
                "teaching": s.verdict == svc.TEACHING, "all": True,
            }[wanted_status]
            return (by_status and (chapter == ALL or s.claim.chapter == chapter)
                    and (kind == ALL or kind in s.claim.kinds)
                    and all(w in s.claim.text.lower() for w in query.lower().split()))

        shown = sorted((s for s in statuses if keep(s)), key=lambda s: (settled(s), not must(s)))
        pages = max(1, -(-len(shown) // PAGE_SIZE))
        page = 1
        if pages > 1:
            page = int(st.number_input(f"Page (of {pages})", min_value=1, max_value=pages, value=1, step=1,
                                       key=f"claims_page_{version_id}"))
        start = (page - 1) * PAGE_SIZE
        st.caption(f"Showing {min(start + 1, len(shown))}–{min(start + PAGE_SIZE, len(shown))} of {len(shown)} "
                   f"matching claim(s); {len(statuses)} found in this version in all.")
        for status in shown[start:start + PAGE_SIZE]:
            _claim_card(ctx, version_id, status, must(status), evidence.get(status.claim.key, []), sources,
                        chapter_ids.get(status.claim.chapter))

    with st.expander("Add a claim the screen missed", icon=":material/add_comment:"):
        st.caption("The screen cannot find every factual or clinical statement. Paste the exact passage from one "
                   "chapter (whole sentences). It then follows the same rules as a found claim: a health, medical, "
                   "research or science claim (or any figure in clinical material) needs a checked library source "
                   "and blocks approval until verified.")
        with st.form(f"claim_manual_{version_id}"):
            m_chapter = st.selectbox("Chapter", [c.title for c in chapters], key=f"claim_m_ch_{version_id}")
            m_text = st.text_area("Exact passage", max_chars=svc.MAX_MANUAL_PASSAGE, key=f"claim_m_t_{version_id}")
            m_kinds = st.multiselect("Claim type", list(qc.MANUAL_KINDS), format_func=qc.KIND_LABELS.get,
                                     key=f"claim_m_k_{version_id}")
            m_note = st.text_input("Note (optional)", max_chars=svc.MAX_NOTE, key=f"claim_m_n_{version_id}")
            if st.form_submit_button("Add claim", type="primary"):
                _run(ctx, lambda s: svc.add_manual_claim(s, version_id, m_chapter, m_text, m_kinds, note=m_note),
                     "Claim added.")

    if missed:
        with st.expander(f"Possible missed claims ({len(missed)})", icon=":material/search:"):
            st.caption("Sentences with a clinical figure, a health term or a plain statement of fact that the claim "
                       "screen did not count. They never block approval and nothing is decided for you: read each, "
                       "and cite, reword or leave it, or track it as a claim.")
            for index, (chapter_title, text, reason) in enumerate(missed[:MISSED_SHOWN]):
                st.html(f'<div class="kdp-muted">{theme.esc(chapter_title)} · {theme.esc(reason)}</div>')
                st.markdown(f"> {theme.no_images(text)}")  # the sentence as the reader sees it
                with st.form(f"claim_track_{version_id}_{index}"):
                    t_kinds = st.multiselect("Claim type", list(qc.MANUAL_KINDS), format_func=qc.KIND_LABELS.get,
                                             key=f"claim_track_k_{version_id}_{index}")
                    if st.form_submit_button("Track as a claim"):
                        _run(ctx, lambda s, c=chapter_title, t=text, k=t_kinds:
                             svc.add_manual_claim(s, version_id, c, t, k), "Claim added.")
            if len(missed) > MISSED_SHOWN:
                st.caption(f"Showing the first {MISSED_SHOWN}; add others with 'Add a claim the screen missed'.")


TEACHING_NOTE = "Case-study patients, practice questions and answers: teaching material, not taught as fact"


def _teaching_together(ctx: AppContext, version_id: int, candidates: list[svc.TeachingCandidate]) -> None:
    ticked = sum(c.under_heading for c in candidates)
    with st.expander(f"Case studies and exercises: record them together ({len(candidates)} found)",
                     icon=":material/school:"):
        st.caption("These open claims sit under a case-study, exercise, question or answers heading (ticked), or "
                   "name a patient, which often means a case study (not ticked: read them first). Untick anything "
                   "the reader is meant to learn as fact: that still needs a source. Each ticked sentence is "
                   "recorded as teaching material with your note, as if you had recorded it on its own; you can "
                   "reopen any of them later.")
        with st.form(f"claims_tb_{version_id}"):
            note = st.text_input("Your note for all of them", value=TEACHING_NOTE, max_chars=300,
                                 key=f"claims_tb_note_{version_id}")
            chosen = []
            chapter = None
            for c in candidates:
                if c.status.claim.chapter != chapter:
                    chapter = c.status.claim.chapter
                    st.markdown(f"**{theme.md(chapter)}**")
                where = f"under '{c.place}'" if c.place else "names a patient"
                text = c.status.claim.text
                label = f"{text[:220]}{'…' if len(text) > 220 else ''}  ({where})"
                if st.checkbox(label, value=c.under_heading, key=f"claims_tb_{version_id}_{c.status.claim.key}"):
                    chosen.append(c.status.claim.key)
            if st.form_submit_button(f"Record the ticked sentences as teaching material ({ticked} ticked at first)",
                                     type="primary"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        done, refused = svc.record_teaching_many(session, version_id, chosen, note)
                except svc.ClaimError as exc:
                    st.error(str(exc))
                    return
                message = f"{done} sentence(s) recorded as teaching material."
                if refused:
                    message += f" {len(refused)} could not be: " + "; ".join(r for _, r in refused[:3])
                _flash(message)


def _pills(status: svc.ClaimStatus, must: bool, severity: str) -> str:
    pills = [theme.pill(qc.SEVERITY_LABELS[severity], "wait" if must else "")]
    pills += [theme.pill(qc.KIND_LABELS[k], "") for k in status.claim.kinds]
    if status.claim.manual:
        pills.append(theme.pill("Tracked after a correction" if qc.tracked_after_correction(status.claim)
                                else "Added by you", ""))
    if status.verdict:
        pills.append(theme.pill(svc.VERDICT_LABELS[status.verdict], "done"))
    return " ".join(pills)


def _claim_card(ctx: AppContext, version_id: int, status: svc.ClaimStatus, must: bool, rows: list[ev.Evidence],
                sources: list[tuple[int, str]], chapter_id: int | None) -> None:
    claim = status.claim
    severity = qc.BLOCKING if must else (qc.HIGH if qc.ABSOLUTE in claim.kinds else qc.MEDIUM)
    dismissable = must and qc.may_dismiss(claim)
    settled = status.verdict == svc.VERIFIED or (status.verdict == svc.NOT_A_CLAIM and (not must or dismissable)) \
        or (status.verdict == svc.TEACHING and qc.teaching_allowed(claim))
    with st.container(border=True):
        st.html(f'<div class="kdp-muted">{theme.esc(claim.chapter)}</div><div style="margin:0.3rem 0">'
                f"{_pills(status, must, severity)}</div>")
        st.markdown(f"> {theme.md(claim.text)}")
        reasons = "; ".join(qc.detection_reasons(claim.text)) or "rule-based screen"
        added = "tracked automatically after a correction replaced a SOURCE NEEDED marker" if \
            qc.tracked_after_correction(claim) else "added by you"
        st.caption("Why it is here: " + (added + ("; screen: " + theme.md(reasons) if
                                                  qc.detection_reasons(claim.text) else "")
                                         if claim.manual else theme.md(reasons)))
        if status.legacy_source:
            st.warning("Verified earlier with a typed source: " + theme.md(status.legacy_source[:300]) + ". That "
                       "verdict is kept in the history but no longer counts: verify again with a checked library "
                       "source and the page or section.")
        for hint in qc.false_positive_hints(claim):
            st.caption(f"Possible false positive: {hint} This is a hint only; you still decide.")
        if claim.cited:
            st.caption("The sentence cites a source. A citation is not proof: open it and check that it says this.")
        for row in rows:
            mark = "Checked" if row.status == ev.CHECKED else "Supplied, not checked"
            st.caption(f"{mark}{' at ' + theme.md(row.section) if row.section else ''}: {theme.md(row.citation)}")
        if status.verdict == svc.NOT_A_CLAIM and must and not dismissable:
            st.warning("This claim was marked as not a factual claim, which no longer counts: it must be verified "
                       "with a checked source.")
        if settled:
            if status.source:
                free_text = status.verdict == svc.VERIFIED and not status.evidence_id
                st.caption(f"Source: {theme.md(status.source)}" + (" (free-text source)" if free_text else ""))
            if status.note:
                st.caption(f"Note: {theme.md(status.note)}")
            if st.button("Reopen", key=f"claim_reopen_{version_id}_{claim.key}"):
                _run(ctx, lambda s: svc.record_verdict(s, version_id, claim.key, svc.REOPENED), "Claim reopened.")
            return
        with st.expander("Review this claim", icon=":material/fact_check:"):
            _attach_form(ctx, version_id, claim, sources)
            checked = [r for r in rows if r.status == ev.CHECKED]
            if checked:
                with st.form(f"claim_verify_{version_id}_{claim.key}"):
                    labels = {r.id: f"{r.citation} At: {r.section}" for r in checked}
                    choice = st.radio("Verified with", list(labels), format_func=labels.get,
                                      key=f"claim_ev_{claim.key}")
                    if st.form_submit_button("Mark verified", type="primary"):
                        _run(ctx, lambda s: svc.record_verdict(s, version_id, claim.key, svc.VERIFIED,
                                                               evidence_id=choice), "Claim verified.")
            elif must:
                st.caption("To verify this claim, attach a source above and tick that you checked it. If you can't "
                           "find a trusted source, reword or remove the sentence.")
            if dismissable:
                st.caption(qc.dismiss_reason(claim) + " If it is not a factual claim (an example, an exercise, "
                           "an opinion), you may record that, with a note on why. It is recorded with your name and "
                           "can be reopened.")
                with st.form(f"claim_dismiss_{version_id}_{claim.key}"):
                    d_note = st.text_input("Why this is not a factual claim", max_chars=svc.MAX_NOTE,
                                           key=f"claim_d_n_{claim.key}")
                    if st.form_submit_button("Mark not a factual claim"):
                        _run(ctx, lambda s: svc.record_verdict(s, version_id, claim.key, svc.NOT_A_CLAIM,
                                                               note=d_note), "Verdict saved.")
            if must and not dismissable and qc.teaching_allowed(claim):
                st.caption("Teaching material: only for a case-study reading, a practice prescription or exercise, a "
                           "table of case data or an answer guide, which the reader is not meant to learn as fact. "
                           "Never for a statement the book teaches: verify that with a source. Recorded under your "
                           "name, listed in the report, and can be reopened.")
                with st.form(f"claim_teach_{version_id}_{claim.key}"):
                    t_note = st.text_input("What it is, and why it is not taught as fact", max_chars=svc.MAX_NOTE,
                                           key=f"claim_t_n_{claim.key}")
                    if st.form_submit_button("Record as teaching material"):
                        _run(ctx, lambda s: svc.record_verdict(s, version_id, claim.key, svc.TEACHING,
                                                               note=t_note), "Recorded as teaching material.")
            if not must:
                with st.form(f"claim_{version_id}_{claim.key}"):
                    verdict = st.radio("Or record", [svc.VERIFIED, svc.NOT_A_CLAIM], horizontal=True,
                                       format_func=lambda v: svc.VERDICT_LABELS[v], key=f"claim_v_{claim.key}")
                    source = st.text_input("Where you checked it (for a verified claim)", max_chars=svc.MAX_SOURCE,
                                           key=f"claim_s_{claim.key}")
                    note = st.text_input("Note (needed for 'not a factual claim')", max_chars=svc.MAX_NOTE,
                                         key=f"claim_n_{claim.key}")
                    if st.form_submit_button("Save verdict"):
                        _run(ctx, lambda s: svc.record_verdict(s, version_id, claim.key, verdict, source=source,
                                                               note=note), "Verdict saved.")
            if claim.manual:
                with st.form(f"claim_withdraw_{version_id}_{claim.key}"):
                    w_note = st.text_input("Why this was added by mistake", max_chars=svc.MAX_NOTE,
                                           key=f"claim_w_n_{claim.key}")
                    if st.form_submit_button("Withdraw this added claim"):
                        _run(ctx, lambda s: svc.withdraw_manual_claim(s, version_id, claim.key, w_note),
                             "Added claim withdrawn.")
            if chapter_id is not None:
                correction_form(ctx, version_id, chapter_id, claim.text, "CLAIM", claim.key,
                                f"Claim: {claim.text[:200]}", f"claim_fix_{version_id}_{claim.key}",
                                "Reword or remove it: your replacement for this sentence")


def correction_form(ctx: AppContext, version_id: int, chapter_id: int, original: str, kind: str, finding_key: str,
                    summary: str, form_key: str, label: str = "Your replacement text") -> None:
    """Propose a correction for one passage. The owner writes the replacement; nothing changes until it is
    accepted and applied in the Corrections tab."""
    with st.form(form_key):
        proposed = st.text_area(label, value=original, key=f"{form_key}_text", height=90)
        if st.form_submit_button("Propose correction"):
            _run(ctx, lambda s: corr.propose(s, version_id, chapter_id, original, proposed, kind=kind,
                                             finding_key=finding_key, summary=summary),
                 "Correction proposed. Accept or reject it in the Corrections tab.")


def source_fields(prefix: str, existing=None) -> dict:
    """The library fields, typed by the owner from the source itself (shared by the library and the claim form)."""

    def g(name: str, default=None):
        return getattr(existing, name) if existing is not None else default

    a, b = st.columns(2)
    fields = {
        "author_org": a.text_input("Author or organisation", value=g("author_org", "") or "", key=f"{prefix}_author",
                                   max_chars=300),
        "title": b.text_input("Title", value=g("title", "") or "", key=f"{prefix}_title", max_chars=500),
    }
    c, d = st.columns(2)
    fields["published"] = c.text_input("Publication date (as the source gives it)", value=g("published", "") or "",
                                       key=f"{prefix}_published", max_chars=40, placeholder="2023, or n.d.")
    fields["locator"] = d.text_input("URL (https) or DOI", value=g("locator", "") or "", key=f"{prefix}_locator",
                                     max_chars=1000)
    types = list(ev.SOURCE_TYPE_LABELS)
    fields["source_type"] = st.selectbox("Type of source", types, format_func=ev.SOURCE_TYPE_LABELS.get,
                                         index=types.index(g("source_type", "GUIDELINE")), key=f"{prefix}_type")
    fields["passage"] = st.text_area("Relevant passage or page (optional)", value=g("passage", "") or "",
                                     key=f"{prefix}_passage", height=70, max_chars=4000)
    return fields


def _attach_form(ctx: AppContext, version_id: int, claim: qc.Claim, sources: list[tuple[int, str]]) -> None:
    with st.form(f"claim_src_{version_id}_{claim.key}"):
        st.markdown("**Attach a source**")
        labels = dict(sources)
        chosen = st.selectbox("Source", [*labels, NEW_SOURCE], key=f"claim_src_pick_{claim.key}",
                              format_func=lambda i: labels.get(i, "New source (fill in below)"))
        section = st.text_input("Page, section or table where it says this", max_chars=300,
                                key=f"claim_src_section_{claim.key}")
        checked = st.checkbox("I opened this source and it supports this exact sentence",
                              key=f"claim_src_ok_{claim.key}",
                              help="Leave it unticked to record the source as supplied but not checked yet.")
        st.caption("For a new source, type its details from the source itself. The app never fills them in.")
        fields = source_fields(f"claim_new_{claim.key}")
        if st.form_submit_button("Save source"):
            def save(session):
                source_id = chosen
                if chosen == NEW_SOURCE:
                    source_id = ev.add_source(session, **fields, last_checked_on=date.today() if checked else None).id
                ev.attach(session, version_id, claim.key, source_id, checked=checked, section=section)
            _run(ctx, save, "Source saved as checked. You can now mark the claim verified." if checked
                 else "Source saved as supplied (not checked yet).")


ERRORS = (svc.ClaimError, ev.EvidenceError, corr.CorrectionError, quotes_svc.QuotationError,
          SourceCheckError)


def _run(ctx: AppContext, action, message: str) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            action(session)
    except ERRORS as exc:
        st.error(str(exc))
        return
    _flash(message)
