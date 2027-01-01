"""Claim verification, contradictions between chapters and reference matching (v0.15). Synthetic data only."""

from __future__ import annotations

import sqlite3

import pytest
from sqlalchemy import func, select, text

from kdp_autopilot.db.migrations import upgrade_database
from kdp_autopilot.db.models import AuditLog, Chapter, ClaimReview
from kdp_autopilot.db.session import create_db_engine, session_scope
from kdp_autopilot.domain.enums import CheckStatus, RevisionSource
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.quality.text import ChapterText
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import quality as qsvc
from tests.book_data import seed_scored_niche
from tests.phase_db import make_like_v14
from tests.test_book_factory import build_to_briefs, write_all
from tests.test_quality_checks import data

MEDICAL = "Adults should take no more than 4000 mg of paracetamol in one day."
SCIENCE = "Studies show that a small pond doubles the number of frogs in a garden."
STAT = "About 40% of new ponds are built in spring."
ABSOLUTE = "This liner is guaranteed to last a lifetime without a single leak."
PLAIN = "Choose a sunny spot away from large trees and their roots."


def chapter(title: str, *paragraphs: str, position: int = 1) -> ChapterText:
    return ChapterText(position, title, f"# {title}\n\n" + "\n\n".join(paragraphs))


def by_key(result):
    return {c.key: c for c in result.checks}


# --- extraction -------------------------------------------------------------------------------------------------

def test_claims_are_found_with_their_kinds():
    found = qc.extract_claims([chapter("One", MEDICAL, SCIENCE, STAT, ABSOLUTE, PLAIN)])
    kinds = {c.text: set(c.kinds) for c in found}
    assert qc.MEDICAL in kinds[MEDICAL] and qc.SCIENTIFIC in kinds[SCIENCE]
    assert kinds[STAT] == {qc.STATISTIC} and kinds[ABSOLUTE] == {qc.ABSOLUTE}
    assert PLAIN not in kinds
    assert [c.strict for c in found] == [True, True, False, False]


def test_a_gardening_figure_is_not_a_medical_claim():
    found = qc.extract_claims([chapter("One", "Water lilies need 6 hours of sun to flower well.")])
    assert found == []


def test_keys_ignore_case_and_spacing_and_repeats_are_listed_once():
    assert qc.claim_key(MEDICAL) == qc.claim_key("  " + MEDICAL.upper().replace(" ", "   "))
    found = qc.extract_claims([chapter("One", STAT), chapter("Two", STAT, position=2)])
    assert len(found) == 1 and found[0].chapter == "One"


def test_reference_lists_headings_and_code_are_not_claims():
    content = (f"# One\n\n{PLAIN}\n\n```\n{STAT}\n```\n\n## References\n\n"
               "- Smith, J. (2020). 40% of ponds leak. Pond Press.\n")
    assert qc.extract_claims([ChapterText(1, "One", content)]) == []


# --- contradictions --------------------------------------------------------------------------------------------

def test_different_figures_for_the_same_subject_are_reported():
    one = chapter("Planting", "Water lilies need 6 hours of sun each day.")
    two = chapter("Care", "In summer, water lilies need 4 hours of sun at most.", position=2)
    same = chapter("Recap", "Water lilies need 6 hours of sun each day.", position=3)
    found = qc.contradictions([one, two, same])
    assert len(found) == 1
    assert found[0].values == ("6 hours", "4 hours") and found[0].first[0] == "Planting"
    assert "Care" in found[0].describe()
    assert qc.contradictions([one, same]) == []
    assert qc.contradictions([chapter("A", "It is 5 days."), chapter("B", "It is 9 days.", position=2)]) == []


# --- references ------------------------------------------------------------------------------------------------

def test_citations_and_reference_entries_are_matched():
    body = chapter("One", "Ponds cool the air (Smith, 2020). Frogs return each year (Lee & Park, 2019).",
                   "Garcia (2021) counted dragonflies.")
    refs = ChapterText(2, "References", "# References\n\n- Smith, J. (2020). Ponds. Pond Press.\n"
                                        "- Garcia, M. (2021). Dragonflies. Field Books.\n"
                                        "- Brown, A. (2018). Liners. Trade House.\n")
    problems = qc.reference_problems([body, refs])
    assert problems == ["One: (Lee, 2019) has no entry in the reference list",
                        "Reference never cited in the text: - Brown, A. (2018). Liners. Trade House."]
    assert qc.reference_problems([body]) == []  # no list: the citation check reports that separately


def test_reference_problems_show_in_the_citation_check():
    body = chapter("One", "Ponds cool the air (Smith, 2020).")
    refs = ChapterText(2, "References", "# References\n\n- Brown, A. (2018). Liners. Trade House.\n")
    check = by_key(run_quality(data(chapters=[body, refs], toc_titles=["One", "References"])))["citations"]
    assert check.status == CheckStatus.WARNING
    assert any("(Smith, 2020) has no entry" in e for e in check.evidence)


# --- the quality checks ----------------------------------------------------------------------------------------

def test_unverified_medical_or_science_claims_fail_and_block_approval():
    chapters = [chapter("One", MEDICAL, STAT, PLAIN)]
    result = run_quality(data(chapters=chapters, toc_titles=["One"]))
    check = by_key(result)["claims_verified"]
    assert check.status == CheckStatus.FAIL and check.blocks_approval
    assert any("paracetamol" in e for e in check.evidence)
    key = qc.claim_key(MEDICAL)
    after = by_key(run_quality(data(chapters=chapters, toc_titles=["One"], claim_verdicts={key: "VERIFIED"})))
    assert after["claims_verified"].status == CheckStatus.WARNING  # the figure is still open
    done = {key: "VERIFIED", qc.claim_key(STAT): "NOT_A_CLAIM"}
    final = by_key(run_quality(data(chapters=chapters, toc_titles=["One"], claim_verdicts=done)))
    assert final["claims_verified"].status == CheckStatus.PASS


def test_clinical_material_needs_figures_verified_too():
    chapters = [chapter("One", STAT)]
    assert by_key(run_quality(data(chapters=chapters, toc_titles=["One"])))["claims_verified"].status == \
        CheckStatus.WARNING
    clinical = by_key(run_quality(data(chapters=chapters, toc_titles=["One"], clinical=True)))
    assert clinical["claims_verified"].status == CheckStatus.FAIL


def test_contradictions_check():
    chapters = [chapter("A", "Water lilies need 6 hours of sun."),
                chapter("B", "Water lilies need 4 hours of sun.", position=2)]
    check = by_key(run_quality(data(chapters=chapters, toc_titles=["A", "B"])))["contradictions"]
    assert check.status == CheckStatus.WARNING and not check.blocks_approval


# --- verdicts in the database ----------------------------------------------------------------------------------

def _version_with(factory, *texts: str) -> tuple[str, int]:
    niche_id = seed_scored_niche(factory)
    with session_scope(factory) as s:
        pid = bf.create_project(s, niche_id).id
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    with session_scope(factory) as s:
        manuscript = bf.get_project(s, pid).manuscript
        first = s.scalar(select(Chapter).where(Chapter.manuscript_id == manuscript.id).order_by(Chapter.position))
        current = ms.latest_revision(s, first.id).content
        ms.add_revision(s, first.id, current + "\n\n" + "\n\n".join(texts), source=RevisionSource.OWNER_EDIT)
        return pid, ms.create_version(s, manuscript.id).id


def verify(session, version_id: int, key: str, title: str = "National formulary, dosing table, 2026 edition",
           section: str = "Section 4.2, adult dosing table"):
    """Verify a claim the v0.16 way: a library source, marked as checked for this sentence at a page or section."""
    from kdp_autopilot.services import evidence as ev
    source = ev.add_source(session, author_org="National Formulary Committee", title=title, published="2026",
                           locator="https://formulary.example.org/paracetamol", source_type="GUIDELINE")
    row = ev.attach(session, version_id, key, source.id, checked=True, section=section)
    return svc.record_verdict(session, version_id, key, svc.VERIFIED, evidence_id=row.id)


def _new_version(factory, pid: str, replace: tuple[str, str]) -> int:
    with session_scope(factory) as s:
        manuscript = bf.get_project(s, pid).manuscript
        first = s.scalar(select(Chapter).where(Chapter.manuscript_id == manuscript.id).order_by(Chapter.position))
        content = ms.latest_revision(s, first.id).content.replace(*replace)
        ms.add_revision(s, first.id, content, source=RevisionSource.OWNER_EDIT)
        return ms.create_version(s, manuscript.id).id


def test_verdicts_are_checked_recorded_and_follow_unchanged_sentences(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL, STAT)
    key_med, key_stat = qc.claim_key(MEDICAL), qc.claim_key(STAT)
    with session_scope(session_factory) as s:
        version = og_version(s, vid)
        open_keys = {c.claim.key for c in svc.claims_for_version(s, version) if not c.settled}
        assert {key_med, key_stat} <= open_keys
        with pytest.raises(svc.ClaimError, match="Say where you checked"):
            svc.record_verdict(s, vid, key_med, svc.VERIFIED, source="")
        with pytest.raises(svc.ClaimError, match="can't be dismissed"):
            svc.record_verdict(s, vid, key_med, svc.NOT_A_CLAIM, note="just an example")
        with pytest.raises(svc.ClaimError, match="short note"):
            svc.record_verdict(s, vid, key_stat, svc.NOT_A_CLAIM)
        with pytest.raises(svc.ClaimError, match="no verdict to reopen"):
            svc.record_verdict(s, vid, key_stat, svc.REOPENED)
        with pytest.raises(svc.ClaimError, match="not in this manuscript version"):
            svc.record_verdict(s, vid, "0" * 32, svc.VERIFIED, source="Somewhere reliable 2026")
        verify(s, vid, key_med)
        svc.record_verdict(s, vid, key_stat, svc.NOT_A_CLAIM, note="Illustrative, marked as an example")
        assert s.scalar(select(func.count()).select_from(AuditLog).where(
            AuditLog.action == "claim_verdict_recorded")) == 2
    # A new version with the same sentences keeps the verdicts; a reworded sentence asks again.
    vid2 = _new_version(session_factory, pid, (STAT, "About 45% of new ponds are built in spring."))
    with session_scope(session_factory) as s:
        statuses = {c.claim.key: c for c in svc.claims_for_version(s, og_version(s, vid2))}
        assert statuses[key_med].verdict == svc.VERIFIED and key_stat not in statuses
        reworded = qc.claim_key("About 45% of new ponds are built in spring.")
        assert statuses[reworded].verdict is None
        svc.record_verdict(s, vid2, key_med, svc.REOPENED)
        assert {c.claim.key: c for c in svc.claims_for_version(s, og_version(s, vid2))}[key_med].verdict is None
        assert s.scalar(select(func.count()).select_from(ClaimReview)) == 3  # append-only


def og_version(session, version_id):
    from kdp_autopilot.services import originality as og
    return og.get_version(session, version_id)


def test_quality_report_uses_verdicts_and_goes_stale_when_they_change(session_factory, settings):
    pid, vid = _version_with(session_factory, MEDICAL)
    root = settings.resolved_data_dir
    with session_scope(session_factory) as s:
        report = qsvc.run_review(s, vid, files_root=root)
        check = next(c for c in qsvc.report_checks(report) if c["key"] == "claims_verified")
        assert check["status"] == "FAIL" and check["blocks_approval"]
        assert qsvc.stale_reasons(s, report) == []
        verify(s, vid, qc.claim_key(MEDICAL))
        assert "Claim verdicts changed after this report." in qsvc.stale_reasons(s, report)
        fresh = qsvc.run_review(s, vid, files_root=root)
        check = next(c for c in qsvc.report_checks(fresh) if c["key"] == "claims_verified")
        assert check["status"] != "FAIL"


def test_clinical_flag_is_saved_and_audited(session_factory):
    pid, _ = _version_with(session_factory, STAT)
    with session_scope(session_factory) as s:
        assert not svc.is_clinical(s, pid)
        svc.set_clinical(s, pid, True)
        assert svc.is_clinical(s, pid)
        svc.set_clinical(s, pid, False)
        assert not svc.is_clinical(s, pid)


def test_v14_database_upgrades_to_v15_with_the_claims_table(tmp_path, settings):
    db = tmp_path / "v14.db"
    engine = create_db_engine(db)
    upgrade_database(engine, db, tmp_path / "b0")
    engine.dispose()
    con = sqlite3.connect(db)
    make_like_v14(con)
    con.close()
    engine = create_db_engine(db)
    result = upgrade_database(engine, db, tmp_path / "backups")
    assert result.from_version == 14 and result.applied == (15, 16, 17, 18, 19, 20)
    assert any((tmp_path / "backups").iterdir())  # backed up before the change
    with engine.connect() as conn:
        assert conn.execute(text("SELECT count(*) FROM claim_reviews")).scalar() == 0


# --- the Quality Control tab -----------------------------------------------------------------------------------

def test_quality_control_lists_claims_and_saves_a_verdict(tmp_path, monkeypatch):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from kdp_autopilot.config import Settings, reset_settings_cache
    from kdp_autopilot.services.bootstrap import bootstrap

    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    _version_with(ctx.session_factory, MEDICAL)
    script = ("from kdp_autopilot.services.bootstrap import bootstrap\n"
              "from kdp_autopilot.ui import quality_pages\nquality_pages.render_quality_control(bootstrap())\n")
    at = AppTest.from_string(script, default_timeout=60).run()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs][:3] == ["Report", "Claims to verify", "Rights and AI declaration"]
    assert [m.value for m in at.metric][:1] == ["1"]  # one claim must be verified
    key = qc.claim_key(MEDICAL)
    # A health claim can't be dismissed: there is no "not a factual claim" choice and no free-text verdict.
    assert not any(r.key == f"claim_v_{key}" for r in at.radio)
    assert not any(b.label == "Mark verified" for b in at.button)  # nothing checked yet
    # v0.16: attach a new library source, ticked as checked at a page, then mark the claim verified with it.
    next(t for t in at.text_input if t.key == f"claim_new_{key}_author").set_value("National Formulary Committee")
    next(t for t in at.text_input if t.key == f"claim_new_{key}_title").set_value("National formulary")
    next(t for t in at.text_input if t.key == f"claim_new_{key}_published").set_value("2026")
    next(t for t in at.text_input if t.key == f"claim_src_section_{key}").set_value("Section 4.2")
    next(c for c in at.checkbox if c.key == f"claim_src_ok_{key}").check()
    next(b for b in at.button if b.label == "Save source").click().run()
    assert not at.exception, at.exception
    assert any("saved as checked" in m.value for m in at.success)
    next(b for b in at.button if b.label == "Mark verified").click().run()
    assert not at.exception, at.exception
    with session_scope(ctx.session_factory) as s:
        row = s.scalar(select(ClaimReview))
        assert row.verdict == svc.VERIFIED and row.evidence_id is not None
        assert row.source == "National Formulary Committee (2026). National formulary. At: Section 4.2"
    assert [m.value for m in at.metric][:3] == ["0", "0", "1"]
    ctx.engine.dispose()
