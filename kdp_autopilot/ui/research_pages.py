"""Phase 2 pages: Market Scanner, Opportunities and Research Library.

UI only. Every control calls a service in ``kdp_autopilot.services``.
"""

from __future__ import annotations

import hashlib
from datetime import date, datetime, time, timezone

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    SCORE_FACTOR_LABELS,
    BookFormat,
    Recommendation,
    ScoreFactor,
    ScoreStatus,
    SourceType,
)
from kdp_autopilot.files import UploadError
from kdp_autopilot.research.csv_import import COLUMN_ALIASES, CsvImportError, parse_competitor_csv
from kdp_autopilot.production.report_pdf import render_report_pdf
from kdp_autopilot.research.reports import (
    render_competitors_csv,
    render_json,
    render_markdown,
    report_filename,
)
from kdp_autopilot.research.schemas import (
    DEFAULT_WEIGHTS,
    CompetitorInput,
    EvidenceInput,
    PublicSourceInput,
    ScoringWeights,
)
from kdp_autopilot.research.scoring import DISCLAIMER, OpportunityResult
from kdp_autopilot.services import opportunities, research
from kdp_autopilot.services.bootstrap import AppContext

FORMAT_OPTIONS = [None] + list(BookFormat)
REC_TEXT = {
    Recommendation.PURSUE: ":green-badge[PURSUE]",
    Recommendation.INVESTIGATE_FURTHER: ":orange-badge[INVESTIGATE FURTHER]",
    Recommendation.NOT_RECOMMENDED: ":red-badge[NOT RECOMMENDED]",
    Recommendation.GATHER_MORE_DATA: ":gray-badge[GATHER MORE DATA]",
}
COMPLIANCE_NOTE = (
    "Research comes only from links you paste, your own entries and CSV files you upload. "
    "The app never visits Amazon, and it stores book metadata only: no reviews, descriptions or book content."
)


def _flash(message: str) -> None:
    """Show a success message after the page reloads."""
    st.session_state["research_flash"] = message
    st.rerun()


def _show_flash() -> None:
    message = st.session_state.pop("research_flash", None)
    if message:
        st.success(message)


def _validation_message(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors():
        loc = ".".join(str(x) for x in err["loc"])
        msg = err["msg"].removeprefix("Value error, ")
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts)


def _as_datetime(value: date | None) -> datetime | None:
    if value is None:
        return None
    if value == datetime.now(timezone.utc).date():
        return datetime.now(timezone.utc)
    return datetime.combine(value, time(12, 0), tzinfo=timezone.utc)


def _money(cents: int | None) -> str | None:
    return None if cents is None else f"${cents / 100:.2f}"


def _niche_picker(ctx: AppContext, key: str, *, allow_all: bool = False) -> int | None:
    """Select a niche. Returns its id, or None for 'All' / no niches."""
    with session_scope(ctx.session_factory) as session:
        niches = [(n.id, n.name) for n in research.list_niches(session)]
    if not niches:
        return None
    options: list[int | None] = ([None] if allow_all else []) + [nid for nid, _ in niches]
    names = dict(niches)
    return st.selectbox(
        "Niche", options, key=key, format_func=lambda nid: "All niches" if nid is None else names[nid]
    )


def _create_niche_form(ctx: AppContext, *, expanded: bool) -> None:
    with st.expander("Create a niche", expanded=expanded, icon=":material/add:"):
        with st.form("create_niche", clear_on_submit=True):
            name = st.text_input("Niche name", max_chars=200, placeholder="e.g. NCLEX practice workbooks")
            description = st.text_area("Description (optional)", max_chars=2000)
            if st.form_submit_button("Create niche", type="primary"):
                try:
                    with session_scope(ctx.session_factory) as session:
                        niche = research.create_niche(session, name, description)
                        created = niche.name
                except research.ResearchError as exc:
                    st.error(str(exc))
                else:
                    _flash(f"Created niche '{created}'.")


# --- Market Scanner -------------------------------------------------------------------

def render_market_scanner(ctx: AppContext) -> None:
    st.title("Market Scanner")
    _show_flash()
    st.caption(COMPLIANCE_NOTE)
    with session_scope(ctx.session_factory) as session:
        has_niches = bool(research.list_niches(session))
    _create_niche_form(ctx, expanded=not has_niches)
    if not has_niches:
        st.info("Create a niche first. Competitors are always recorded against a niche.")
        return
    niche_id = _niche_picker(ctx, "scanner_niche")
    add_tab, csv_tab, list_tab = st.tabs(["Add a book", "Import CSV", "Competitors"])
    with add_tab:
        _add_competitor_form(ctx, niche_id)
    with csv_tab:
        _csv_import(ctx, niche_id)
    with list_tab:
        _competitor_list(ctx, niche_id)


def _add_competitor_form(ctx: AppContext, niche_id: int) -> None:
    st.markdown(
        "Paste the book's Amazon.com link (it is only read for the book ID, never opened), "
        "then type in what you see on the page. Leave anything you did not check empty."
    )
    with st.form("add_competitor", clear_on_submit=True):
        url = st.text_input("Amazon.com book link (optional)", max_chars=2000)
        title = st.text_input("Title *", max_chars=500)
        c1, c2 = st.columns(2)
        author = c1.text_input("Author", max_chars=300)
        book_format = c2.selectbox("Format", FORMAT_OPTIONS, format_func=lambda f: "Unknown" if f is None else f.value.title())
        category = st.text_input("Category", max_chars=300)
        c3, c4, c5 = st.columns(3)
        price = c3.number_input("Price (USD)", min_value=0.0, max_value=1000.0, value=None, step=0.01, format="%.2f")
        rating = c4.number_input("Rating (0-5)", min_value=0.0, max_value=5.0, value=None, step=0.1, format="%.1f")
        reviews = c5.number_input("Number of ratings/reviews", min_value=0, value=None, step=1)
        c6, c7, c8 = st.columns(3)
        bsr = c6.number_input("Best Sellers Rank", min_value=1, value=None, step=1)
        pages = c7.number_input("Pages", min_value=1, max_value=5000, value=None, step=1)
        published = c8.date_input("Publication date", value=None, min_value=date(1900, 1, 1))
        captured = st.date_input("Date you checked the page", value="today", max_value="today")
        notes = st.text_area("Your notes (optional, no copied reviews or book text)", max_chars=2000)
        submitted = st.form_submit_button("Save book", type="primary")
    if not submitted:
        return
    try:
        item = CompetitorInput(
            title=title, author=author, book_format=book_format, category=category,
            price_usd=None if price is None else f"{price:.2f}", rating=rating, review_count=reviews,
            best_sellers_rank=bsr, page_count=pages, publication_date=published, amazon_url=url,
            captured_at=_as_datetime(captured), notes=notes,
        )
    except ValidationError as exc:
        st.error(f"Not saved. {_validation_message(exc)}")
        return
    with session_scope(ctx.session_factory) as session:
        result = research.save_competitor(session, niche_id, item)
        name = result.competitor.title
    if result.created:
        st.success(f"Saved '{name}'.")
    elif result.became_latest:
        st.success(f"'{name}' was already recorded (same ASIN). Saved this as its newest observation.")
    else:
        st.success(f"'{name}' has newer data already. Saved this as an older observation in its history.")


def _csv_template() -> str:
    return (
        "title,author,format,category,price,rating,reviews,bsr,pages,publication_date,url,captured_at,notes\n"
        "Example Book Title,Example Author,paperback,Medical Education,14.99,4.4,215,48210,180,2024-05-01,,"
        f"{datetime.now(timezone.utc).date().isoformat()},Replace this row with your own research\n"
    )


def _csv_import(ctx: AppContext, niche_id: int) -> None:
    with st.expander("Accepted columns"):
        st.markdown(
            "\n".join(f"- **{field}**: {', '.join(aliases)}" for field, aliases in COLUMN_ALIASES.items())
            + "\n\nOnly **title** is required. Columns with review text, descriptions or book content are refused. "
            "A row with the same ASIN as a recorded book is saved as a new observation of that book."
        )
        st.download_button("Download a CSV template", _csv_template(), file_name="competitor-template.csv",
                           mime="text/csv", icon=":material/download:")
    upload = st.file_uploader("CSV file (UTF-8, up to 2 MB)", type=["csv"], key=f"csv_{niche_id}")
    if upload is None:
        return
    data = upload.getvalue()
    try:
        preview = parse_competitor_csv(upload.name, data)
    except (UploadError, CsvImportError) as exc:
        st.error(f"File refused. {exc}")
        return
    st.markdown(
        f"**{preview.filename}**: {preview.total_rows} rows, **{len(preview.valid_rows)} valid**, "
        f"{len(preview.errors)} with errors."
    )
    for warning in preview.warnings:
        st.warning(warning)
    if preview.errors:
        st.dataframe([{"Row": e.row, "Problem": e.message} for e in preview.errors], hide_index=True, width="stretch")
    if preview.valid_rows:
        st.dataframe(
            [{"Row": r, "Title": i.title, "ASIN": i.asin, "Price": None if i.price_usd is None else f"${i.price_usd}",
              "Rating": i.rating, "Reviews": i.review_count, "BSR": i.best_sellers_rank}
             for r, i in preview.valid_rows],
            hide_index=True, width="stretch",
        )
    digest = hashlib.sha256(data + str(niche_id).encode()).hexdigest()
    done = st.session_state.setdefault("imported_csv", set())
    if digest in done:
        st.success("This file has been imported into this niche.")
        return
    if preview.valid_rows and st.button(f"Import {len(preview.valid_rows)} valid rows", type="primary"):
        try:
            with session_scope(ctx.session_factory) as session:
                summary = research.import_competitors(session, niche_id, preview)
        except research.ResearchError as exc:
            st.error(str(exc))
            return
        done.add(digest)
        st.success(
            f"Imported: {summary.created} new, {summary.updated} updated, {summary.history_only} added as history, "
            f"{summary.skipped_rows} rows skipped."
        )


def _competitor_list(ctx: AppContext, niche_id: int) -> None:
    c1, c2 = st.columns([2, 1])
    search = c1.text_input("Search title, author, category or ASIN", key="comp_search")
    fmt = c2.selectbox("Format", FORMAT_OPTIONS, key="comp_format",
                       format_func=lambda f: "All formats" if f is None else f.value.title())
    with session_scope(ctx.session_factory) as session:
        comps = research.list_competitors(session, niche_id, search=search, book_format=fmt)
        rows = [
            {"ID": c.id, "Title": c.title, "Author": c.author, "ASIN": c.asin,
             "Format": c.book_format.value if c.book_format else None, "Price": _money(c.price_cents),
             "Rating": c.rating, "Reviews": c.review_count, "BSR": c.best_sellers_rank,
             "Captured": c.captured_at.strftime("%Y-%m-%d"), "Observations": len(c.snapshots),
             "Link": c.amazon_url}
            for c in comps
        ]
        choices = {c.id: f"{c.title} ({c.asin or 'no ASIN'})" for c in comps}
    if not rows:
        st.caption("No competitors match.")
        return
    st.dataframe(rows, hide_index=True, width="stretch",
                 column_config={"Link": st.column_config.LinkColumn("Link", display_text="open")})
    st.caption("Empty cells are unknown, not zero.")
    selected = st.selectbox("Open a competitor", list(choices), format_func=choices.get, key="comp_open")
    if selected is not None:
        _competitor_detail(ctx, selected)


def _competitor_detail(ctx: AppContext, competitor_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        comp = session.get(research.Competitor, competitor_id)
        if comp is None:
            st.warning("That competitor no longer exists.")
            return
        details = {k: getattr(comp, k) for k in ("title", "author", "book_format", "category", "page_count", "notes")}
        history = [
            {"Captured": s.captured_at.strftime("%Y-%m-%d"), "Price": _money(s.price_cents), "Rating": s.rating,
             "Reviews": s.review_count, "BSR": s.best_sellers_rank,
             "Source": s.research_source.source_type.value if s.research_source else None}
            for s in research.competitor_history(session, competitor_id)
        ]
    st.subheader("Observation history")
    st.dataframe(history, hide_index=True, width="stretch")
    ranks = [(h["Captured"], h["BSR"]) for h in history if h["BSR"] is not None]
    if len(ranks) >= 2:
        st.line_chart({"Best Sellers Rank": {d: r for d, r in ranks}}, x_label="Captured", y_label="BSR (lower is better)")
    st.caption("To record new prices, ratings or rank, add the book again (same link or ASIN) on the Add a book tab.")

    with st.form(f"edit_{competitor_id}"):
        st.markdown("**Correct details**")
        title = st.text_input("Title", value=details["title"], max_chars=500)
        author = st.text_input("Author", value=details["author"] or "", max_chars=300)
        fmt = st.selectbox("Format", FORMAT_OPTIONS, index=FORMAT_OPTIONS.index(details["book_format"]),
                           format_func=lambda f: "Unknown" if f is None else f.value.title())
        category = st.text_input("Category", value=details["category"] or "", max_chars=300)
        pages = st.number_input("Pages", min_value=1, max_value=5000, value=details["page_count"], step=1)
        notes = st.text_area("Notes", value=details["notes"] or "", max_chars=2000)
        if st.form_submit_button("Save changes"):
            try:
                with session_scope(ctx.session_factory) as session:
                    research.update_competitor_details(session, competitor_id, title=title, author=author,
                                                       book_format=fmt, category=category, page_count=pages,
                                                       notes=notes)
                st.success("Details saved.")
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")

    with st.form(f"delete_{competitor_id}"):
        st.markdown("**Delete this competitor**")
        sure = st.checkbox("I understand this also deletes its observation history")
        if st.form_submit_button("Delete competitor", type="secondary"):
            if not sure:
                st.error("Tick the box to confirm.")
            else:
                with session_scope(ctx.session_factory) as session:
                    research.delete_competitor(session, competitor_id)
                _flash("Competitor deleted.")


# --- Opportunities --------------------------------------------------------------------

def render_opportunities(ctx: AppContext) -> None:
    st.title("Opportunities")
    _show_flash()
    st.caption(DISCLAIMER)
    _overview(ctx)
    niche_id = _niche_picker(ctx, "opp_niche")
    if niche_id is None:
        st.info("Create a niche and record competitors in the Market Scanner first.")
        return

    if st.button("Score this niche now", type="primary", icon=":material/calculate:"):
        with session_scope(ctx.session_factory) as session:
            opportunities.run_scoring(session, niche_id)
        st.toast("Scored.")
    with session_scope(ctx.session_factory) as session:
        latest = opportunities.latest_score(session, niche_id)
        result = opportunities.load_result(latest) if latest else None
    if result is None:
        st.info("This niche has not been scored yet.")
    else:
        _show_result(result)

    st.divider()
    _evidence_section(ctx, niche_id)
    st.divider()
    _weights_editor(ctx)
    _history(ctx, niche_id)


def _overview(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = []
        for niche in research.list_niches(session):
            latest = opportunities.latest_score(session, niche.id)
            rows.append({
                "Niche": niche.name,
                "Score": latest.overall_score if latest else None,
                "Status": latest.status.value if latest else "NOT SCORED",
                "Recommendation": latest.recommendation.value if latest else None,
                "Confidence": latest.confidence.value if latest else None,
                "Scored": latest.scored_at.strftime("%Y-%m-%d") if latest else None,
            })
    if rows:
        rows.sort(key=lambda r: (r["Score"] is None, -(r["Score"] or 0)))
        st.dataframe(rows, hide_index=True, width="stretch")


def _show_result(result: OpportunityResult) -> None:
    c1, c2, c3, c4 = st.columns(4)
    if result.status == ScoreStatus.INSUFFICIENT_DATA:
        c1.metric("Opportunity score", "INSUFFICIENT_DATA")
    else:
        c1.metric("Opportunity score", f"{result.overall_score:.1f} / 100")
    c2.metric("Confidence", result.confidence.value)
    c3.metric("Freshness", result.freshness.value,
              help=None if result.newest_age_days is None else f"Newest evidence is {result.newest_age_days} days old")
    c4.metric("Weight scored", f"{result.weight_coverage:.0%}")
    st.markdown(f"Recommendation: {REC_TEXT[result.recommendation]}  \nScored {result.scored_at:%Y-%m-%d %H:%M} UTC")
    for reason in result.reasons:
        st.markdown(f"- {reason}")
    st.dataframe(
        [{"Factor": f.label, "Weight": f"{f.weight}%",
          "Score": None if f.score is None else round(f.score, 1),
          "Status": "SCORED" if f.evaluated else "NOT_EVALUABLE", "Method": f.method}
         for f in result.factors],
        hide_index=True, width="stretch",
    )
    with st.expander("Evidence behind each factor"):
        for f in result.factors:
            st.markdown(f"**{f.label}**")
            for line in f.evidence or ["No evidence recorded."]:
                st.markdown(f"- {line}")
    if result.missing_information:
        with st.expander(f"Missing information ({len(result.missing_information)})", expanded=True):
            for line in result.missing_information:
                st.markdown(f"- {line}")


def _evidence_section(ctx: AppContext, niche_id: int) -> None:
    st.subheader("Your research notes")
    st.caption(
        "Reader problems and content gaps, production feasibility and long-term relevance can only come from "
        "your judgment. Rate each note 1 (poor) to 5 (excellent) and say what it is based on."
    )
    with st.form("add_evidence", clear_on_submit=True):
        factor = st.selectbox("Factor", list(ScoreFactor), format_func=SCORE_FACTOR_LABELS.get,
                              index=list(ScoreFactor).index(ScoreFactor.CONTENT_GAPS))
        rating = st.slider("Your rating", 1, 5, 3)
        note = st.text_area("What you found (at least 10 characters)", max_chars=2000)
        c1, c2 = st.columns(2)
        source = c1.text_input("Source link (optional)", max_chars=2000)
        observed = c2.date_input("Date observed", value="today", max_value="today")
        if st.form_submit_button("Add note"):
            try:
                data = EvidenceInput(factor=factor, rating=rating, note=note, source_url=source,
                                     observed_at=_as_datetime(observed))
                with session_scope(ctx.session_factory) as session:
                    research.add_evidence(session, niche_id, data)
                st.success("Note added. Score the niche again to include it.")
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")

    with session_scope(ctx.session_factory) as session:
        notes = [(n.id, SCORE_FACTOR_LABELS[n.factor], n.rating, n.note, n.observed_at.strftime("%Y-%m-%d"),
                  n.research_source.url if n.research_source else None)
                 for n in research.list_evidence(session, niche_id)]
    if not notes:
        st.caption("No notes yet.")
        return
    st.dataframe([{"Factor": f, "Rating": r, "Note": t, "Observed": d, "Source": s} for _, f, r, t, d, s in notes],
                 hide_index=True, width="stretch")
    with st.form("delete_evidence"):
        target = st.selectbox("Delete a note", [n[0] for n in notes],
                              format_func=lambda i: next(f"{n[1]}: {n[3][:60]}" for n in notes if n[0] == i))
        sure = st.checkbox("Confirm delete")
        if st.form_submit_button("Delete note"):
            if not sure:
                st.error("Tick the box to confirm.")
            else:
                with session_scope(ctx.session_factory) as session:
                    research.delete_evidence(session, target)
                _flash("Note deleted.")


def _weights_editor(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        current = opportunities.load_weights(session)
    with st.expander("Scoring weights"):
        st.caption("Whole percentages that must add up to 100. Changes apply to the next scoring run.")
        with st.form("weights"):
            values = {
                f: st.number_input(SCORE_FACTOR_LABELS[f], min_value=0, max_value=100, value=current.weights[f],
                                   step=1, key=f"w_{f.value}")
                for f in ScoreFactor
            }
            c1, c2 = st.columns(2)
            save = c1.form_submit_button("Save weights", type="primary")
            reset = c2.form_submit_button("Reset to defaults")
        if save or reset:
            try:
                weights = ScoringWeights(weights=dict(DEFAULT_WEIGHTS) if reset else {f: int(v) for f, v in values.items()})
                with session_scope(ctx.session_factory) as session:
                    opportunities.save_weights(session, weights)
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")
            else:
                for f in ScoreFactor:  # reload the inputs from the saved values
                    st.session_state.pop(f"w_{f.value}", None)
                _flash("Weights reset to the defaults." if reset else "Weights saved.")


def _history(ctx: AppContext, niche_id: int) -> None:
    with session_scope(ctx.session_factory) as session:
        rows = [
            {"Scored": h.scored_at.strftime("%Y-%m-%d %H:%M"), "Score": h.overall_score, "Status": h.status.value,
             "Recommendation": h.recommendation.value, "Confidence": h.confidence.value,
             "Competitors": h.competitor_count, "Weight scored": f"{h.weight_coverage:.0%}"}
            for h in opportunities.score_history(session, niche_id)
        ]
    if rows:
        with st.expander(f"Score history ({len(rows)})"):
            st.dataframe(rows, hide_index=True, width="stretch")


# --- Research Library -----------------------------------------------------------------

def render_research_library(ctx: AppContext) -> None:
    st.title("Research Library")
    _show_flash()
    st.caption(COMPLIANCE_NOTE)
    with session_scope(ctx.session_factory) as session:
        has_niches = bool(research.list_niches(session))
    if not has_niches:
        st.info("No research yet. Create a niche in the Market Scanner to start.")
        return
    sources_tab, add_tab, report_tab = st.tabs(["Sources", "Add a public source", "Reports"])
    with sources_tab:
        c1, c2 = st.columns(2)
        with c1:
            niche_id = _niche_picker(ctx, "lib_niche", allow_all=True)
        stype = c2.selectbox("Source type", [None] + list(SourceType), key="lib_type",
                             format_func=lambda t: "All types" if t is None else t.value.replace("_", " ").title())
        with session_scope(ctx.session_factory) as session:
            rows = [
                {"Captured": s.captured_at.strftime("%Y-%m-%d"), "Niche": s.niche.name if s.niche else None,
                 "Type": s.source_type.value, "Link": s.url, "Notes": s.notes}
                for s in research.list_sources(session, niche_id, stype)
            ]
        if rows:
            st.dataframe(rows, hide_index=True, width="stretch",
                         column_config={"Link": st.column_config.LinkColumn("Link")})
        else:
            st.caption("No sources match.")
    with add_tab:
        st.caption("Record a permitted public page you used, for example a forum thread, a search-trends page "
                   "or a publisher's guide. Write what it showed in your own words.")
        target = _niche_picker(ctx, "lib_add_niche")
        with st.form("add_source", clear_on_submit=True):
            url = st.text_input("Link *", max_chars=2000)
            notes = st.text_area("What it shows *", max_chars=2000)
            captured = st.date_input("Date viewed", value="today", max_value="today")
            if st.form_submit_button("Save source", type="primary"):
                try:
                    data = PublicSourceInput(url=url, notes=notes, captured_at=_as_datetime(captured))
                    with session_scope(ctx.session_factory) as session:
                        research.add_public_source(session, target, data)
                    st.success("Source saved.")
                except ValidationError as exc:
                    st.error(f"Not saved. {_validation_message(exc)}")
    with report_tab:
        target = _niche_picker(ctx, "lib_report_niche")
        with session_scope(ctx.session_factory) as session:
            data = opportunities.build_report_data(session, target)
        markdown = render_markdown(data)
        st.markdown("Download the research report for this niche. It uses the latest saved score.")
        c1, c2, c3, c4 = st.columns(4)
        c1.download_button("Report (Markdown)", markdown, file_name=report_filename(data.niche_name, "md", data.generated_at),
                           mime="text/markdown", icon=":material/description:")
        c2.download_button("Competitors (CSV)", render_competitors_csv(data.competitors),
                           file_name=report_filename(data.niche_name, "csv", data.generated_at), mime="text/csv",
                           icon=":material/table:")
        c3.download_button("Full data (JSON)", render_json(data),
                           file_name=report_filename(data.niche_name, "json", data.generated_at),
                           mime="application/json", icon=":material/data_object:")
        c4.download_button("Report (PDF)", render_report_pdf(markdown, title=f"Research report: {data.niche_name}"),
                           file_name=report_filename(data.niche_name, "pdf", data.generated_at),
                           mime="application/pdf", icon=":material/picture_as_pdf:")
        with st.expander("Preview the report"):
            st.markdown(markdown)
