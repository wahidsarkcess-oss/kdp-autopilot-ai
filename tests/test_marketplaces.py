"""Phase B: research by Amazon store (prices in the store's own currency, never converted)."""

import sqlite3
from datetime import datetime, timezone

import pytest
from sqlalchemy import text

from kdp_autopilot.db.session import create_db_engine
from kdp_autopilot.db.migrations import LATEST_VERSION, upgrade_database
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import BookFormat, BsrStore, ScoreFactor
from kdp_autopilot.research import bestseller_paste as paste
from kdp_autopilot.research.csv_import import parse_competitor_csv
from kdp_autopilot.research.marketplaces import MARKETPLACES, format_money, get_marketplace
from kdp_autopilot.research.schemas import CompetitorInput
from kdp_autopilot.research.scoring import CompetitorObservation
from kdp_autopilot.services import opportunities, research
from tests.factories import csv_bytes, fake_asin

NOW = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)

DE_LIST = """Bestseller in Pflege
#1
Pflege Heute
Synthetische Autorin
4,7 von 5 Sternen
1.234
Taschenbuch
24,99 €
Amazon Bestseller-Rang: Nr. 12.345 in Bücher
#2
Lernkarten Pflege
Anna Muster
4,2 von 5 Sternen
88
Kindle Ausgabe
9,99 €
Nr. 456 in Kindle-Shop
#3
Prüfungswissen
Max Beispiel
4,5 von 5 Sternen
2.345
Gebundenes Buch
39,00 €
"""

UK_LIST = """Best Sellers in Nursing
#1
Synthetic Book A
Jo Smith
4.6 out of 5 stars
1,200
Paperback
£12.99
#2
Synthetic Book B
Al Lee
4.1 out of 5 stars
30
Kindle Edition
$3.99
"""


def test_every_store_has_a_currency_and_hosts():
    assert set(MARKETPLACES) == {"amazon.com", "amazon.co.uk", "amazon.ca", "amazon.com.au", "amazon.de",
                                 "amazon.fr", "amazon.es", "amazon.it"}
    assert get_marketplace("www.amazon.de").currency == "EUR"
    assert get_marketplace(None).domain == "amazon.com" and get_marketplace("nonsense").domain == "amazon.com"
    assert get_marketplace("amazon.co.uk").name == "Amazon.co.uk"
    assert "www.amazon.fr" in get_marketplace("amazon.fr").hosts


def test_money_is_shown_in_its_own_currency():
    assert format_money(1499, "USD") == "$14.99"
    assert format_money(799, "GBP") == "£7.99"
    assert format_money(1450, "CAD") == "CA$14.50"
    assert format_money(1299, "EUR") == "12,99 €"
    assert format_money(500, "JPY") == "5.00 JPY"
    assert format_money(None, "USD") is None


def test_german_list_reads_euros_comma_ratings_and_local_ranks():
    preview = paste.parse_bestseller_paste(DE_LIST, "amazon.de")
    assert preview.marketplace == "amazon.de"
    assert preview.list_name == "Bestseller in Pflege" and preview.category == "Pflege"
    first, second, third = preview.books
    assert (first.rating, first.rating_count, str(first.price_usd)) == (4.7, 1234, "24.99")
    assert first.book_format == BookFormat.PAPERBACK
    assert (first.overall_bsr, first.bsr_store) == (12345, BsrStore.BOOKS)
    assert (second.book_format, second.overall_bsr, second.bsr_store) == (BookFormat.KINDLE, 456,
                                                                           BsrStore.KINDLE_STORE)
    assert third.book_format == BookFormat.HARDCOVER and str(third.price_usd) == "39.00"
    lines = paste.summarize_books(preview.books, "EUR").lines()
    assert any("9,99 € to 39,00 €" in line for line in lines)


def test_prices_in_another_currency_are_left_out_with_the_store_named():
    uk = paste.parse_bestseller_paste(UK_LIST, "amazon.co.uk")
    assert str(uk.books[0].price_usd) == "12.99" and not uk.books[0].problems
    assert uk.books[1].price_usd is None
    assert any("not in pounds" in p and "Amazon.co.uk" in p for p in uk.books[1].problems)
    us = paste.parse_bestseller_paste(UK_LIST)
    assert us.books[0].price_usd is None and str(us.books[1].price_usd) == "3.99"


def test_rows_from_a_store_carry_its_currency():
    preview = paste.parse_bestseller_paste(DE_LIST, "amazon.de")
    items, problems, _ = paste.rows_to_inputs(paste.preview_rows(preview), preview=preview, category="Pflege",
                                              captured_at=NOW)
    assert not problems
    assert {item.currency for _, item in items} == {"EUR"}
    assert {item.marketplace for _, item in items} == {"amazon.de"}


def test_only_the_first_fifty_books_are_ticked():
    blocks = "".join(f"#{i}\nSynthetic title {i}\nAuthor {i}\n4.5 out of 5 stars\n{100 + i}\nPaperback\n$9.99\n"
                     for i in range(1, 61))
    preview = paste.parse_bestseller_paste(blocks)
    rows = paste.preview_rows(preview)
    assert len(rows) == 60
    assert sum(1 for r in rows if r[paste.COL_KEEP]) == paste.KEEP_LIMIT == 50
    assert not rows[50][paste.COL_KEEP]
    assert any("first 50 are ticked" in w for w in preview.warnings)


def test_csv_uses_the_store_and_refuses_other_currencies():
    data = csv_bytes([
        {"title": "Synthetic 1", "price": "12,50", "currency": "EUR"},
        {"title": "Synthetic 2", "price": "9.99", "currency": "USD"},
    ])
    preview = parse_competitor_csv("de.csv", data, "amazon.de")
    assert [str(i.price_usd) for _, i in preview.valid_rows] == ["12.50"]
    assert preview.valid_rows[0][1].currency == "EUR"
    assert len(preview.errors) == 1 and "never converted" in preview.errors[0].message


def test_niche_store_and_category(session_factory):
    with session_scope(session_factory) as s:
        niche = research.create_niche(s, "Synthetic Pflege", marketplace="amazon.de",
                                      category_name="Bücher > Medizin > Pflege")
        nid = niche.id
        assert research.niche_marketplace(s, nid) == "amazon.de"
        with pytest.raises(research.ResearchError):
            research.create_niche(s, "Synthetic bad store", marketplace="amazon.xyz")
    with session_scope(session_factory) as s:
        research.update_niche_market(s, nid, marketplace="amazon.fr", category_name="Livres")
        assert research.get_niche(s, nid).category_name == "Livres"
        research.update_niche_market(s, nid, marketplace="amazon.de", category_name="Pflege")
        research.save_competitor(s, nid, CompetitorInput(marketplace="amazon.de", title="Synthetic", price_usd="9,99"))
    with session_scope(session_factory) as s:
        with pytest.raises(research.ResearchError, match="no books|never converted|has books"):
            research.update_niche_market(s, nid, marketplace="amazon.com", category_name="Pflege")
        research.update_niche_market(s, nid, marketplace="amazon.de", category_name="Krankenpflege")
        assert research.get_niche(s, nid).category_name == "Krankenpflege"


def test_books_from_another_store_are_refused(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic US niche").id
        with pytest.raises(research.ResearchError, match="amazon.co.uk|Amazon.co.uk"):
            research.save_competitor(s, nid, CompetitorInput(marketplace="amazon.co.uk", title="Synthetic"))


def test_euro_prices_are_kept_but_not_scored_against_dollar_bands(session_factory):
    with session_scope(session_factory) as s:
        nid = research.create_niche(s, "Synthetic euro niche", marketplace="amazon.de").id
        for i in range(4):
            research.save_competitor(s, nid, CompetitorInput(
                marketplace="amazon.de", title=f"Synthetic {i}", asin=fake_asin(400 + i), price_usd="14,99",
                book_format=BookFormat.PAPERBACK, captured_at=NOW))
        comps, _ = opportunities.gather_inputs(s, nid)
        assert {c.currency for c in comps} == {"EUR"}
        _, result = opportunities.run_scoring(s, nid)
    pricing = next(f for f in result.factors if f.factor == ScoreFactor.PRICING)
    assert pricing.score is None
    assert any("EUR" in e and "US dollars" in e for e in pricing.evidence)
    assert any("Pricing note" in m for m in pricing.missing)


def test_dollar_observations_still_score_prices():
    obs = CompetitorObservation(title="x", captured_at=NOW, price_cents=999)
    assert obs.currency == "USD"


def _make_v11_database(path, settings):
    from tests.phase_db import make_like_v11
    engine = create_db_engine(path)
    upgrade_database(engine, path, settings.backup_dir)
    engine.dispose()
    with sqlite3.connect(path) as con:
        make_like_v11(con)
        con.execute("INSERT INTO niches (id, name, marketplace, created_at, updated_at) "
                    "VALUES (1, 'v11 niche', 'amazon.com', '2026-12-01', '2026-12-01')")


def test_upgrade_v11_to_v12_adds_the_category_and_keeps_niches(tmp_path, settings):
    db = tmp_path / "v11.db"
    _make_v11_database(db, settings)
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert LATEST_VERSION == 20 and result.from_version == 11 and result.applied == (12, 13, 14, 15, 16, 17, 18, 19, 20)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT name, marketplace, category_name FROM niches")).one() == (
            "v11 niche", "amazon.com", None)
    engine.dispose()


def test_v11_upgrade_matches_a_fresh_database(tmp_path, settings):
    from tests.test_migrations import _describe
    db = tmp_path / "v11.db"
    _make_v11_database(db, settings)
    upgraded = create_db_engine(db)
    upgrade_database(upgraded, db, tmp_path / "backups")
    fresh_path = tmp_path / "fresh.db"
    fresh = create_db_engine(fresh_path)
    upgrade_database(fresh, fresh_path, tmp_path / "b2")
    assert _describe(upgraded) == _describe(fresh)
    upgraded.dispose()
    fresh.dispose()
