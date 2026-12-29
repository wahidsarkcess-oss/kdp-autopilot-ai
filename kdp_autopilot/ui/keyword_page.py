"""Keyword intelligence page using an owner-supplied provider CSV."""

from __future__ import annotations

import csv
import io

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.files import spreadsheet_safe
from kdp_autopilot.research.keyword_intelligence import (CsvKeywordMetricsProvider, DataForSEOKeywordProvider,
                                                          KEYWORD_VOLUME_CAVEAT, KeywordDataError, KeywordMetric,
                                                          KeywordMetricsProvider, mine_keywords)
from kdp_autopilot.services import research
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.feature_switch import switched_off


LIVE_ANSWER = "keyword_live_answer"


class _SavedAnswer(KeywordMetricsProvider):
    """The last DataForSEO answer, so sorting or downloading it never asks (and pays) again."""

    name = "dataforseo_saved"

    def __init__(self, rows: list[KeywordMetric]) -> None:
        self._rows = rows

    def suggestions(self, seed: str) -> list[KeywordMetric]:
        return self._rows


def render_keyword_intelligence(ctx: AppContext) -> None:
    st.title("Keyword Intelligence")
    if not ctx.settings.feature_keyword_mining:
        st.info(switched_off(ctx, "Keyword Intelligence", "KDP_FEATURE_KEYWORD_MINING"))
        return
    st.caption("Import monthly search-volume observations from a data source you are authorized to use. "
               "The app does not fetch Amazon or invent volume. Title density is measured only against the "
               "competitor titles already recorded for the selected niche.")
    with session_scope(ctx.session_factory) as session:
        niches = research.list_niches(session)
    if not niches:
        st.info("Create a niche and capture competitor titles in the Market Scanner first.")
        return
    labels = {n.id: n.name for n in niches}
    niche_id = st.selectbox("Compare against niche", list(labels), format_func=labels.get, key="keyword_niche")
    seed = st.text_input("Seed keyword", max_chars=100, placeholder="e.g. container gardening")
    use_live = False
    if ctx.settings.feature_dataforseo_keywords:
        provider_kind = st.radio("Keyword data source", ["Provider CSV", "DataForSEO live"], horizontal=True,
                                 key="keyword_source", help=KEYWORD_VOLUME_CAVEAT)
        use_live = provider_kind == "DataForSEO live"
        st.caption(KEYWORD_VOLUME_CAVEAT)
        if use_live:
            st.caption("Each live DataForSEO request may incur provider charges; limited to 12 requests per minute.")
    upload = st.file_uploader("Provider keyword CSV", type=["csv"], key="keyword_provider_csv", max_upload_size=25)
    st.caption("Required CSV columns: keyword (or phrase/query) and monthly_searches (or search_volume). "
               "Each row must come from your provider export; only long-tail phrases containing the seed are scored.")
    if (not use_live and upload is None) or not seed.strip():
        return
    # Streamlit runs this page again on every tap, so a paid request goes out only when its button is pressed.
    if use_live and st.button("Get keywords from DataForSEO (your account may be charged)", key="keyword_live_go"):
        st.session_state.pop(LIVE_ANSWER, None)
        ask_now = True
    else:
        ask_now = False
    saved = st.session_state.get(LIVE_ANSWER)
    if use_live and not ask_now and (saved is None or saved[0] != seed.strip()):
        return
    try:
        if use_live:
            if ask_now:
                answer = DataForSEOKeywordProvider(
                    ctx.settings.dataforseo_login.get_secret_value() if ctx.settings.dataforseo_login else None,
                    ctx.settings.dataforseo_password.get_secret_value() if ctx.settings.dataforseo_password else None,
                ).suggestions(seed)
                saved = st.session_state[LIVE_ANSWER] = (seed.strip(), answer)
            provider = _SavedAnswer(saved[1])
        else:
            provider = CsvKeywordMetricsProvider(upload.name, upload.getvalue())
        with session_scope(ctx.session_factory) as session:
            titles = [book.title for book in research.list_competitors(session, niche_id)]
        results = mine_keywords(seed, provider, titles)
    except KeywordDataError as exc:
        st.error(str(exc))
        return
    if not results:
        st.info("The provider file has no long-tail phrases containing this seed.")
        return
    source_label = ("DataForSEO Google Ads" if use_live else f"Source file: {provider.filename}")
    st.caption(f"Source: {source_label}. Opportunity formula: geometric mean of normalized volume and "
               "title scarcity. Scores are comparative research signals, not sales forecasts.")
    rows = [{"Keyword": row.phrase, "Monthly searches": row.monthly_searches,
             "Titles containing phrase": row.title_density,
             "Title density": None if row.title_density_percent is None else f"{row.title_density_percent:.1f}%",
             "Competitor titles sampled": row.competitor_title_count,
             "Opportunity score": row.opportunity_score} for row in results]
    column_config = ({"Opportunity score": st.column_config.NumberColumn(help=KEYWORD_VOLUME_CAVEAT)}
                     if use_live else None)
    st.dataframe(rows, hide_index=True, width="stretch", column_config=column_config)
    if all(row.opportunity_score is None for row in results):
        st.warning("No captured competitor titles are available, so title density and opportunity scores are "
                   "withheld. Add titles in the Market Scanner, then rerun this import.")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(rows[0].keys())
    for row in rows:
        writer.writerow([spreadsheet_safe(value) for value in row.values()])
    st.download_button("Download scored keywords", output.getvalue().encode("utf-8-sig"),
                       file_name="keyword-opportunities.csv", mime="text/csv", key="keyword_download")
