"""Research Dashboard: one niche at a glance, and what changed between research sessions (Plotly charts)."""

from __future__ import annotations

import plotly.express as px
import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import RELEVANCE_LABELS, Recommendation
from kdp_autopilot.research import history
from kdp_autopilot.research import verdict as plain
from kdp_autopilot.research.marketplaces import format_money, get_marketplace
from kdp_autopilot.services import dashboard
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.research_pages import _niche_picker, _show_flash

CLASS_COLORS = {"Direct": "#2f6f4f", "Related": "#5f8fbf", "Indirect": "#c9a227", "Unrelated": "#a0a0a0",
                "Not sorted": "#7b6fa8"}
METRICS = {
    "Best Sellers Rank": "best_sellers_rank", "Price": "price_cents", "Ratings": "review_count", "Stars": "rating",
    "List #": "list_position",
}


def _layout(fig, *, height: int = 320):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=40, b=10), legend_title_text="")
    return fig


def render_research_dashboard(ctx: AppContext) -> None:
    st.title("Research Dashboard")
    _show_flash()
    st.caption("Everything recorded for one niche, in charts. Only what you pasted, typed or imported is shown; "
               "the app never visits Amazon and no sales figures are calculated.")
    niche_id = _niche_picker(ctx, "dash_niche")
    if niche_id is None:
        st.info("No niches yet. Create one in the Market Scanner, then come back here.")
        return
    with session_scope(ctx.session_factory) as session:
        board = dashboard.niche_dashboard(session, niche_id)
        obs = dashboard.observations(session, niche_id)
    overview_tab, history_tab = st.tabs(["Overview", "History"])
    with overview_tab:
        _overview(board)
    with history_tab:
        _history(obs, board.marketplace)


def _overview(board: dashboard.NicheDashboard) -> None:
    stats = board.stats()
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Books researched", stats["books"])
    c2.metric("Direct / related", f"{stats['direct']} / {stats['related']}")
    ranked, total = board.rank_coverage
    c3.metric("With a Best Sellers Rank", f"{ranked} of {total}")
    c4.metric("Average stars", "unknown" if stats["average_stars"] is None else f"{stats['average_stars']:.1f}")

    with st.container(border=True):
        st.markdown("#### Opportunity")
        if board.score_status is None:
            st.caption("Not scored yet. Score it on the Opportunities page.")
        else:
            st.markdown(f"**Verdict: {plain.short(Recommendation(board.recommendation))}**")
            s1, s2, s3 = st.columns(3)
            s1.metric("Score", "Not scored yet" if board.score is None else f"{board.score:.1f} / 100")
            s2.metric("Confidence", (board.confidence or "").title())
            s3.metric("Competition", (board.competition_level or "Not scored").capitalize(),
                      help="Low is easier to enter, high is harder")
            st.caption(f"Scored {board.scored_at:%Y-%m-%d %H:%M} UTC. "
                       + (f"{len(board.missing)} piece(s) of information missing." if board.missing else ""))

    with st.container(border=True):
        done = sum(step.done for step in board.progress)
        st.markdown(f"#### Research progress: {done} of {len(board.progress)} steps")
        st.progress(done / len(board.progress))
        for step in board.progress:
            st.markdown(f"{':material/check_circle:' if step.done else ':material/radio_button_unchecked:'} "
                        f"**{step.label}** :gray[· {theme.md(step.detail)}]")

    if not board.books:
        st.info("No books recorded yet. Paste a best-seller list or add books in the Market Scanner.")
        return
    left, right = st.columns(2)
    with left:
        counts = [{"Class": k, "Books": v} for k, v in board.class_counts.items()]
        fig = px.bar(counts, x="Class", y="Books", color="Class", color_discrete_map=CLASS_COLORS,
                     title="Books by class")
        st.plotly_chart(_layout(fig), width="stretch", key="dash_classes")
    with right:
        rows = board.rating_rows()
        if rows:
            fig = px.scatter(rows, x="Ratings", y="Stars", color="Class", hover_name="Book",
                             color_discrete_map=CLASS_COLORS, title="Stars and number of ratings", log_x=True)
            st.plotly_chart(_layout(fig), width="stretch", key="dash_ratings")
        else:
            st.caption("No books with both stars and ratings yet.")
    left, right = st.columns(2)
    with left:
        best = board.best_by_rank()
        if best:
            store = dashboard.store_label(board.rank_store)
            fig = px.bar([{"Book": b.title[:50], "Best Sellers Rank": b.best_sellers_rank, "Class": b.class_label}
                          for b in best], x="Best Sellers Rank", y="Book", orientation="h", color="Class",
                         color_discrete_map=CLASS_COLORS, title=f"Best ranks ({store}, lower is better)")
            fig.update_yaxes(autorange="reversed")
            st.plotly_chart(_layout(fig, height=360), width="stretch", key="dash_ranks")
        else:
            st.caption("No Best Sellers Ranks yet. Type them from each book's own page.")
    with right:
        prices = board.price_rows()
        currency = get_marketplace(board.marketplace).currency
        if prices:
            fig = px.box(prices, x="Format", y="Price", points="all", title=f"Price range by format ({currency})")
            st.plotly_chart(_layout(fig, height=360), width="stretch", key="dash_prices")
        else:
            st.caption("No prices yet.")
    listed = board.best_by_position()
    if listed:
        st.markdown("#### Top of the pasted list")
        st.dataframe([{"List #": b.list_position, "Title": b.title, "Class": b.class_label,
                       "BSR": b.best_sellers_rank, "Stars": b.rating, "Ratings": b.review_count,
                       "Price": format_money(b.price_cents, b.currency)} for b in listed],
                     hide_index=True, width="stretch")


def _history(obs: list[history.Observation], marketplace: str) -> None:
    infos = history.sessions(obs)
    if len(infos) < 2:
        st.info("History needs two research sessions. Paste the same best-seller list again on another day "
                "(or import a new CSV), and the changes show here.")
        if infos:
            st.caption(f"One session so far: {theme.md(infos[0].label)}.")
        return
    labels = {i.key: i.label for i in infos}
    keys = [i.key for i in infos]
    c1, c2 = st.columns(2)
    before = c1.selectbox("Earlier session", keys[:-1], index=len(keys) - 2, format_func=labels.get,
                          key="hist_before")
    later = [k for k in keys if keys.index(k) > keys.index(before)]
    after = c2.selectbox("Later session", later, index=len(later) - 1, format_func=labels.get, key="hist_after")
    comparison = history.compare(obs, before, after)
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Days between", comparison.days)
    m2.metric("Books in both", len(comparison.changes))
    m3.metric("New books", len(comparison.new_books))
    m4.metric("Dropped off", len(comparison.dropped_books))
    rows = []
    for ch in comparison.changes:
        rows.append({
            "Title": ch.title, "Class": RELEVANCE_LABELS[ch.relevance] if ch.relevance else "Not sorted",
            "List # then": ch.before.list_position, "List # now": ch.after.list_position,
            "BSR then": ch.before.best_sellers_rank, "BSR now": ch.after.best_sellers_rank,
            "BSR change": ch.delta("best_sellers_rank"),
            "Ratings then": ch.before.review_count, "Ratings now": ch.after.review_count,
            "Ratings gained": ch.delta("review_count"),
            "Stars change": ch.delta("rating"),
            "Price then": format_money(ch.before.price_cents, ch.before.currency),
            "Price now": format_money(ch.after.price_cents, ch.after.currency),
            "Note": "; ".join(ch.notes) or None,
        })
    st.markdown("#### Changes per book")
    st.caption("A lower Best Sellers Rank is better, so a negative BSR change means the book climbed. Empty cells "
               "are unknown. Ratings gained show reader activity, not sales.")
    st.dataframe(rows, hide_index=True, width="stretch")
    if comparison.new_books or comparison.dropped_books:
        n1, n2 = st.columns(2)
        with n1:
            st.markdown("**New on the list**")
            for o in comparison.new_books:
                st.markdown(f"- {theme.md(o.title)}" + (f" (#{o.list_position})" if o.list_position else ""))
            if not comparison.new_books:
                st.caption("None")
        with n2:
            st.markdown("**Dropped off**")
            for o in comparison.dropped_books:
                st.markdown(f"- {theme.md(o.title)}" + (f" (was #{o.list_position})" if o.list_position else ""))
            if not comparison.dropped_books:
                st.caption("None")
    st.markdown("#### Trend")
    metric = st.selectbox("Show", list(METRICS), key="hist_metric")
    attr = METRICS[metric]
    trend = history.trend(obs, attr)
    if attr == "price_cents":
        trend = [dict(r, Value=r["Value"] / 100) for r in trend]
    if trend:
        fig = px.line(trend, x="Session", y="Value", color="Book", markers=True,
                      title=f"{metric} by session" + (f" ({get_marketplace(marketplace).currency})"
                                                      if attr == "price_cents" else ""))
        if attr in ("best_sellers_rank", "list_position"):
            fig.update_yaxes(autorange="reversed", title=f"{metric} (lower is better)")
        fig.update_layout(showlegend=len({r["Book"] for r in trend}) <= 12)
        st.plotly_chart(_layout(fig, height=380), width="stretch", key="hist_trend")
    else:
        st.caption(f"No {metric.lower()} values recorded yet.")
