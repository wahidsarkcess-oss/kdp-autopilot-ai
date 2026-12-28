"""Phase 6 listing rules, checks and draft: pure logic, synthetic data only."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kdp_autopilot.domain.enums import AIDisclosure, BookType, CheckStatus, KindleRoyaltyPlan, PaperType, RightsBasis
from kdp_autopilot.listing import rules as r
from kdp_autopilot.listing.draft import build_draft
from kdp_autopilot.listing.model import RIGHTS_CHECKLIST, BuildInfo, CompetitorInfo, ListingContext, ListingData, ai_checklist
from kdp_autopilot.listing.validate import overall_status, validate_listing

RULES = r.DEFAULT_RULES
BOOK = ("Pond care starts with clean water. Clean water keeps fish healthy and plants green. "
        "Check the pond pump every week and test the water every month. A pond pump moves clean water. "
        "Fish need oxygen, shade and clean water. Plants in the pond give shade to fish. ") * 6
BUILD = BuildInfo(build_id=1, trim_key="6x9", paper=PaperType.BW_WHITE, bleed=False, page_count=120,
                  spine_width_in=0.27, has_interior=True, has_cover_pdf=True, has_epub=True, has_kindle_cover=True,
                  epub_size_bytes=500_000, files_ok=True, matches_version=True)


def ctx(**changes) -> ListingContext:
    base = dict(version_title="Backyard Pond Care", version_subtitle="Clean Water for Healthy Fish",
                book_type=BookType.NONFICTION_GUIDE, chapter_titles=("Clean Water", "Pond Pump", "Fish and Plants"),
                book_text=BOOK, niche_name="pond care", target_reader="new pond owners", cover_author="Sam Lee",
                build=BUILD, rights_basis=RightsBasis.OWN_ORIGINAL, ai_text=AIDisclosure.AI_GENERATED,
                ai_images=AIDisclosure.NONE, ai_translation=AIDisclosure.NONE,
                competitors=(CompetitorInfo("The Koi Keeper Bible", "Rival Writer", "Gardening > Ponds", 1499, True,
                                            False),
                             CompetitorInfo("Water Gardens Made Easy", "Other Person", "Gardening > Ponds", 1299,
                                            True, False),
                             CompetitorInfo("Pond Basics", "Third Name", "Gardening > Water", 499, False, True)),
                premise="A plain guide to keeping a small garden pond clean.")
    base.update(changes)
    return ListingContext(**base)


def good(**changes) -> ListingData:
    c = ctx()
    data = dict(title=c.version_title, subtitle=c.version_subtitle, author="Sam Lee",
                description="<p>A plain guide to keeping a small garden pond clean. Learn how clean water, a pond "
                            "pump and shade keep fish healthy and plants green.</p><p>Inside: clean water, the pond "
                            "pump, fish and plants. Written for new pond owners who want simple weekly and monthly "
                            "checks for their pond.</p>",
                keywords=["pond care", "clean pond water", "pond pump"], categories=["Gardening > Ponds"],
                kindle_price=4.99, paperback_price=12.99, rights_checklist={k: True for k, _ in RIGHTS_CHECKLIST},
                ai_checklist={k: True for k, _ in ai_checklist(AIDisclosure.AI_GENERATED, AIDisclosure.NONE,
                                                               AIDisclosure.NONE)},
                description_confirmed=True)
    data.update(changes)
    return ListingData(**data)


def by_key(checks) -> dict:
    return {c.key: c for c in checks}


def test_good_listing_passes_every_check():
    checks = validate_listing(good(), ctx(), RULES)
    assert {c.key: c.status for c in checks if c.status not in (CheckStatus.PASS, CheckStatus.WARNING)} == {}
    assert overall_status(checks) in (CheckStatus.PASS, CheckStatus.WARNING)


@pytest.mark.parametrize("changes, key", [
    ({"title": "Another Title"}, "title_match"),
    ({"author": "Rival Writer"}, "author"),
    ({"author": "Someone Else"}, "author"),
    ({"keywords": ["the koi keeper bible"]}, "keywords"),
    ({"keywords": ["bestseller pond"]}, "keywords"),
    ({"keywords": ["x" * 60]}, "keywords"),
    ({"keywords": ["k1", "k2", "k3", "k4", "k5", "k6", "k7", "k8"]}, "keywords"),
    ({"categories": []}, "categories"),
    ({"categories": ["a", "b", "c", "d"]}, "categories"),
    ({"reading_age_min": 12, "reading_age_max": 6}, "reading_age"),
    ({"sell_kindle": False, "sell_paperback": False}, "formats"),
    ({"kindle_price": 0.5}, "prices"),
    ({"paperback_price": 1.00}, "prices"),
    ({"paperback_isbn": "9780000000001"}, "prices"),
])
def test_bad_metadata_fails(changes, key):
    check = by_key(validate_listing(good(**changes), ctx(), RULES))[key]
    assert check.status == CheckStatus.FAIL, (key, check.detail)
    assert check.blocks_approval


@pytest.mark.parametrize("key", ["rights_checklist", "ai_checklist"])
def test_unticked_checklists_block_approval(key):
    check = by_key(validate_listing(good(**{key: {}}), ctx(), RULES))[key]
    assert check.status == CheckStatus.NOT_EVALUABLE and check.blocks_approval


@pytest.mark.parametrize("description", [
    "<p>The best-selling pond guide. Guaranteed results or your money back. " + "Clean water. " * 20 + "</p>",
    "<p>Leave a 5-star review! " + "Clean pond water for fish. " * 20 + "</p>",
    "<p>Visit www.example.com for more. " + "Clean pond water for fish. " * 20 + "</p>",
    "<p>Better than The Koi Keeper Bible. " + "Clean pond water for fish. " * 20 + "</p>",
    "<script>alert(1)</script>" + "Clean pond water for fish. " * 20,
    "x" * 4100,
])
def test_bad_descriptions_fail(description):
    assert by_key(validate_listing(good(description=description), ctx(), RULES))["description_rules"].status \
        == CheckStatus.FAIL


def test_short_description_is_flagged():
    check = by_key(validate_listing(good(description="Too short."), ctx(), RULES))["description_rules"]
    assert check.status != CheckStatus.PASS


def test_description_claims_and_confirmation():
    wrong = good(description="<p>Forty pages and 25 chapters about clean pond water, the pond pump, fish and "
                             "plants for new pond owners who want healthy fish and green plants.</p>" * 2)
    assert by_key(validate_listing(wrong, ctx(), RULES))["description_accuracy"].status == CheckStatus.FAIL
    unconfirmed = by_key(validate_listing(good(description_confirmed=False), ctx(), RULES))["description_accuracy"]
    assert unconfirmed.status == CheckStatus.NOT_EVALUABLE and unconfirmed.blocks_approval


def test_missing_build_or_declaration_is_never_a_pass():
    checks = by_key(validate_listing(good(), ctx(build=None, rights_basis=None, ai_text=None), RULES))
    assert checks["formats"].status != CheckStatus.PASS
    assert checks["ai_checklist"].status != CheckStatus.PASS


def test_listing_data_rejects_unknown_fields_and_cleans_lists():
    with pytest.raises(ValidationError):
        ListingData(title="x", password="secret")
    data = ListingData(keywords=["  a  ", "", " b"], categories=["", " c "])
    assert data.keywords == ["a", "b"] and data.categories == ["c"]


def test_royalty_and_print_cost_estimates():
    assert r.printing_cost(RULES, PaperType.BW_WHITE, 100) == pytest.approx(2.30)
    assert r.printing_cost(RULES, PaperType.BW_WHITE, 200) == pytest.approx(1.00 + 0.012 * 200)
    assert r.minimum_paperback_price(RULES, PaperType.BW_WHITE, 200) >= r.printing_cost(RULES, PaperType.BW_WHITE,
                                                                                         200) / 0.6
    assert r.paperback_royalty(RULES, 12.99, PaperType.BW_WHITE, 200) == pytest.approx(0.6 * 12.99 - 3.40, abs=0.01)
    assert r.kindle_royalty(RULES, 4.99, True, 1_000_000) == pytest.approx(0.7 * (4.99 - 0.14), abs=0.01)  # KDP: 70% of (price - delivery)
    assert r.kindle_royalty(RULES, 4.99, False, 1_000_000) == pytest.approx(0.35 * 4.99, abs=0.01)
    assert r.median_price([999, 1299], 3) is None
    assert r.median_price([999, 1299, 1499], 3) == pytest.approx(12.99)
    assert r.isbn13_valid("9780306406157") and not r.isbn13_valid("9780306406158")


def test_seventy_percent_plan_outside_its_price_band_fails():
    data = good(kindle_price=12.99, kindle_royalty_plan=KindleRoyaltyPlan.SEVENTY)  # the limit since July 2026
    assert by_key(validate_listing(data, ctx(), RULES))["prices"].status != CheckStatus.FAIL
    data = good(kindle_price=13.99, kindle_royalty_plan=KindleRoyaltyPlan.SEVENTY)
    assert by_key(validate_listing(data, ctx(), RULES))["prices"].status == CheckStatus.FAIL


def test_rules_json_round_trip_and_validation():
    assert r.rules_from_json(RULES.model_dump_json()) == RULES
    assert r.rules_from_json(None) == RULES
    with pytest.raises(ValueError):
        r.rules_from_json('{"keyword_slots": 0}')
    with pytest.raises(ValueError):
        r.rules_from_json('{"unknown": 1}')


def test_draft_uses_only_the_book_and_never_competitor_names():
    draft = build_draft(ctx(), RULES)
    listing = draft.listing
    assert listing.title == "Backyard Pond Care" and listing.author == "Sam Lee"
    assert listing.categories == ["Gardening > Ponds", "Gardening > Water"]
    assert listing.paperback_price is None and listing.kindle_price is None  # fewer than 3 competitor prices
    text = " ".join([listing.description, *listing.keywords]).lower()
    for name in ("koi keeper", "rival writer", "water gardens made easy"):
        assert name not in text
    assert not listing.rights_checklist and not listing.ai_checklist and not listing.description_confirmed
    assert draft.notes


def test_draft_suggests_median_prices_with_enough_competitors():
    more = ctx().competitors + (CompetitorInfo("Fourth", None, None, 1999, True, False),)
    listing = build_draft(ctx(competitors=more), RULES).listing
    assert listing.paperback_price == pytest.approx(14.99)  # median of 12.99, 14.99, 19.99
