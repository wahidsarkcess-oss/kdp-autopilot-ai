"""Originality Guard and Quality Control services against a real temporary SQLite database."""

from __future__ import annotations

import json

import pytest
import sqlalchemy.exc
from sqlalchemy import text

from kdp_autopilot.ai.ollama import OllamaOptions, OllamaProvider
from kdp_autopilot.db.models import (
    AuditLog,
    ComplianceDeclaration,
    OriginalityFinding,
    Project,
    QualityReport,
)
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    AIDisclosure,
    CheckStatus,
    ComparisonRights,
    FindingResolution,
    FindingSeverity,
    OriginalityCheck,
    PublicationStatus,
    QualityCategory,
    RightsBasis,
)
from kdp_autopilot.quality import checks as quality_checks
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import quality as qc
from tests.book_data import seed_scored_niche
from tests.test_book_factory import build_to_briefs, write_all

PUBLIC_DOMAIN = ("The old pond keeper walked slowly along the stone edge every morning and counted the lilies "
                 "before the sun rose over the quiet water of the valley farm. " * 3)


@pytest.fixture
def project_id(session_factory):
    niche_id = seed_scored_niche(session_factory)
    with session_scope(session_factory) as s:
        return bf.create_project(s, niche_id).id


def locked_version(factory, pid) -> int:
    build_to_briefs(factory, pid)
    write_all(factory, pid)
    with session_scope(factory) as s:
        version = ms.create_version(s, bf.get_project(s, pid).manuscript.id)
        ms.lock_version(s, version.id)
        return version.id


def declare(factory, pid, ai_text=AIDisclosure.AI_GENERATED, rights=RightsBasis.OWN_ORIGINAL):
    with session_scope(factory) as s:
        return qc.record_declaration(s, pid, rights_basis=rights, ai_text=ai_text, ai_images=AIDisclosure.NONE,
                                     ai_translation=AIDisclosure.NONE).id


def status(factory, pid):
    with session_scope(factory) as s:
        return s.get(Project, pid).status


def chapter_body(factory, version_id, index=0) -> str:
    with session_scope(factory) as s:
        version = og.get_version(s, version_id)
        return [rev.content for _, rev in ms.version_chapters(s, version)][index]


# --- comparison library and settings ----------------------------------------------------------

def test_comparison_library_validates_and_audits(session_factory):
    with session_scope(session_factory) as s:
        doc = og.add_comparison_document(s, title="Old pond essay", text=PUBLIC_DOMAIN,
                                         rights=ComparisonRights.PUBLIC_DOMAIN, author="Anonymous")
        assert doc.word_count > 20 and len(doc.content_hash) == 64
        with pytest.raises(og.OriginalityError, match="already"):
            og.add_comparison_document(s, title="Again", text=PUBLIC_DOMAIN, rights=ComparisonRights.OWN_WORK)
        with pytest.raises(og.OriginalityError, match="20 words"):
            og.add_comparison_document(s, title="Short", text="too short", rights=ComparisonRights.OWN_WORK)
        with pytest.raises(og.OriginalityError, match="title"):
            og.add_comparison_document(s, title=" ", text=PUBLIC_DOMAIN + " x", rights=ComparisonRights.OWN_WORK)
        with pytest.raises(og.OriginalityError, match="Only"):
            og.add_comparison_upload(s, "essay.pdf", b"%PDF", title=None, rights=ComparisonRights.OWN_WORK)
        up = og.add_comparison_upload(s, "../my notes.txt", ("my own words " * 30).encode(), title=None,
                                      rights=ComparisonRights.OWN_WORK)
        assert "/" not in up.title
        assert [d.id for d in og.list_comparison_documents(s)] == [up.id, doc.id]
        og.delete_comparison_document(s, doc.id)
        assert [d.id for d in og.list_comparison_documents(s)] == [up.id]
        actions = [a.action for a in s.query(AuditLog).all()]
        assert actions.count("comparison_document_added") == 2 and "comparison_document_deleted" in actions


def test_watchlist_allowlist_and_embedding_settings(session_factory):
    with session_scope(session_factory) as s:
        assert og.load_watchlist(s) == []
        assert og.save_watchlist(s, "Pondzilla\nAquaKing, Pondzilla\n\n") == ["Pondzilla", "AquaKing"]
        assert og.load_watchlist(s) == ["Pondzilla", "AquaKing"]
        with pytest.raises(og.OriginalityError, match="longer"):
            og.save_watchlist(s, "x" * 101)
        assert qc.save_spelling_allowlist(s, "Koi\nnymphaea") == ["koi", "nymphaea"]
        assert qc.load_spelling_allowlist(s) == ["koi", "nymphaea"]
        assert og.load_embedding_options(s) == og.EmbeddingOptions()
        with pytest.raises(og.OriginalityError, match="model"):
            og.save_embedding_options(s, og.EmbeddingOptions(enabled=True))
        og.save_embedding_options(s, og.EmbeddingOptions(enabled=True, model="nomic-embed-text"))
        assert og.load_embedding_options(s).model == "nomic-embed-text"
    with pytest.raises(ValueError):
        og.EmbeddingOptions(model="bad model; rm")


# --- running reviews and the gate ---------------------------------------------------------------

def test_clean_book_reaches_quality_review_but_never_ready(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    assert status(session_factory, project_id) == PublicationStatus.CONTENT_COMPLETE
    with session_scope(session_factory) as s:
        gate = qc.readiness(s, project_id)
        assert not gate.ready and "Run the originality review" in gate.reasons[0]
        report = og.run_review(s, vid)
        assert report.version_hash == og.get_version(s, vid).content_hash
        checks = {c["check"]: c["status"] for c in og.report_checks(report)}
        assert checks[OriginalityCheck.PHRASE_MATCHING.value] == "NOT_EVALUABLE"  # no comparison material
        assert checks[OriginalityCheck.TITLE_MATCHING.value] == "PASS"
        assert checks[OriginalityCheck.EMBEDDING_SIMILARITY.value] == "NOT_EVALUABLE"
        assert not og.open_findings(report, blocking=True)
    assert status(session_factory, project_id) == PublicationStatus.QUALITY_REVIEW
    declare(session_factory, project_id)
    with session_scope(session_factory) as s:
        quality = qc.run_review(s, vid)
        by_key = {c["key"]: c for c in qc.report_checks(quality)}
        assert by_key["ai_disclosure"]["status"] == "PASS"
        assert all(c["status"] == "NOT_EVALUABLE" for c in qc.report_checks(quality)
                   if c["category"] == QualityCategory.FORMATTING.value)
        assert quality.formatting_status == CheckStatus.NOT_EVALUABLE
        og.mark_reviewed(s, og.latest_report(s, vid).id, note="Read every check.")
        with pytest.raises(qc.QualityError, match="out of date"):
            qc.mark_reviewed(s, quality.id, confirmed=True)
        quality = qc.run_review(s, vid)
        with pytest.raises(qc.QualityError, match="Confirm"):
            qc.mark_reviewed(s, quality.id, confirmed=False)
        qc.mark_reviewed(s, quality.id, confirmed=True, note="Facts checked by me.")
        gate = qc.readiness(s, project_id)
        assert not gate.ready
        assert any("Page dimensions" in r or "Phase 5" in r for r in gate.reasons)
        assert any("description" in r.lower() for r in gate.reasons)
    assert status(session_factory, project_id) == PublicationStatus.QUALITY_REVIEW


def test_gate_can_pass_once_later_phase_checks_exist(session_factory, project_id, monkeypatch):
    """Proves the gate logic: with formatting and listing checks passing, a reviewed book is ready."""
    def passing(category, key):
        return quality_checks.QualityCheck(category, key, key, CheckStatus.PASS, "stub for test")

    monkeypatch.setattr(quality_checks, "formatting_checks",
                        lambda data: [passing(QualityCategory.FORMATTING, "format")])
    monkeypatch.setattr(quality_checks, "check_listing_metadata",
                        lambda data: passing(QualityCategory.COMPLIANCE, "listing"))
    monkeypatch.setattr(quality_checks, "check_description",
                        lambda data: passing(QualityCategory.COMPLIANCE, "description"))
    vid = locked_version(session_factory, project_id)
    declare(session_factory, project_id)
    with session_scope(session_factory) as s:
        report = og.run_review(s, vid)
        og.mark_reviewed(s, report.id)
        quality = qc.run_review(s, vid)
        assert not qc.blockers(quality), qc.blockers(quality)
        assert not qc.readiness(s, project_id).ready
        qc.mark_reviewed(s, quality.id, confirmed=True)
        assert qc.readiness(s, project_id).ready
    assert status(session_factory, project_id) == PublicationStatus.READY_FOR_APPROVAL


def test_serious_finding_blocks_until_dismissed_with_note(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    copied = chapter_body(session_factory, vid)
    with session_scope(session_factory) as s:
        og.add_comparison_document(s, title="Quoted magazine article", text=copied,
                                   rights=ComparisonRights.SHORT_EXCERPT)
        report = og.run_review(s, vid)
        serious = og.open_findings(report, blocking=True)
        phrase = [f for f in serious if f.check_key == OriginalityCheck.PHRASE_MATCHING]
        assert phrase and all(f.severity == FindingSeverity.SERIOUS for f in serious)
        evidence = json.loads(phrase[0].evidence_json)
        assert evidence["source"] == "Quoted magazine article" and evidence["excerpt"]
        assert report.overall_status == CheckStatus.FAIL
        finding_id = phrase[0].id
        others = [f.id for f in serious if f.id != finding_id]
    assert status(session_factory, project_id) == PublicationStatus.QUALITY_FAILED
    declare(session_factory, project_id)
    with session_scope(session_factory) as s:
        quality = qc.run_review(s, vid)
        by_key = {c["key"]: c for c in qc.report_checks(quality)}
        assert by_key["ip_risk"]["status"] == "FAIL" and by_key["rights"]["status"] == "FAIL"
        gate = qc.readiness(s, project_id)
        assert any("serious originality finding" in r for r in gate.reasons)
        with pytest.raises(og.OriginalityError, match="at least"):
            og.dismiss_finding(s, finding_id, "fine")
        og.dismiss_finding(s, finding_id, "This is my own article; I hold the rights to it.")
        assert qc.readiness(s, project_id).failed == bool(others)
        for other in others:
            og.dismiss_finding(s, other, "This is my own article; I hold the rights to it.")
        with pytest.raises(og.OriginalityError, match="already"):
            og.dismiss_finding(s, finding_id, "This is my own article; I hold the rights to it.")
        finding = s.get(OriginalityFinding, finding_id)
        assert finding.resolution == FindingResolution.DISMISSED and finding.resolved_by == "owner"
        assert "originality_finding_dismissed" in [a.action for a in s.query(AuditLog).all()]
        assert any("changed after this report" in r for r in qc.stale_reasons(s, quality))
    assert status(session_factory, project_id) == PublicationStatus.QUALITY_REVIEW


def test_finding_resolution_needs_a_note_in_the_database(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    copied = chapter_body(session_factory, vid)
    with session_scope(session_factory) as s:
        og.add_comparison_document(s, title="Excerpt", text=copied, rights=ComparisonRights.SHORT_EXCERPT)
        fid = og.open_findings(og.run_review(s, vid), blocking=True)[0].id
    with pytest.raises(sqlalchemy.exc.IntegrityError):
        with session_scope(session_factory) as s:
            s.execute(text("UPDATE originality_findings SET resolution='DISMISSED' WHERE id=:i"), {"i": fid})


def test_compliance_declarations_are_append_only(session_factory, project_id):
    first = declare(session_factory, project_id, ai_text=AIDisclosure.NONE)
    second = declare(session_factory, project_id)
    with session_scope(session_factory) as s:
        assert qc.latest_declaration(s, project_id).id == second
        assert s.query(ComplianceDeclaration).count() == 2
    for sql in ("UPDATE compliance_declarations SET ai_text='NONE' WHERE id=:i",
                "DELETE FROM compliance_declarations WHERE id=:i"):
        with pytest.raises(sqlalchemy.exc.DatabaseError, match="append-only"):
            with session_scope(session_factory) as s:
                s.execute(text(sql), {"i": first})


def test_ai_text_not_declared_fails_compliance(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    declare(session_factory, project_id, ai_text=AIDisclosure.NONE)
    with session_scope(session_factory) as s:
        quality = qc.run_review(s, vid)
        by_key = {c["key"]: c for c in qc.report_checks(quality)}
        assert by_key["ai_disclosure"]["status"] == "FAIL" and "manual claude" in by_key["ai_disclosure"]["detail"]
        assert quality.compliance_status == CheckStatus.FAIL
    assert status(session_factory, project_id) == PublicationStatus.QUALITY_FAILED


def test_missing_declaration_is_never_a_pass(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    with session_scope(session_factory) as s:
        quality = qc.run_review(s, vid)
        by_key = {c["key"]: c for c in qc.report_checks(quality)}
        assert by_key["rights"]["status"] == by_key["ai_disclosure"]["status"] == "NOT_EVALUABLE"
        assert by_key["rights"]["blocks_approval"] and by_key["ip_risk"]["status"] == "NOT_EVALUABLE"


def test_reviews_run_on_drafts_without_changing_status(session_factory, project_id):
    build_to_briefs(session_factory, project_id)
    write_all(session_factory, project_id)
    with session_scope(session_factory) as s:
        version = ms.create_version(s, bf.get_project(s, project_id).manuscript.id)
        og.run_review(s, version.id)
        qc.run_review(s, version.id)
        gate = qc.readiness(s, project_id)
        assert "Approve the newest manuscript version" in gate.reasons[0]
    assert status(session_factory, project_id) == PublicationStatus.CONTENT_IN_PROGRESS


def test_only_newest_report_can_be_reviewed(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    with session_scope(session_factory) as s:
        old = og.run_review(s, vid)
        og.run_review(s, vid)
        with pytest.raises(og.OriginalityError, match="newer"):
            og.mark_reviewed(s, old.id)


def test_other_projects_and_titles_are_compared(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    niche_id = seed_scored_niche(session_factory, "Second synthetic niche")
    with session_scope(session_factory) as s:
        other = bf.create_project(s, niche_id).id
    build_to_briefs(session_factory, other)
    write_all(session_factory, other)
    with session_scope(session_factory) as s:
        ms.create_version(s, bf.get_project(s, other).manuscript.id)
        report = og.run_review(s, vid)
        checks = {c["check"]: c for c in og.report_checks(report)}
        assert checks[OriginalityCheck.PHRASE_MATCHING.value]["status"] != "NOT_EVALUABLE"
        kinds = {f.check_key for f in report.findings}
        assert OriginalityCheck.TITLE_MATCHING in kinds  # both books chose the same title
        assert OriginalityCheck.PHRASE_MATCHING in kinds or OriginalityCheck.INTERNAL_SIMILARITY in kinds
        assert json.loads(report.settings_json)["other_books"] == 1


def test_optional_ollama_embeddings(session_factory, project_id):
    calls = []

    def transport(method, url, body, timeout):
        calls.append((url, body))
        return 200, json.dumps({"embeddings": [[1.0, 0.0] for _ in body["input"]]}).encode()

    provider = OllamaProvider("http://localhost:11434", OllamaOptions(model="nomic-embed-text"), transport=transport)
    vid = locked_version(session_factory, project_id)
    with session_scope(session_factory) as s:
        og.add_comparison_document(s, title="My older notes", text=PUBLIC_DOMAIN, rights=ComparisonRights.OWN_WORK)
        report = og.run_review(s, vid, embedder=provider.embed)
        checks = {c["check"]: c for c in og.report_checks(report)}
        assert checks[OriginalityCheck.EMBEDDING_SIMILARITY.value]["status"] == "WARNING"
        assert calls and calls[0][0].endswith("/api/embed") and calls[0][1]["model"] == "nomic-embed-text"

        def broken(texts):
            raise RuntimeError("model not found")

        report = og.run_review(s, vid, embedder=broken)
        checks = {c["check"]: c for c in og.report_checks(report)}
        assert checks[OriginalityCheck.EMBEDDING_SIMILARITY.value]["status"] == "NOT_EVALUABLE"


def test_embed_rejects_bad_replies():
    def transport(method, url, body, timeout):
        return 200, json.dumps({"embeddings": [[1.0]]}).encode()

    provider = OllamaProvider("http://localhost:11434", OllamaOptions(model="m"), transport=transport)
    with pytest.raises(Exception, match="unexpected shape"):
        provider.embed(["a", "b"])
    assert provider.embed([]) == []


def test_report_bundle_and_markdown(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    declare(session_factory, project_id)
    with session_scope(session_factory) as s:
        og.run_review(s, vid)
        qc.run_review(s, vid)
        bundle = qc.report_bundle(s, vid)
        json.dumps(bundle)
        assert bundle["ready_for_approval"] is False and bundle["open_reasons"]
        assert "not legal advice" in bundle["notice"]
        md = qc.bundle_markdown(bundle)
        assert md.startswith("# Quality and originality report") and "### Formatting" in md
        assert "not legal advice" in md


def test_status_ignores_projects_outside_quality_stage(session_factory, project_id):
    vid = locked_version(session_factory, project_id)
    with session_scope(session_factory) as s:
        s.get(Project, project_id).status = PublicationStatus.ON_HOLD
        og.run_review(s, vid)
        assert s.get(Project, project_id).status == PublicationStatus.ON_HOLD
        assert s.query(QualityReport).count() == 0
