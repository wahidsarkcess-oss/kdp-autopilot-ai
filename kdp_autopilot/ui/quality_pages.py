"""Phase 4 pages: Originality Guard and Quality Control.

UI only. Every control calls a service in ``kdp_autopilot.services``.
"""

from __future__ import annotations

import json
import re

import streamlit as st

from kdp_autopilot.ai.base import ProviderUnavailable
from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider
from kdp_autopilot.db.models import ManuscriptVersion, Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    plain_status,
    AI_DISCLOSURE_LABELS,
    COMPARISON_RIGHTS_LABELS,
    RIGHTS_BASIS_LABELS,
    AIDisclosure,
    CheckStatus,
    ComparisonRights,
    FindingResolution,
    FindingSeverity,
    QualityCategory,
    RightsBasis,
)
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.research_pages import _flash, _show_flash
from kdp_autopilot.ui import theme
from kdp_autopilot.ui import fix_state
from kdp_autopilot.ui import open_items
from kdp_autopilot.ui import qc_workspace as qcw
from kdp_autopilot.ui.claims_panel import render_claims

LEGAL_NOTE = (
    "These checks look for risks. They are not legal advice, and a clean result does not prove the book is free "
    "of copyright or trademark problems. Human review is required."
)
SEVERITY_BADGE = {
    FindingSeverity.SERIOUS: ":red-badge[SERIOUS]",
    FindingSeverity.HIGH: ":orange-badge[HIGH]",
    FindingSeverity.MEDIUM: ":orange-badge[MEDIUM]",
    FindingSeverity.LOW: ":gray-badge[LOW]",
}


# --- shared helpers -------------------------------------------------------------------

def _project_with_versions(ctx: AppContext, key: str) -> str | None:
    with session_scope(ctx.session_factory) as session:
        options = [(p.id, f"{p.working_title} · {plain_status(p.status)}") for p in bf.list_projects(session)
                   if p.manuscript and p.manuscript.versions]
    if not options:
        return None
    names = dict(options)
    open_items.take_next(key, names)  # a button on another page chose this book
    return st.selectbox("Book project", [pid for pid, _ in options], key=key, format_func=names.get)


def _version_picker(ctx: AppContext, project_id: str, key: str, *, next_key: str | None = None) -> int:
    with session_scope(ctx.session_factory) as session:
        versions = sorted(bf.get_project(session, project_id).manuscript.versions,
                          key=lambda v: v.version_no, reverse=True)
        labels = {v.id: f"Version {v.version_no}{' (approved)' if v.locked_at else ''} · {v.word_count:,} words"
                  for v in versions}
    wanted = st.session_state.pop(next_key, None) if next_key else None
    if wanted in labels:  # a tool just saved a new version: show it
        st.session_state[key] = wanted
    open_items.take_next(key, labels)  # a button on another page chose this version
    return st.selectbox("Manuscript version", list(labels), key=key, format_func=labels.get)


def _embedder(ctx: AppContext):
    with session_scope(ctx.session_factory) as session:
        options = og.load_embedding_options(session)
    if not options.enabled:
        return None
    try:
        provider = OllamaProvider(ctx.settings.ollama_base_url, OllamaOptions(model=options.model, timeout_seconds=300))
    except ProviderUnavailable as exc:
        st.warning(f"The local embedding check is skipped: {exc}")
        return None
    return provider.embed


# --- Originality Guard ----------------------------------------------------------------------

def render_originality_guard(ctx: AppContext) -> None:
    st.title("Originality Guard")
    _show_flash()
    st.caption(LEGAL_NOTE)
    review_tab, library_tab, settings_tab = st.tabs(["Review", "Comparison library", "Settings"])
    with review_tab:
        _originality_review(ctx)
    with library_tab:
        _comparison_library(ctx)
    with settings_tab:
        _originality_settings(ctx)


def _originality_review(ctx: AppContext) -> None:
    project_id = _project_with_versions(ctx, "og_project")
    if project_id is None:
        st.info("No book has a saved manuscript version yet. Save a version in the Manuscript Editor first.")
        theme.link("create-book", "Easier: Create a book takes you there step by step", icon=":material/auto_stories:")
        return
    version_id = _version_picker(ctx, project_id, "og_version")
    if st.button("Run originality review", type="primary", key="og_run"):
        embedder = _embedder(ctx)
        with st.spinner("Comparing the text…"):
            with session_scope(ctx.session_factory) as session:
                report = og.run_review(session, version_id, embedder=embedder)
                status, serious = report.overall_status, len(og.open_findings(report, blocking=True))
        _flash(f"Originality review finished: {status.value}, {serious} serious finding(s).")
    with session_scope(ctx.session_factory) as session:
        report = og.latest_report(session, version_id)
        if report is None:
            st.info("This version has not been reviewed yet.")
            return
        report_id, overall, created = report.id, report.overall_status, report.created_at
        reviewed_at, review_note = report.reviewed_at, report.review_note
        counts = og.finding_counts(report)
        checks = og.report_checks(report)
        settings = json.loads(report.settings_json)
        findings = [(f.id, f.check_key.value, f.severity, f.confidence.value, f.location, f.message,
                     json.loads(f.evidence_json), f.resolution, f.resolution_note) for f in report.findings]
    st.markdown(f"#### Report {report_id} {STATUS_BADGE[overall]}")
    st.caption(f"Run {created:%Y-%m-%d %H:%M} UTC against {settings.get('comparison_texts', 0)} comparison text(s), "
               f"{settings.get('other_books', 0)} other book(s) and {settings.get('competitor_titles', 0)} "
               "competitor title(s).")
    cols = st.columns(4)
    cols[0].metric("Open serious", counts["open_serious"])
    cols[1].metric("Open warnings", counts["open_other"])
    cols[2].metric("Dismissed", counts["dismissed"])
    cols[3].metric("Reviewed", "Yes" if reviewed_at else "No")
    if counts["open_serious"]:
        st.error("Serious findings block publishing approval until you change the text and review the new "
                 "version, or record why each one is not a problem.")
    for check in checks:
        optional = " (optional)" if check.get("optional") else ""
        st.markdown(f"{STATUS_BADGE[CheckStatus(check['status'])]} **{check['label']}**{optional}: {check['detail']}")
    st.markdown("##### Findings")
    if not findings:
        st.caption("No findings.")
    for fid, check_key, severity, confidence, location, message, evidence, resolution, note in findings:
        state = "" if resolution == FindingResolution.OPEN else " · dismissed"
        with st.expander(f"{severity.value} · {check_key.replace('_', ' ').lower()} · {location or 'book'}{state}"):
            st.markdown(f"{SEVERITY_BADGE[severity]} {message}")
            st.caption(f"Confidence: {confidence.lower()}")
            st.json(evidence, expanded=False)
            if resolution == FindingResolution.OPEN:
                with st.form(f"dismiss_{fid}"):
                    reason = st.text_area("Why this is not a problem", key=f"dismiss_note_{fid}",
                                          help="Recorded in the audit log, for example: this is my own earlier text.")
                    if st.form_submit_button("Dismiss finding"):
                        try:
                            with session_scope(ctx.session_factory) as session:
                                og.dismiss_finding(session, fid, reason)
                        except og.OriginalityError as exc:
                            st.error(str(exc))
                        else:
                            _flash("Finding dismissed and recorded.")
            else:
                st.caption(f"Dismissed: {note}")
    st.markdown("##### Your review")
    if reviewed_at:
        st.success(f"Reviewed {reviewed_at:%Y-%m-%d %H:%M} UTC." + (f" Note: {review_note}" if review_note else ""))
    else:
        with st.form("og_review"):
            note = st.text_area("Review note (optional)", key="og_review_note")
            if st.form_submit_button("Mark report reviewed"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        og.mark_reviewed(session, report_id, note=note)
                except og.OriginalityError as exc:
                    st.error(str(exc))
                else:
                    _flash("Originality report marked as reviewed.")


def _comparison_library(ctx: AppContext) -> None:
    st.caption("Add only text you may keep: your own writing, public-domain works, licensed text or short excerpts. "
               "Never paste competitor book interiors or reviews.")
    with st.form("og_add_comparison", clear_on_submit=True):
        title = st.text_input("Title", key="og_cmp_title")
        author = st.text_input("Author (optional)", key="og_cmp_author")
        rights = st.selectbox("Why you may keep this text", list(ComparisonRights), key="og_cmp_rights",
                              format_func=COMPARISON_RIGHTS_LABELS.get)
        source = st.text_input("Source note (optional)", key="og_cmp_source")
        text = st.text_area("Text", height=160, key="og_cmp_text")
        upload = st.file_uploader("Or upload a .txt or .md file", type=["txt", "md"],
            key="og_cmp_upload", max_upload_size=25)
        if st.form_submit_button("Add to library"):
            try:
                with session_scope(ctx.session_factory) as session:
                    if upload is not None:
                        og.add_comparison_upload(session, upload.name, upload.getvalue(), title=title or None,
                                                 rights=rights, author=author, source_note=source)
                    else:
                        og.add_comparison_document(session, title=title, text=text, rights=rights, author=author,
                                                   source_note=source)
            except og.OriginalityError as exc:
                st.error(str(exc))
            else:
                _flash("Added to the comparison library.")
    with session_scope(ctx.session_factory) as session:
        docs = [(d.id, d.title, d.author, d.rights_basis, d.word_count) for d in og.list_comparison_documents(session)]
    if not docs:
        st.info("The comparison library is empty, so phrase matching cannot run until you add text or write a "
                "second book.")
    for doc_id, title, author, rights, count in docs:
        cols = st.columns([5, 1])
        cols[0].markdown(f"**{title}**{' · ' + author if author else ''} · {COMPARISON_RIGHTS_LABELS[rights]} · "
                         f"{count:,} words")
        if cols[1].button("Delete", key=f"og_del_{doc_id}"):
            with session_scope(ctx.session_factory) as session:
                og.delete_comparison_document(session, doc_id)
            _flash("Removed from the comparison library.")


def _originality_settings(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        watch = og.load_watchlist(session)
        emb = og.load_embedding_options(session)
    with st.form("og_watchlist"):
        st.caption("Brand names, product names or characters to watch for, one per line. A built-in list of "
                   "well-known names is always checked too; neither list is complete.")
        raw = st.text_area("Trademark watch list", value="\n".join(watch), key="og_watch")
        if st.form_submit_button("Save watch list"):
            try:
                with session_scope(ctx.session_factory) as session:
                    terms = og.save_watchlist(session, raw)
            except og.OriginalityError as exc:
                st.error(str(exc))
            else:
                _flash(f"Watch list saved ({len(terms)} terms).")
    if ctx.settings.cloud_mode:
        return  # the comparison below needs a model on the owner's own computer
    with st.form("og_embeddings"):
        st.caption("Optional: compare meaning with a local Ollama embedding model. Off by default; no cost.")
        enabled = st.checkbox("Use local embeddings", value=emb.enabled, key="og_emb_on")
        model = st.text_input("Ollama embedding model", value=emb.model, key="og_emb_model",
                              placeholder="nomic-embed-text")
        if st.form_submit_button("Save embedding setting"):
            try:
                with session_scope(ctx.session_factory) as session:
                    og.save_embedding_options(session, og.EmbeddingOptions(enabled=enabled, model=model))
            except (og.OriginalityError, ValueError) as exc:
                st.error(str(exc).splitlines()[0])
            else:
                _flash("Embedding setting saved.")


# --- Quality Control -------------------------------------------------------------------------

def render_quality_control(ctx: AppContext) -> None:
    st.title("Quality Control")
    _show_flash()
    st.caption("Every check reports PASS, WARNING, FAIL or NOT EVALUABLE. A check that cannot run never counts as "
               "a pass. " + LEGAL_NOTE)
    project_id = _project_with_versions(ctx, "qc_project")
    if project_id is None:
        st.info("No book has a saved manuscript version yet. Save a version in the Manuscript Editor first.")
        theme.link("create-book", "Easier: Create a book takes you there step by step", icon=":material/auto_stories:")
        _allowlist(ctx)
        return
    _readiness(ctx, project_id)
    version_id = _version_picker(ctx, project_id, "qc_version", next_key=fix_state.NEXT_VERSION_KEY)
    (report_tab, claims_tab, declaration_tab, citations_tab, quotes_tab, corrections_tab, library_tab,
     reports_tab, fix_tab) = st.tabs(["Report", "Claims to verify", "Rights and AI declaration", "Citations",
                                      "Quotations", "Corrections", "Reference library", "Exports",
                                      "Fix and proofread"])
    with report_tab:
        _quality_report(ctx, version_id)
    with claims_tab:
        render_claims(ctx, project_id, version_id)
    with fix_tab:
        from kdp_autopilot.ui.fix_tools import render_fix_tab

        render_fix_tab(ctx, project_id, version_id)
    with declaration_tab:
        _declaration(ctx, project_id)
    with citations_tab:
        qcw.render_citations(ctx, project_id, version_id)
    with quotes_tab:
        qcw.render_quotations(ctx, project_id, version_id)
    with corrections_tab:
        qcw.render_corrections(ctx, project_id, version_id)
    with library_tab:
        qcw.render_library(ctx)
    with reports_tab:
        qcw.render_exports(ctx, version_id)
    _allowlist(ctx)


def _readiness(ctx: AppContext, project_id: str) -> None:
    with session_scope(ctx.session_factory) as session:
        gate = qc.readiness(session, project_id)
        status = session.get(Project, project_id).status
        reasons = list(gate.reasons)
        version_id = gate.version.id if gate.version is not None else None
    st.markdown(f"**Project status:** {plain_status(status)}")
    if gate.ready:
        st.success("Ready for publishing approval. Approve it on the Publishing Manager page.")
        open_items.open_button("publishing-manager", "Approve it in Publishing Manager", kind=open_items.WRITTEN,
                               book_id=project_id, key="qc_to_pm", primary=True)
    else:
        with st.expander(f"Not ready for publishing approval ({theme.plural(len(reasons), 'open item')})",
                         expanded=False):
            open_items.render(reasons, kind=open_items.WRITTEN, book_id=project_id, key="qc_fix",
                              version_id=version_id, here="quality-control")


_PLACEHOLDER_IN = re.compile(r"Placeholder text in '(.+?)': ")


def fix_hint(check: dict) -> str | None:
    """Where to fix what a check found, for the checks a tool on this page can fix."""
    if check["status"] not in (CheckStatus.WARNING.value, CheckStatus.FAIL.value):
        return None  # passed, or could not run: nothing for a tool to fix
    if check["key"] in ("grammar", "spelling"):
        return "Fix it: Fix and proofread tab, Proofread spelling and grammar."
    if check["key"] == "consistency" and any("much shorter" in e for e in check["evidence"]):
        return "Make the short chapter longer: Fix and proofread tab, Make a chapter longer."
    if check["key"] == "quotations_reviewed":
        return "Decide them in the Quotations tab; your own wording can be marked all at once."
    if check["key"] == "content_policy" and (where := [m.group(1) for e in check["evidence"]
                                                       if (m := _PLACEHOLDER_IN.match(e))]):
        return (f"Delete the placeholder in the Manuscript Editor (Chapters tab): {', '.join(map(theme.md, where))}. "
                "An ISBN, year or publisher goes on the copyright page instead: Cover Studio, Extra copyright page "
                "lines.")
    return None


def _names(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def badge_note(checks: list[dict], category: str, *, reviewed: bool) -> str | None:
    """Why a category reads NOT EVALUABLE: the checks in it the app could not run, and what they need.

    Accuracy can never be checked by an app, so Content reads NOT EVALUABLE on every book. Naming it, and
    saying that the owner's review covers it, keeps the badge from being taken for a fault to fix.
    """
    unrun = [c for c in checks if c["category"] == category and c["status"] == CheckStatus.NOT_EVALUABLE.value]
    yours = [c["name"] for c in unrun if not c.get("blocks_approval")]
    blocked = [c["name"] for c in unrun if c.get("blocks_approval")]
    notes = []
    if yours:
        them = "it" if len(yours) == 1 else "them"
        notes.append(f"{_names(yours)}: the app can't check {them}, so your review covers {them}." if reviewed else
                     f"{_names(yours)}: the app can't check {them}. Check {them} yourself, then confirm in Your "
                     f"review below; that covers {them}.")
    if blocked:
        notes.append(f"{_names(blocked)}: could not run, and this blocks approval.")
    return " ".join(notes) or None


def _quality_report(ctx: AppContext, version_id: int) -> None:
    if st.button("Run quality checks", type="primary", key="qc_run"):
        with st.spinner("Checking…"):
            with session_scope(ctx.session_factory) as session:
                report = qc.run_review(session, version_id, files_root=ctx.settings.resolved_data_dir)
                count = len(qc.blockers(report))
        _flash("Quality checks finished. " + (f"{theme.plural(count, 'item')} {'blocks' if count == 1 else 'block'} "
                                              "approval." if count else
                                              "Nothing blocks approval: your review below is the last step."))
    with session_scope(ctx.session_factory) as session:
        report = qc.latest_report(session, version_id)
        if report is None:
            st.info("This version has not been checked yet. Run the Originality Guard first so its results are "
                    "included.")
            return
        report_id, created = report.id, report.created_at
        statuses = (report.overall_status, report.content_status, report.formatting_status, report.compliance_status)
        reviewed_at, review_note = report.reviewed_at, report.review_note
        checks, blocking, owner = qc.report_checks(report), qc.blockers(report), qc.owner_items(report)
        stale = qc.stale_reasons(session, report)
        bundle = qc.report_bundle(session, version_id)
        version_no = session.get(ManuscriptVersion, version_id).version_no
    st.markdown(f"#### Report {report_id} {STATUS_BADGE[statuses[0]]}")
    st.caption(f"Run {created:%Y-%m-%d %H:%M} UTC.")
    cols = st.columns(3)
    for col, category, status in zip(cols, QualityCategory, statuses[1:], strict=True):
        col.markdown(f"**{category.value.title()}**  \n{STATUS_BADGE[status]}")
        if note := badge_note(checks, category.value, reviewed=reviewed_at is not None):
            col.caption(note)
    for reason in stale:
        st.warning(f"Out of date: {reason} Run the quality checks again.")
    if blocking:
        n = len(blocking)
        st.markdown(f"**{theme.plural(n, 'item')} {'blocks' if n == 1 else 'block'} publishing approval**")
        for check in blocking:
            st.markdown(f"- {STATUS_BADGE[CheckStatus(check['status'])]} {check['name']}")
    elif not stale:
        st.success("Nothing in this report blocks approval." +
                   ("" if reviewed_at else " Last step here: Your review, at the bottom of this tab."))
    tabs = st.tabs([c.value.title() for c in QualityCategory])
    for tab, category in zip(tabs, QualityCategory, strict=True):
        with tab:
            for check in [c for c in checks if c["category"] == category.value]:
                st.markdown(f"{STATUS_BADGE[CheckStatus(check['status'])]} **{check['name']}**: {check['detail']}")
                if check["evidence"]:
                    with st.expander("Details"):
                        for item in check["evidence"]:
                            st.markdown(f"- {item}")
                if hint := fix_hint(check):
                    st.caption(f":material/build: {hint}")
    st.markdown("##### Your review")
    if reviewed_at:
        st.success(f"Reviewed {reviewed_at:%Y-%m-%d %H:%M} UTC." + (f" Note: {review_note}" if review_note else ""))
    else:
        if owner:
            st.caption("Check these yourself before you confirm: " + ", ".join(c["name"] for c in owner) + ".")
        with st.form("qc_review"):
            confirmed = st.checkbox("I read this report and checked the facts, citations and items listed above.",
                                    key="qc_confirm")
            note = st.text_area("Review note (optional)", key="qc_review_note")
            if st.form_submit_button("Mark report reviewed"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        qc.mark_reviewed(session, report_id, confirmed=confirmed, note=note)
                except qc.QualityError as exc:
                    st.error(str(exc))
                else:
                    _flash("Quality report marked as reviewed.")
    markdown = qc.bundle_markdown(bundle)
    cols = st.columns(3)
    cols[0].download_button("Download report (Markdown)", markdown,
                            file_name=f"quality-report-v{version_no}.md", mime="text/markdown", key="qc_dl_md")
    cols[1].download_button("Download report (JSON)", json.dumps(bundle, indent=2),
                            file_name=f"quality-report-v{version_no}.json", mime="application/json", key="qc_dl_json")
    cols[2].download_button("Download report (PDF)",
                            render_report_pdf(markdown, title=f"Quality report, manuscript version {version_no}"),
                            file_name=f"quality-report-v{version_no}.pdf", mime="application/pdf", key="qc_dl_pdf")


def _declaration(ctx: AppContext, project_id: str) -> None:
    with session_scope(ctx.session_factory) as session:
        current = qc.latest_declaration(session, project_id)
        values = None if current is None else (current.rights_basis, current.ai_text, current.ai_images,
                                               current.ai_translation, current.declared_at)
    st.caption("Your own statement about rights and AI use. KDP asks the same questions when you publish. "
               "Each save is kept; the newest applies.")
    if values:
        st.markdown(f"Current: {RIGHTS_BASIS_LABELS[values[0]]}; text {AI_DISCLOSURE_LABELS[values[1]]}, images "
                    f"{AI_DISCLOSURE_LABELS[values[2]]}, translation {AI_DISCLOSURE_LABELS[values[3]]} "
                    f"(saved {values[4]:%Y-%m-%d %H:%M} UTC).")
    rights_opts, ai_opts = list(RightsBasis), list(AIDisclosure)

    def index(options, value, default):
        return options.index(value) if value is not None else options.index(default)

    with st.form("qc_declaration"):
        rights = st.selectbox("Rights", rights_opts, key="qc_rights", format_func=RIGHTS_BASIS_LABELS.get,
                              index=index(rights_opts, values and values[0], RightsBasis.NOT_CONFIRMED))
        ai_text = st.selectbox("AI and the text", ai_opts, key="qc_ai_text", format_func=AI_DISCLOSURE_LABELS.get,
                               index=index(ai_opts, values and values[1], AIDisclosure.AI_GENERATED))
        ai_images = st.selectbox("AI and the images", ai_opts, key="qc_ai_images",
                                 format_func=AI_DISCLOSURE_LABELS.get,
                                 index=index(ai_opts, values and values[2], AIDisclosure.NONE))
        ai_translation = st.selectbox("AI and translation", ai_opts, key="qc_ai_translation",
                                      format_func=AI_DISCLOSURE_LABELS.get,
                                      index=index(ai_opts, values and values[3], AIDisclosure.NONE))
        notes = st.text_area("Notes (optional)", key="qc_decl_notes")
        if st.form_submit_button("Save declaration"):
            try:
                with session_scope(ctx.session_factory) as session:
                    qc.record_declaration(session, project_id, rights_basis=rights, ai_text=ai_text,
                                          ai_images=ai_images, ai_translation=ai_translation, notes=notes)
            except qc.QualityError as exc:
                st.error(str(exc))
            else:
                _flash("Declaration saved. Run the quality checks again to use it.")


def _allowlist(ctx: AppContext) -> None:
    with st.expander("Spelling list"):
        with session_scope(ctx.session_factory) as session:
            words = qc.load_spelling_allowlist(session)
        with st.form("qc_allowlist"):
            raw = st.text_area("Words the spelling check should accept, one per line", value="\n".join(words),
                               key="qc_allow")
            if st.form_submit_button("Save spelling list"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        saved = qc.save_spelling_allowlist(session, raw)
                except qc.QualityError as exc:
                    st.error(str(exc))
                else:
                    _flash(f"Spelling list saved ({len(saved)} words).")
