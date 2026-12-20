"""Book templates: workbook and clinical structures that guide the plan and chapter prompts."""

from __future__ import annotations

import pytest
from streamlit.testing.v1 import AppTest
from sqlalchemy import select

from kdp_autopilot.db.models import AuditLog
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import templates as tpl
from tests.test_create_book_ui import SCRIPT, env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_quick_book import CHAPTER_TITLES, plan_json


def start(factory) -> str:
    with session_scope(factory) as s:
        return qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id


def plan(factory, pid, template=None):
    options = qb.PlanOptions(chapters=len(CHAPTER_TITLES), words_per_chapter=500, template=template)
    with session_scope(factory) as s:
        request = qb.plan_request(s, pid, options)
        qb.apply_plan(s, pid, request, plan_json(), options=options)
    return request


def test_catalogue_has_the_asked_for_templates():
    keys = {t.key for t in tpl.TEMPLATES}
    assert {"educational_workbook", "nursing_clinical", "practice_exercises", "case_studies",
            "assessment_checklists"} <= keys
    nursing = tpl.BY_KEY["nursing_clinical"]
    assert nursing.clinical and "Competency checklist" in nursing.parts and "Answer key" in nursing.back_matter
    assert all(not t.clinical for t in tpl.TEMPLATES if t.key != "nursing_clinical")
    with pytest.raises(ValueError):
        tpl.template("novel")


def test_template_guides_the_plan_and_every_chapter_prompt(session_factory):
    pid = start(session_factory)
    request = plan(session_factory, pid, "educational_workbook")
    assert "Template: Educational workbook" in request.prompt and "Practice exercises" in request.prompt
    assert "Answer key" in request.prompt
    with session_scope(session_factory) as s:
        assert tpl.template_for(s, pid).key == "educational_workbook"
        ids = qb.next_chapter_ids(s, pid, 1)
        prompt = qb.chapters_request(s, pid, ids).prompt
    assert "## sections, in this order: Learning objectives" in prompt


def test_clinical_template_turns_on_the_strict_claim_check(session_factory):
    pid = start(session_factory)
    with session_scope(session_factory) as s:
        assert not claims_svc.is_clinical(s, pid)
    request = plan(session_factory, pid, "nursing_clinical")
    # v0.17.0: a clinical book cites only the author's sources and otherwise points to local policy, instead of
    # marking every clinical statement [SOURCE NEEDED] (which filled a real manuscript with unsourced figures).
    assert "never invent a dose" in request.prompt and "do not write [SOURCE NEEDED]" in request.prompt
    with session_scope(session_factory) as s:
        assert claims_svc.is_clinical(s, pid)
        prompt = qb.chapters_request(s, pid, qb.next_chapter_ids(s, pid, 1)).prompt
        assert "organisation's policies" in prompt and "do not write [SOURCE NEEDED]" in prompt
        assert "The author's sources: none added yet" in prompt
        audits = [a.action for a in s.scalars(select(AuditLog).where(AuditLog.entity_id == pid))]
    assert "book_template_chosen" in audits


def test_planning_again_without_a_template_clears_it_but_keeps_the_clinical_flag(session_factory):
    pid = start(session_factory)
    plan(session_factory, pid, "nursing_clinical")
    plan(session_factory, pid, None)
    with session_scope(session_factory) as s:
        assert tpl.template_for(s, pid) is None
        assert claims_svc.is_clinical(s, pid)  # the stricter check is never turned off by a template
        prompt = qb.chapters_request(s, pid, qb.next_chapter_ids(s, pid, 1)).prompt
    assert "## sections, in this order" not in prompt


def test_books_without_a_template_get_the_same_prompts_as_before(session_factory):
    pid = start(session_factory)
    options = qb.PlanOptions(chapters=4, words_per_chapter=500)
    with session_scope(session_factory) as s:
        request = qb.plan_request(s, pid, options)
    assert "Template:" not in request.prompt


def test_plan_step_offers_the_templates_and_warns_for_clinical(env):  # noqa: F811  (the imported fixture)
    start(env.session_factory)
    at = ok(AppTest.from_string(SCRIPT, default_timeout=60).run())
    box = widget(at.selectbox, "Structure")
    assert box.value is None
    box.set_value("nursing_clinical").run()
    ok(at)
    assert any("Clinical material" in w.value for w in at.warning)
    prompt = at.code[0].value
    assert "Template: Nursing clinical skills manual" in prompt and "Competency checklist" in prompt
