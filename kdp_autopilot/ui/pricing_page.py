"""Pricing, royalty and promotion scenario tools."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.domain.enums import PAPER_TYPE_LABELS, PaperType
from kdp_autopilot.listing.promotions import (PromotionError, best_countdown_scenario, countdown_scenarios,
                                               free_promo_scenarios)
from kdp_autopilot.listing.rules import (ListingRules, kindle_70_allowed, kindle_delivery_cost, kindle_royalty,
                                          minimum_price_for_margin, paperback_royalty, printing_cost)
from kdp_autopilot.production.kdp_specs import DEFAULT_SPEC
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.feature_switch import switched_off


def render_pricing_tools(ctx: AppContext) -> None:
    st.title("Pricing and Promotions")
    enabled = (ctx.settings.feature_royalty_calculator or ctx.settings.feature_price_optimizer
               or ctx.settings.feature_promo_simulator)
    if not enabled:
        st.info(switched_off(ctx, "The royalty calculator", "KDP_FEATURE_ROYALTY_CALCULATOR"))
        return
    st.caption("These are estimates from the saved KDP rules. Confirm current rules and your actual KDP pricing "
               "before publishing; this page never changes a KDP listing.")
    rules = _rules(ctx)
    if ctx.settings.feature_royalty_calculator or ctx.settings.feature_price_optimizer:
        _royalty_panel(rules, ctx.settings.feature_price_optimizer, ctx.settings.feature_royalty_calculator)
    if ctx.settings.feature_promo_simulator:
        st.divider()
        st.subheader("Promotion scenarios")
        countdown_tab, free_tab = st.tabs(["Kindle Countdown Deal", "Free Book Promotion"])
        with countdown_tab:
            _countdown_panel(rules)
        with free_tab:
            _free_panel(rules)


def _rules(ctx: AppContext) -> ListingRules:
    from kdp_autopilot.db.session import session_scope
    from kdp_autopilot.services import listing

    with session_scope(ctx.session_factory) as session:
        rules = listing.load_rules(session)
    return rules


def _royalty_panel(rules: ListingRules, optimizer_enabled: bool, calculator_enabled: bool) -> None:
    st.subheader("Per-sale royalty estimate and target price")
    kind = st.radio("Format", ["Kindle eBook", "Paperback"], horizontal=True, key="pricing_format")
    if kind == "Kindle eBook":
        c1, c2, c3 = st.columns(3)
        plan_70 = c1.checkbox("70% plan", value=True, key="pricing_70")
        price = c2.number_input("List price (USD)", min_value=0.99, max_value=200.0, value=4.99, step=0.50,
                                key="pricing_ebook_price")
        size_mb = c3.number_input("File size (MB)", min_value=0.0, max_value=100.0, value=1.0, step=0.1,
                                  key="pricing_ebook_size")
        if calculator_enabled:
            # KDP pays 70% only inside its price band; outside it the 35% plan is the only one there is.
            on_70 = plan_70 and kindle_70_allowed(rules, price)
            if plan_70 and not on_70:
                st.warning(f"KDP pays 70% only for prices from ${rules.kindle_70_min_price:.2f} to "
                           f"${rules.kindle_70_max_price:.2f}. At ${price:.2f} you get the 35% plan, so the "
                           "royalty below is worked out at 35%.")
            royalty = kindle_royalty(rules, price, on_70, int(round(size_mb * 1024 * 1024)))
            st.metric("Estimated royalty per paid sale", f"${royalty:.2f}")
            st.caption(f"Estimated delivery cost: ${kindle_delivery_cost(rules, int(round(size_mb * 1024 * 1024))):.2f}. "
                       "This estimate is for the configured Amazon.com rules and excludes taxes, price matching, "
                       "refunds and marketplace eligibility differences.")
        if optimizer_enabled:
            _margin_result(rules, "ebook", plan_70=plan_70, size_bytes=int(round(size_mb * 1024 * 1024)))
    else:
        c1, c2, c3 = st.columns(3)
        paper = c1.selectbox("Paper / ink", list(PaperType), format_func=PAPER_TYPE_LABELS.get,
                             key="pricing_paper")
        pages = c2.number_input("Interior pages", min_value=24, max_value=828, value=120, step=2,
                                key="pricing_pages")
        price = c3.number_input("List price (USD)", min_value=0.99, max_value=250.0, value=9.99, step=0.50,
                                key="pricing_print_price")
        trim = st.selectbox("Book size (inches)", [t.key for t in DEFAULT_SPEC.trim_sizes], format_func=lambda key: DEFAULT_SPEC.trim(key).label,
                            index=[t.key for t in DEFAULT_SPEC.trim_sizes].index("6x9"), key="pricing_trim",
                            help="KDP charges more to print a book wider than 6.12 inches or taller than 9 inches.")
        if calculator_enabled:
            cost = printing_cost(rules, paper, int(pages), trim)
            royalty = paperback_royalty(rules, price, paper, int(pages), trim)
            c1.metric("Estimated printing cost", f"${cost:.2f}")
            c2.metric("Estimated royalty per sale", f"${royalty:.2f}")
            c3.metric("Print margin", f"{(royalty / price * 100):.1f}%" if price else "—")
        if optimizer_enabled:
            _margin_result(rules, "paperback", paper=paper, pages=int(pages), trim=trim)


def _margin_result(rules: ListingRules, kind: str, *, plan_70: bool = False, size_bytes: int = 0,
                   paper: PaperType | None = None, pages: int | None = None, trim: str | None = None) -> None:
    target = st.slider("Target royalty margin (% of list price)", min_value=0, max_value=80, value=20, step=1,
                       key=f"{kind}_target_margin") / 100
    try:
        price = minimum_price_for_margin(rules, target_margin=target, book_format=kind, paper=paper, pages=pages,
                                         size_bytes=size_bytes, plan_70=plan_70, trim=trim)
    except ValueError as exc:
        st.warning(str(exc))
        return
    if price is None:
        st.info("The target margin is not reachable within the configured maximum list price.")
    else:
        st.success(f"Lowest configured price for that target margin: **${price:.2f}**")


def _countdown_panel(rules: ListingRules) -> None:
    st.caption("Compare one discounted price level at a time. Enter your own expected sales lift at each depth; "
               "the tool does not predict lift. Whole-day scenarios are shown, up to KDP's seven-day maximum.")
    c1, c2, c3 = st.columns(3)
    regular = c1.number_input("Regular Kindle price (USD)", min_value=2.99, max_value=24.99, value=4.99,
                              step=0.50, key="countdown_regular")
    plan_70 = c2.checkbox("Regular 70% royalty plan", value=True, key="countdown_70")
    size_mb = c3.number_input("eBook size (MB)", min_value=0.0, max_value=100.0, value=1.0, step=0.1,
                              key="countdown_size")
    baseline = st.number_input("Expected normal paid sales per day", min_value=0.0, max_value=100_000.0,
                               value=1.0, step=0.5, key="countdown_baseline")
    st.markdown("**Expected promotion sales multiplier**")
    st.caption("Example: 2.0 means you assume twice as many paid units per day at that discount as on a normal day.")
    cols = st.columns(3)
    lift = {discount: cols[i].number_input(f"At {discount}% off", min_value=0.0, max_value=100.0, value=2.0,
                                           step=0.5, key=f"countdown_lift_{discount}")
            for i, discount in enumerate((25, 40, 60))}
    if not st.button("Compare Countdown scenarios", type="primary", key="countdown_compare"):
        return
    try:
        scenarios = countdown_scenarios(
            rules=rules, regular_price=regular, plan_70=plan_70,
            size_bytes=int(round(size_mb * 1024 * 1024)), baseline_paid_units_per_day=baseline,
            expected_lift_by_discount=lift,
        )
    except PromotionError as exc:
        st.error(str(exc))
        return
    if not scenarios:
        st.warning("No tested discount meets KDP's minimum $1.00 price decrease and the modeled price floor.")
        return
    best = best_countdown_scenario(
        rules=rules, regular_price=regular, plan_70=plan_70, size_bytes=int(round(size_mb * 1024 * 1024)),
        baseline_paid_units_per_day=baseline, expected_lift_by_discount=lift,
    )
    if best and best.estimated_change_vs_baseline > 0:
        st.success(f"Best modeled scenario: **{best.discount_percent}% off for {best.duration_days} day(s)** "
                   f"at ${best.promo_price:.2f}; estimated royalty change vs. normal sales: "
                   f"${best.estimated_change_vs_baseline:.2f}.")
    else:
        st.warning("No promotion beats the no-promotion baseline under the assumptions entered.")
    st.dataframe([{"Discount": f"{r.discount_percent}%", "Promo price": f"${r.promo_price:.2f}",
                   "Days": r.duration_days, "Expected promo units": r.expected_promo_units,
                   "Promo royalties": f"${r.expected_promo_royalties:.2f}",
                   "Baseline royalties": f"${r.baseline_royalties:.2f}",
                   "Change": f"${r.estimated_change_vs_baseline:.2f}"} for r in scenarios],
                 hide_index=True, width="stretch")
    st.caption("Eligibility also depends on KDP Select, marketplace and schedule rules. This estimate is not a "
               "promotion booking and excludes later read-through, KENP and other costs.")


def _free_panel(rules: ListingRules) -> None:
    st.caption("Free copies earn no direct sale royalty. Enter an assumed paid-sales read-through per free-promo "
               "day if you want to compare possible later sales; that assumption is not forecast by this app.")
    c1, c2, c3 = st.columns(3)
    regular = c1.number_input("Regular Kindle price (USD)", min_value=0.99, max_value=200.0, value=4.99,
                              step=0.50, key="free_regular")
    plan_70 = c2.checkbox("Regular 70% royalty plan", value=True, key="free_70")
    size_mb = c3.number_input("eBook size (MB)", min_value=0.0, max_value=100.0, value=1.0, step=0.1,
                              key="free_size")
    c4, c5, c6 = st.columns(3)
    baseline = c4.number_input("Expected normal paid sales per day", min_value=0.0, max_value=100_000.0,
                               value=1.0, step=0.5, key="free_baseline")
    downloads = c5.number_input("Assumed free downloads per day", min_value=0.0, max_value=1_000_000.0,
                                value=100.0, step=10.0, key="free_downloads")
    readthrough = c6.number_input("Extra paid units per promo day after the promo", min_value=0.0,
                                  max_value=1_000_000.0, value=0.0, step=1.0, key="free_readthrough")
    if not st.button("Compare free-promo durations", type="primary", key="free_compare"):
        return
    try:
        scenarios = free_promo_scenarios(
            rules=rules, regular_price=regular, plan_70=plan_70,
            size_bytes=int(round(size_mb * 1024 * 1024)), baseline_paid_units_per_day=baseline,
            expected_free_downloads_per_day=downloads,
            assumed_incremental_paid_units_per_free_day=readthrough,
        )
    except PromotionError as exc:
        st.error(str(exc))
        return
    best = scenarios[0]
    if best.estimated_change_vs_baseline > 0:
        st.success(f"Best modeled scenario: **{best.duration_days} free day(s)**; estimated royalty change vs. "
                   f"normal sales: ${best.estimated_change_vs_baseline:.2f}.")
    else:
        st.warning("No free-promo duration beats the no-promotion baseline under the assumptions entered.")
    st.dataframe([{"Free days": r.duration_days, "Free downloads (assumed)": r.expected_free_downloads,
                   "Lost baseline royalties": f"${r.expected_lost_baseline_royalties:.2f}",
                   "Extra paid units (assumed)": r.assumed_incremental_paid_units,
                   "Read-through royalties": f"${r.assumed_readthrough_royalties:.2f}",
                   "Change": f"${r.estimated_change_vs_baseline:.2f}"} for r in scenarios],
                 hide_index=True, width="stretch")
    st.caption("Free Book Promotions require KDP Select enrollment. Free downloads are not royalties, and KENP "
               "is not modeled.")
