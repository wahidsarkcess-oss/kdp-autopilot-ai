import csv
import io
import json

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import ScoreFactor
from kdp_autopilot.research.csv_import import parse_competitor_csv
from kdp_autopilot.research.reports import render_competitors_csv, render_json, render_markdown, report_filename
from kdp_autopilot.research.schemas import CompetitorInput, EvidenceInput
from kdp_autopilot.research.scoring import DISCLAIMER
from kdp_autopilot.services import opportunities, research
from tests.factories import NOW, fake_asin


def _populated(session_factory, score=True):
    with session_scope(session_factory) as s:
        niche_id = research.create_niche(s, "Synthetic | niche", "A made-up niche").id
        for i in range(4):
            research.save_competitor(s, niche_id, CompetitorInput(
                title=f"Synthetic {i}", asin=fake_asin(60 + i), price_usd="12.50", review_count=50 * (i + 1),
                best_sellers_rank=30_000 + i, book_format="paperback", rating=4.0))
        research.save_competitor(s, niche_id, CompetitorInput(title="=HYPERLINK(\"http://x\")"))
        research.add_evidence(s, niche_id, EvidenceInput(factor=ScoreFactor.CONTENT_GAPS, rating=5,
                                                         note="Synthetic gap note", source_url="https://example.org/a"))
        if score:
            opportunities.run_scoring(s, niche_id)
        return niche_id


def test_markdown_report_contents(session_factory):
    niche_id = _populated(session_factory)
    with session_scope(session_factory) as s:
        data = opportunities.build_report_data(s, niche_id, now=NOW)
    md = render_markdown(data)
    assert md.startswith("# Research report: Synthetic | niche")
    assert "## Opportunity score" in md and "Recommendation:" in md and "Research freshness" in md
    assert "| Estimated reader demand | 25% |" in md
    assert "NOT_EVALUABLE" in md  # unscored factors are shown, not hidden
    assert "## Competitors (5)" in md and "Synthetic gap note" in md and "https://example.org/a" in md
    assert "| unknown |" in md  # unknown values are labelled, not zero
    assert DISCLAIMER in md


def test_unscored_niche_report(session_factory):
    niche_id = _populated(session_factory, score=False)
    with session_scope(session_factory) as s:
        md = render_markdown(opportunities.build_report_data(s, niche_id, now=NOW))
    assert "Not scored yet." in md


def test_competitor_csv_round_trips_through_the_importer_and_blocks_formulas(session_factory):
    niche_id = _populated(session_factory)
    with session_scope(session_factory) as s:
        data = opportunities.build_report_data(s, niche_id, now=NOW)
    text = render_competitors_csv(data.competitors)
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == 5
    formula_row = next(r for r in rows if "HYPERLINK" in r["title"])
    assert formula_row["title"].startswith("'=")
    assert formula_row["price_usd"] == "" and formula_row["best_sellers_rank"] == ""
    preview = parse_competitor_csv("export.csv", text.encode())
    assert len(preview.valid_rows) == 5 and not preview.errors


def test_json_report_is_valid(session_factory):
    niche_id = _populated(session_factory)
    with session_scope(session_factory) as s:
        payload = json.loads(render_json(opportunities.build_report_data(s, niche_id, now=NOW)))
    assert payload["niche"] == "Synthetic | niche"
    assert payload["opportunity_score"]["factors"][0]["factor"] == "READER_DEMAND"
    assert len(payload["competitors"]) == 5 and payload["disclaimer"] == DISCLAIMER


def test_report_filename_is_safe():
    assert report_filename("../Nurse / NCLEX: prep", "md", NOW) == "research-nurse-nclex-prep-20261201.md"
    assert report_filename("///", "csv", NOW) == "research-niche-20261201.csv"
