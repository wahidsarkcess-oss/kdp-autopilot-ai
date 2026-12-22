"""Quality Control workspaces (v0.16): citation repair, quotation review, chapter corrections, the reference
library, and reports. Nothing here decides for the owner: the screens list what they found, the owner records what
it is, and every change to the text is written by the owner and applied as a new manuscript version."""

from __future__ import annotations

from datetime import date

import streamlit as st

from kdp_autopilot.db.models import Chapter, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import citations as qcit
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import qc_reports as rep
from kdp_autopilot.services import source_check as sc
from kdp_autopilot.services import quotations as quotes_svc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.claims_panel import _run, correction_form, source_fields

ALL = "All"


def _version(session, version_id: int) -> ManuscriptVersion:
    return session.get(ManuscriptVersion, version_id)


# --- citations ------------------------------------------------------------------------------------------------

def render_citations(ctx: AppContext, project_id: str, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = _version(session, version_id)
        chapters, _, _ = og.version_texts(session, version)
        clinical = claims_svc.is_clinical(session, project_id)
        problems = qcit.problems(chapters, clinical=clinical, verdicts=claims_svc.verdict_map(session, project_id))
        styles = qcit.style_summary(chapters)
        ids = {c.title: corr.chapter_id_for(session, version, c.title) for c in chapters}
        proposed = {r.finding_key for r in corr.project_corrections(session, project_id)
                    if r.finding_kind == "CITATION" and r.status != corr.REJECTED}
    st.caption("Citations checked against the reference list: author-year (APA, Harvard), institutional authors, "
               "numeric (Vancouver), footnotes and endnotes, links and DOIs, and SOURCE NEEDED markers. The app never "
               "opens a link or looks a reference up, and a reference list entry is never taken as proof that a "
               "source supports a claim.")
    if styles:
        st.caption("Reference styles found: " + ", ".join(f"{qcit.STYLE_LABELS[k]} {v}" for k, v in styles.items()))
    blocking = [p for p in problems if p.blocking]
    a, b = st.columns(2)
    a.metric("Block approval", len(blocking))
    b.metric("To repair", len(problems) - len(blocking))
    if not problems:
        st.success("No structural citation problems found. Still check that each source says what the text says.")
        return
    kinds = list(dict.fromkeys(p.kind for p in problems))
    f1, f2 = st.columns(2)
    kind = f1.selectbox("Problem", [ALL, *kinds], format_func=lambda k: qcit.KIND_LABELS.get(k, k),
                        key=f"cit_kind_{version_id}")
    chapter = f2.selectbox("Chapter", [ALL, *dict.fromkeys(p.chapter for p in problems)], key=f"cit_ch_{version_id}")
    for problem in problems:
        if (kind != ALL and problem.kind != kind) or (chapter != ALL and problem.chapter != chapter):
            continue
        with st.container(border=True):
            st.html(f'<div class="kdp-muted">{theme.esc(problem.chapter)}</div><div style="margin:0.3rem 0">'
                    f'{theme.pill(problem.label, "wait" if problem.blocking else "")}'
                    f'{" " + theme.pill("Correction proposed", "done") if problem.key in proposed else ""}</div>')
            st.markdown(f"> {theme.md(problem.passage)}")
            st.caption(theme.md(problem.detail))
            chapter_id = ids.get(problem.chapter)
            if chapter_id is not None and problem.key not in proposed:
                with st.expander("Repair this passage", icon=":material/build:"):
                    correction_form(ctx, version_id, chapter_id, problem.passage, "CITATION", problem.key,
                                    f"{problem.label}: {problem.detail[:200]}", f"cit_fix_{version_id}_{problem.key}",
                                    "Corrected passage (add the missing details from the source itself)")


# --- quotations -----------------------------------------------------------------------------------------------

def render_quotations(ctx: AppContext, project_id: str, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = _version(session, version_id)
        statuses = quotes_svc.quotations_for_version(session, version)
        ids = {s.quote.chapter: corr.chapter_id_for(session, version, s.quote.chapter) for s in statuses}
    st.caption("Every quoted passage, classified as dialogue, terminology, emphasis, a block quotation, an attributed "
               "quotation or a possibly external quotation. The class is a hint. Say what each quotation is; the "
               "app never declares copyright clearance, and a decision here never dismisses an Originality Guard "
               "finding.")
    problems = [s for s in statuses if s.problem]
    undecided = [s for s in statuses if s.undecided]
    a, b, c = st.columns(3)
    a.metric("Marked as a problem", len(problems))
    b.metric("Need a decision", len(undecided))
    c.metric("Quotations found", len(statuses))
    if not statuses:
        st.success("No quotations found in this version.")
        return
    f1, f2 = st.columns(2)
    show = f1.selectbox("Show", ["decide", "problem", "all"], key=f"quote_show_{version_id}",
                        format_func={"decide": "Need a decision", "problem": "Marked as a problem",
                                     "all": "All quotations"}.get)
    chapter = f2.selectbox("Chapter", [ALL, *dict.fromkeys(s.quote.chapter for s in statuses)],
                           key=f"quote_ch_{version_id}")
    chosen = [s for s in statuses if (show == "all" or (show == "decide" and s.undecided)
                                      or (show == "problem" and s.problem))
              and (chapter == ALL or s.quote.chapter == chapter)]
    if not chosen:
        st.info("Nothing to show with these filters.")
    open_shown = [s.quote.key for s in chosen if s.disposition is None and s.quote.needs_decision]
    if len(open_shown) > 1:
        with st.expander(f"Mark all {len(open_shown)} shown as my own wording", icon=":material/done_all:"):
            st.caption("For books whose quotes are your own text, such as activity prompts, page instructions or "
                       "speech you wrote. Read the list first: anything copied from another book, song, poem or "
                       "person needs its own decision instead. Use the Chapter filter to do one chapter at a time.")
            with st.form(f"quote_bulk_{version_id}"):
                sure = st.checkbox(f"I confirm all {len(open_shown)} quotations shown below are original wording "
                                   "written for this book (by me, or by the AI I used), not copied from anywhere.",
                                   key=f"quote_bulk_ok_{version_id}")
                if st.form_submit_button("Mark them as my own wording", type="primary"):
                    if not sure:
                        st.error("Tick the confirmation first.")
                    else:
                        _run(ctx, lambda s, keys=tuple(open_shown): quotes_svc.mark_own_wording(s, version_id, keys),
                             f"{len(open_shown)} quotation(s) marked as your own wording.")
    options = [d for d in quotes_svc.DISPOSITION_LABELS if d != quotes_svc.REOPENED]
    for status in chosen:
        q = status.quote
        with st.container(border=True):
            pills = [theme.pill(q.label, "wait" if q.needs_decision else ""), theme.pill(f"{q.words} words", "")]
            if q.long:
                pills.append(theme.pill("Long quotation", "wait"))
            if status.disposition:
                pills.append(theme.pill(quotes_svc.DISPOSITION_LABELS[status.disposition],
                                        "wait" if status.problem else "done"))
            st.html(f'<div class="kdp-muted">{theme.esc(q.chapter)}</div><div style="margin:0.3rem 0">'
                    f'{" ".join(pills)}</div>')
            st.markdown(f"> {theme.md(q.passage)}")
            st.caption("Why: " + theme.md(q.reason))
            if status.note:
                st.caption("Note: " + theme.md(status.note))
            with st.expander("Record what it is" if not status.disposition else "Change the decision",
                             icon=":material/format_quote:"):
                with st.form(f"quote_{version_id}_{q.key}"):
                    choice = st.radio("This quotation is", options, format_func=quotes_svc.DISPOSITION_LABELS.get,
                                      key=f"quote_d_{q.key}")
                    note = st.text_input("Note (attribution, licence or permission details where they apply)",
                                         max_chars=quotes_svc.MAX_NOTE, key=f"quote_n_{q.key}")
                    if st.form_submit_button("Save decision", type="primary"):
                        _run(ctx, lambda s, k=q.key, d=choice, n=note: quotes_svc.record_decision(s, version_id, k, d,
                                                                                         note=n),
                             "Quotation decision saved.")
                if status.disposition and st.button("Reopen", key=f"quote_reopen_{version_id}_{q.key}"):
                    _run(ctx, lambda s, k=q.key: quotes_svc.record_decision(s, version_id, k, quotes_svc.REOPENED),
                         "Quotation reopened.")
                chapter_id = ids.get(q.chapter)
                if chapter_id is not None and q.category != "BLOCK":
                    correction_form(ctx, version_id, chapter_id, q.passage, "QUOTATION", q.key,
                                    f"Quotation: {q.passage[:200]}", f"quote_fix_{version_id}_{q.key}",
                                    "Rewrite it in your own words, or add the attribution")


# --- corrections ----------------------------------------------------------------------------------------------

def render_corrections(ctx: AppContext, project_id: str, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = _version(session, version_id)
        titles = [entry["title"] for entry, _ in ms.version_chapters(session, version)]
        items = rep.findings(session, version)
        rows = corr.project_corrections(session, project_id)
        chapter_titles = {}
        for r in rows:
            chapter = session.get(Chapter, r.chapter_id)
            chapter_titles[r.chapter_id] = chapter.title if chapter else str(r.chapter_id)
        snapshot = [(r.id, r.chapter_id, r.status, r.finding_kind, r.finding_summary, r.original_text,
                     r.proposed_text, r.decision_note, r.applied_version_id) for r in rows]
        progress = corr.progress(rows)
        approved = version.locked_at is not None
    st.caption("Every finding, grouped by chapter. Propose a correction from a finding (the Claims, Citations and "
               "Quotations tabs have a 'Propose correction' form), then accept, edit or reject it here. Nothing is "
               "replaced automatically. Accepted corrections are applied together as new chapter revisions and a new "
               "manuscript version; " + ("this approved version and its content hash stay exactly as they are."
                                         if approved else "earlier versions stay exactly as they are."))
    a, b, c, d = st.columns(4)
    a.metric("Proposed", progress.proposed)
    b.metric("Accepted", progress.accepted)
    c.metric("Rejected", progress.rejected)
    d.metric("Applied", progress.applied)
    grouped = rep.by_chapter(titles, items)
    open_counts = {t: sum(1 for f in fs if not f.resolved and f.severity != "NOTE") for t, fs in grouped.items()}
    corr_counts: dict[str, int] = {}
    for _, chapter_id, status, *_ in snapshot:
        if status in (corr.PROPOSED, corr.ACCEPTED):
            corr_counts[chapter_titles[chapter_id]] = corr_counts.get(chapter_titles[chapter_id], 0) + 1
    chapter = st.selectbox("Chapter", list(grouped), key=f"corr_ch_{version_id}",
                           format_func=lambda t: f"{t} · {open_counts.get(t, 0)} open finding(s)"
                           + (f" · {corr_counts[t]} correction(s) to decide" if corr_counts.get(t) else ""))
    findings = grouped.get(chapter, [])
    with st.expander(f"Findings in this chapter ({len(findings)})", expanded=False, icon=":material/list:"):
        if not findings:
            st.caption("No findings in this chapter.")
        for f in findings:
            st.html(f'<div class="kdp-muted">{theme.esc(f.kind.title().replace("_", " "))} · {theme.esc(f.severity)}'
                    f' · {theme.esc(f.status)}</div>')
            st.markdown(f"> {theme.md(f.passage[:600])}")
            st.caption(theme.md(f.reason[:400]))
    chapter_rows = [r for r in snapshot if chapter_titles[r[1]] == chapter]
    if not chapter_rows:
        st.info("No corrections proposed for this chapter yet.")
    for cid, _chapter_id, status, kind, summary, original, proposed, note, _applied in chapter_rows:
        with st.container(border=True):
            tone = "done" if status in (corr.ACCEPTED, corr.APPLIED) else ("wait" if status == corr.PROPOSED else "")
            st.html(f'<div style="margin:0.2rem 0">{theme.pill(corr.STATUS_LABELS[status], tone)} '
                    f'{theme.pill(corr.KIND_LABELS[kind], "")}</div><div class="kdp-muted">#{cid} · '
                    f"{theme.esc(summary)}</div>")
            left, right = st.columns(2)
            left.markdown("**Original**")
            left.markdown(f"> {theme.md(original)}")
            right.markdown("**Proposed**")
            right.markdown(f"> {theme.md(proposed)}")
            if note:
                st.caption("Note: " + theme.md(note))
            if status != corr.PROPOSED:
                continue
            with st.form(f"corr_{cid}"):
                edited = st.text_area("Edit the proposed text", value=proposed, key=f"corr_text_{cid}", height=90)
                decision_note = st.text_input("Note (optional)", key=f"corr_note_{cid}", max_chars=1000)
                x, y, z = st.columns(3)
                if x.form_submit_button("Accept", type="primary"):
                    def accept(session, cid=cid, edited=edited, proposed=proposed, decision_note=decision_note):
                        if edited.strip() != proposed:
                            corr.edit(session, cid, edited)
                        corr.accept(session, cid, note=decision_note)
                    _run(ctx, accept, "Correction accepted. Apply accepted corrections to make a new version.")
                if y.form_submit_button("Save edit"):
                    _run(ctx, lambda s, cid=cid, edited=edited: corr.edit(s, cid, edited), "Proposed text updated.")
                if z.form_submit_button("Reject"):
                    _run(ctx, lambda s, cid=cid, n=decision_note: corr.reject(s, cid, note=n), "Correction rejected.")
    if progress.accepted:
        st.divider()
        with st.form(f"corr_apply_{project_id}"):
            st.markdown(f"**Apply {progress.accepted} accepted correction(s)**")
            st.caption("They go into new chapter revisions and a new manuscript version. Run the Originality Guard "
                       "and the quality checks on the new version, then approve it.")
            sure = st.checkbox("I have read every accepted correction", key=f"corr_sure_{project_id}")
            if st.form_submit_button("Apply as a new version", type="primary"):
                if not sure:
                    st.error("Tick the box to confirm you have read the accepted corrections.")
                else:
                    _run(ctx, lambda s: corr.apply_accepted(s, project_id), "Corrections applied as a new manuscript version. Choose it above to check it.")


# --- reference library ----------------------------------------------------------------------------------------

def render_library(ctx: AppContext) -> None:
    st.caption("Your reusable sources: guidelines, articles, books and pages you have read. Type every detail from "
               "the source itself; the app never fills in an author, date, DOI or page. A source can support "
               "several claims, but you confirm it for each claim separately.")
    with session_scope(ctx.session_factory) as session:
        online = sc.enabled(session)
        counts = sc.summary(session)
        checks = {sid: (row.outcome, row.http_status, row.detail, row.checked_at)
                  for sid, row in sc.latest_checks(session).items()}
    with st.expander("Online link and DOI checks (optional, off by default)", icon=":material/travel_explore:"):
        st.caption("When switched on, each source gets a button that checks its https address or DOI once, when you "
                   "press it. The result is recorded and shown as reachable, unreachable or not verified. " + sc.NOT_PROOF
                   + " A check never changes a source or a verdict, and Amazon addresses are never contacted.")
        wanted = st.toggle("Allow online checks when I press the button", value=online, key="lib_online")
        if wanted != online:
            _run(ctx, lambda s, w=wanted: sc.set_enabled(s, w),
                 "Online checks switched on." if wanted else "Online checks switched off.")
        st.caption(f"Newest results: {counts[sc.REACHABLE]} reachable · {counts[sc.UNREACHABLE]} unreachable · "
                   f"{counts[sc.UNVERIFIED]} not verified · {counts['NOT_CHECKED']} never checked")
    with st.expander("Add a source", icon=":material/library_add:"):
        with st.form("lib_add"):
            fields = source_fields("lib_new")
            checked_on = st.date_input("Date you last checked it", value=None, max_value=date.today(),
                                       key="lib_new_checked", format="YYYY-MM-DD")
            fields["notes"] = st.text_input("Notes (optional)", key="lib_new_notes", max_chars=2000)
            if st.form_submit_button("Add to the library", type="primary"):
                _run(ctx, lambda s: ev.add_source(s, **fields, last_checked_on=checked_on), "Source added.")
    query = st.text_input("Search the library", key="lib_q")
    retired = st.toggle("Show retired sources", key="lib_retired")
    with session_scope(ctx.session_factory) as session:
        sources = ev.list_sources(session, query=query, include_retired=retired)
        data = [(s, ev.format_citation(s), ev.source_problems(s), ev.claims_supported(session, s.id))
                for s in sources]
        for s, *_ in data:
            session.expunge(s)
    if not data:
        st.info("No sources yet." if not query else "No source matches the search.")
    for source, citation, problems, supported in data:
        with st.container(border=True):
            st.markdown(theme.md(citation))
            checked = sum(1 for *_, status in supported if status == ev.CHECKED)
            st.caption(f"{ev.SOURCE_TYPE_LABELS[source.source_type]} · last checked "
                       f"{source.last_checked_on.isoformat() if source.last_checked_on else 'never'} · supports "
                       f"{checked} claim(s) checked, {len(supported) - checked} supplied"
                       + (" · retired" if source.retired else ""))
            if source.passage:
                st.caption("Passage: " + theme.md(source.passage[:400]))
            for problem in problems:
                st.caption("Missing: " + problem)
            if source.id in checks:
                outcome, status, detail, when = checks[source.id]
                st.caption(f"Online check {when:%Y-%m-%d %H:%M}: {sc.OUTCOME_LABELS[outcome]} · " + theme.md(detail))
            if online and source.locator and st.button("Check link or DOI now", key=f"lib_check_{source.id}",
                                                       icon=":material/travel_explore:"):
                _run(ctx, lambda s, sid=source.id: sc.run_check(s, sid), "Check recorded.")
            with st.expander("Correct or retire", icon=":material/edit:"):
                with st.form(f"lib_edit_{source.id}"):
                    fields = source_fields(f"lib_{source.id}", source)
                    checked_on = st.date_input("Date you last checked it", value=source.last_checked_on,
                                               max_value=date.today(), key=f"lib_{source.id}_checked",
                                               format="YYYY-MM-DD")
                    fields["notes"] = st.text_input("Notes", value=source.notes or "", key=f"lib_{source.id}_notes",
                                                    max_chars=2000)
                    if st.form_submit_button("Save correction"):
                        _run(ctx, lambda s, sid=source.id, f=fields, c=checked_on:
                             ev.update_source(s, sid, **f, last_checked_on=c), "Source corrected.")
                label = "Restore" if source.retired else "Retire (keep it, stop offering it)"
                if st.button(label, key=f"lib_retire_{source.id}"):
                    _run(ctx, lambda s, sid=source.id, r=not source.retired: ev.set_retired(s, sid, r),
                         "Source restored." if source.retired else "Source retired.")


# --- reports --------------------------------------------------------------------------------------------------

def render_exports(ctx: AppContext, version_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        version = _version(session, version_id)
        label = rep.version_label(version)
        items = rep.findings(session, version)
        csv_bytes = rep.findings_csv(version, items)
        reports = {key: rep.report_markdown(session, version, key, items) for key in rep.REPORTS}
        number = version.version_no
    st.caption(f"Reports for {label}. Each names this version and its content hash. Run the quality checks again "
               "after applying corrections, and download fresh reports for the new version.")
    st.download_button("All findings (CSV)", csv_bytes, file_name=f"findings-v{number}.csv", mime="text/csv",
                       key=f"exp_csv_{version_id}", icon=":material/table:")
    for key, title in rep.REPORTS.items():
        st.download_button(title, reports[key].encode("utf-8"), file_name=f"{key}-v{number}.md",
                           mime="text/markdown", key=f"exp_{key}_{version_id}", icon=":material/description:")
