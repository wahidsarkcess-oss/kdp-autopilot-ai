"""v0.17.0: the writing check. Right after Claude's chapters are pasted, the app flags what Quality Control would
block, gives a fix prompt for Claude, and puts Claude's fixes in (a new revision before approval, proposed
corrections after). Approval needs the flags fixed or knowingly kept. Synthetic text only."""

from __future__ import annotations

import json

import pytest
from streamlit.testing.v1 import AppTest

from kdp_autopilot.db.models import AuditLog, ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import writing_check as wc
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import corrections as corr
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import quick_book as qb
from kdp_autopilot.services import writing
from tests.test_create_book_ui import SCRIPT, env, ok, widget  # noqa: F401  (env is a fixture)
from tests.test_qc_workspace import page_ctx  # noqa: F401  (fixture)
from tests.test_quick_book import CHAPTER_TITLES, chapter_body, plan, started, write_batch  # noqa: F401

RESEARCH = "Studies show that 80% of garden ponds attract frogs within a year."
MARKED = "Pond liners last about twenty years [SOURCE NEEDED: liner lifespan]."
FIGURE = "A normal adult resting heart rate is 60 to 100 beats per minute."
CASE = "Mr Silva's pond has a pH of 9 and research shows algae grow fast at that level."
BAD = f"{RESEARCH} Pick a sunny spot away from trees.\n{MARKED}\n{FIGURE}"
TEXT = f"# Ponds\n\n## What to do\n\n{BAD}\n\n## Case study\n\n{CASE}\n"


def bad_first(titles):
    first = chapter_body(titles[0]).rstrip() + "\n\n" + BAD + "\n"
    return "\n\n".join([first] + [chapter_body(t) for t in titles[1:]])


def flagged_book(factory, pid):
    plan(factory, pid)
    write_batch(factory, pid, 4, bad_first)
    with session_scope(factory) as s:
        return bf.get_project(s, pid).manuscript.chapters[0].id


# --- the check itself ----------------------------------------------------------------------------

def test_review_flags_what_quality_control_would_block():
    flags = wc.review(TEXT, clinical=False)
    assert [f.sentence for f in flags] == [RESEARCH, MARKED, FIGURE]
    assert [f.marked for f in flags] == [False, True, False]
    assert all(f.reason and f.fix for f in flags)
    # case studies, questions and short lines are not flagged; a sentence with its own citation is not either
    assert CASE not in {f.sentence for f in flags}
    assert wc.review("# A\n\nIs a resting heart rate of 120 normal for adults at rest?\n", clinical=True) == []
    cited = "# A\n\nA normal adult resting heart rate is 60 to 100 beats per minute (Royal College, 2017).\n"
    assert wc.review(cited, clinical=True) == []
    assert qb_safe_text_is_clean()


def qb_safe_text_is_clean() -> bool:
    return wc.review(chapter_body("Choosing the Right Spot"), clinical=True) == []


def test_teaching_sections_include_their_sub_headings():
    text = "# A\n\n## Practice\n\nOne.\n\n### Answers\n\nTwo.\n\n## Next steps\n\nThree.\n"
    parts = {s.heading: s.teaching for s in wc.sections(text)}
    assert parts["Practice"] and parts["Answers"] and not parts["Next steps"]


def test_fix_prompt_lists_the_sentences_and_only_the_authors_sources():
    flags = wc.review(TEXT, clinical=True)
    prompt = wc.fix_prompt("Ponds", flags, ["Royal College of Physicians (2017) NEWS2."], clinical=True)
    assert all(f"FIX {n}: {f.sentence}" in prompt for n, f in enumerate(flags, 1))
    assert "Royal College of Physicians (2017) NEWS2." in prompt and "Never write [SOURCE NEEDED]" in prompt
    assert "none yet (so do not cite anything" in wc.fix_prompt("Ponds", flags, [], clinical=False)


def test_reading_claudes_fixes():
    answer = ("Here are the fixes:\n**FIX 1:** Many garden ponds attract frogs.\nFIX 2: KEEP\n"
              "FIX 3: DELETE\nFIX 3: again\nFIX 9: nothing\n")
    fixes = wc.read_fixes(answer, 3)
    assert fixes.replacements == {1: "Many garden ponds attract frogs.", 3: ""} and fixes.kept == [2]
    assert any("appears twice" in p for p in fixes.problems) and any("FIX 9" in p for p in fixes.problems)
    still = wc.read_fixes("FIX 1: Liners last long [SOURCE NEEDED].", 2)
    assert not still.replacements and any("marker" in p for p in still.problems)
    assert any("No answer for FIX 2" in p for p in still.problems)
    assert any("No 'FIX 1" in p for p in wc.read_fixes("Sure, happy to help!", 2).problems)


def test_applying_fixes_replaces_each_sentence_once():
    flags = wc.review(TEXT, clinical=False)
    fixes = wc.read_fixes("FIX 1: Frogs often find new ponds quickly.\nFIX 2: DELETE\nFIX 3: KEEP", 3)
    wrapped = TEXT.replace("attract frogs", "attract\nfrogs")  # a line break inside the sentence
    text, problems = wc.apply_fixes(wrapped, flags, fixes)
    assert problems == []
    assert "Frogs often find new ponds quickly. Pick a sunny spot" in text
    assert MARKED not in text and FIGURE in text and CASE in text
    twice = TEXT + "\n" + RESEARCH + "\n"
    _, problems = wc.apply_fixes(twice, flags, fixes)
    assert any("more than once" in p for p in problems)


# --- prompts that prevent the mistakes ----------------------------------------------------------

def test_chapter_prompt_lists_the_authors_sources(session_factory, started):  # noqa: F811
    plan(session_factory, started)
    with session_scope(session_factory) as s:
        ids = qb.next_chapter_ids(s, started, 1)
        assert "none added yet" in qb.chapters_request(s, started, ids).prompt
        ev.add_source(s, author_org="Royal College of Physicians", title="National Early Warning Score 2",
                      published="2017", source_type="GUIDELINE")
        prompt = qb.chapters_request(s, started, ids).prompt
        assert "Royal College of Physicians (2017). National Early Warning Score 2." in prompt
        assert "the only ones you may cite" in prompt and "under their own ## headings" in prompt


# --- the service: draft text --------------------------------------------------------------------

def test_fixes_go_into_the_draft_as_a_new_revision(session_factory, started):  # noqa: F811
    cid = flagged_book(session_factory, started)
    with session_scope(session_factory) as s:
        flagged = writing.chapter_flags(s, started)
        assert [c.chapter_id for c in flagged] == [cid] and writing.total_flags(s, started) == 3
        request = writing.fix_request(s, started, cid)
        assert request.sentences == (RESEARCH, MARKED, FIGURE) and "FIX 3:" in request.prompt
        with pytest.raises(writing.WritingCheckError, match="box is empty"):
            writing.apply_fix_answer(s, started, cid, request.sentences, "  ")
        with pytest.raises(writing.WritingCheckError, match="changed since the prompt"):
            writing.apply_fix_answer(s, started, cid, request.sentences[:2], "FIX 1: KEEP")
        before = ms.latest_revision(s, cid).id
        result = writing.apply_fix_answer(
            s, started, cid, request.sentences,
            "FIX 1: Frogs often find a new pond on their own.\nFIX 2: DELETE\nFIX 3: KEEP")
        assert (result.changed, result.kept, result.deleted, result.remaining) == (2, 1, 1, 1)
        revision = ms.latest_revision(s, cid)
        assert revision.id != before and "Writing check" in revision.note
        assert "Frogs often find a new pond on their own." in revision.content and MARKED not in revision.content
        audit = s.query(AuditLog).filter_by(action="writing_check_fixes_applied").one()
        assert json.loads(audit.details)["changed"] == 2
        # nothing but problems: refused, nothing saved
        request = writing.fix_request(s, started, cid)
        with pytest.raises(writing.WritingCheckError, match="No 'FIX 1"):
            writing.apply_fix_answer(s, started, cid, request.sentences, "Sorry, I can't.")


def test_approval_needs_the_flags_fixed_or_knowingly_kept(session_factory, started):  # noqa: F811
    flagged_book(session_factory, started)
    with session_scope(session_factory) as s:
        with pytest.raises(qb.QuickBookError, match="writing check still flags 3"):
            qb.approve_text(s, started, confirmed=True)
        version = qb.approve_text(s, started, confirmed=True, flags_acknowledged=True)
        assert version.locked_at is not None


# --- the service: approved text -----------------------------------------------------------------

def test_after_approval_fixes_become_proposed_corrections(session_factory, started):  # noqa: F811
    cid = flagged_book(session_factory, started)
    with session_scope(session_factory) as s:
        vid = qb.approve_text(s, started, confirmed=True, flags_acknowledged=True).id
        request = writing.fix_request(s, started, cid)
        with pytest.raises(writing.WritingCheckError, match="approved"):
            writing.apply_fix_answer(s, started, cid, request.sentences, "FIX 1: Frogs come.")
        vrequest = writing.fix_request(s, started, cid, version_id=vid)
        result = writing.apply_fix_answer(s, started, cid, vrequest.sentences,
                                          "FIX 1: Frogs often find a new pond on their own.\nFIX 2: "
                                          "Pond liners can last many years.\nFIX 3: KEEP", version_id=vid)
        assert len(result.corrections) == 2 and result.kept == 1
        rows = corr.project_corrections(s, started)
        assert {r.status for r in rows} == {corr.PROPOSED}
        assert {r.finding_kind for r in rows} == {"CLAIM", "CITATION"}
        assert {r.original_text for r in rows} == {RESEARCH, MARKED}
        version = s.get(ManuscriptVersion, vid)
        assert any(MARKED in rev.content for _, rev in ms.version_chapters(s, version) if rev)  # unchanged
        with pytest.raises(writing.WritingCheckError, match="another book"):
            other = qb.start_book(s, topic="Another topic", accept_unscored=True).id
            writing.chapter_flags(s, other, version_id=vid)


# --- the screens --------------------------------------------------------------------------------

def _book_with_flags(ctx):
    with session_scope(ctx.session_factory) as s:
        pid = qb.start_book(s, topic="Small garden ponds", accept_unscored=True).id
        options = qb.PlanOptions(chapters=4, words_per_chapter=300)
        qb.apply_plan(s, pid, qb.plan_request(s, pid, options), _plan(), options=options)
        ids = qb.next_chapter_ids(s, pid, 2)
        qb.apply_chapters(s, pid, ids, qb.chapters_request(s, pid, ids), bad_first(CHAPTER_TITLES[:2]))
    return pid


def _plan():
    from tests.test_quick_book import plan_json
    return plan_json()


def test_create_a_book_flags_right_after_paste_and_holds_the_next_prompt(env):  # noqa: F811
    _book_with_flags(env)
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    assert any("Writing check: 3 sentences in 1 chapter need fixing" in w.value for w in at.warning)
    assert "FIX 1: " + RESEARCH in at.code[0].value
    assert not any(b.label == "Save these chapters" for b in at.button)  # held until fixed or deferred
    widget(at.text_area, "Paste Claude's fixes here").input(
        "FIX 1: Frogs often find a new pond on their own.\nFIX 2: DELETE\nFIX 3: KEEP").run()
    widget(at.button, "Put Claude's fixes in").click().run()
    ok(at)
    assert any("2 sentences fixed, 1 kept" in s.value for s in at.success)
    assert any("Writing check: 1 sentence in 1 chapter needs fixing" in w.value for w in at.warning)
    widget(at.checkbox, "Write the next chapters first; I'll fix these before I approve the text").check().run()
    ok(at)
    assert any(b.label == "Save these chapters" for b in at.button)


def test_approve_step_needs_the_flags_kept_on_purpose(env):  # noqa: F811
    pid = _book_with_flags(env)
    with session_scope(env.session_factory) as s:
        ids = qb.next_chapter_ids(s, pid, 2)
        qb.apply_chapters(s, pid, ids, qb.chapters_request(s, pid, ids),
                          "\n\n".join(chapter_body(t) for t in CHAPTER_TITLES[2:]))
    at = AppTest.from_string(SCRIPT, default_timeout=60).run()
    ok(at)
    assert "Read and approve" in at.get("progress")[0].proto.text
    widget(at.checkbox, "I have read the book and I'm happy with the text").check().run()
    assert widget(at.button, "Approve the text").disabled
    widget(at.checkbox, "I keep the remaining 3 flagged sentence(s) on purpose; I'll verify each with a source "
                        "in Quality Control").check().run()
    widget(at.button, "Approve the text").click().run()
    ok(at)
    with session_scope(env.session_factory) as s:
        assert qb.progress(s, pid).step == qb.STEP_FILES


QC_SCRIPT = """
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import writing_panel
import streamlit as st
writing_panel.render_writing_check(bootstrap(), st.session_state["pid"], version_id=st.session_state["vid"],
                                   prefix="qc")
"""


def test_quality_control_fix_tab_proposes_corrections(env):  # noqa: F811
    pid = _book_with_flags(env)
    with session_scope(env.session_factory) as s:
        ids = qb.next_chapter_ids(s, pid, 2)
        qb.apply_chapters(s, pid, ids, qb.chapters_request(s, pid, ids),
                          "\n\n".join(chapter_body(t) for t in CHAPTER_TITLES[2:]))
        vid = qb.approve_text(s, pid, confirmed=True, flags_acknowledged=True).id
    at = AppTest.from_string(QC_SCRIPT, default_timeout=60)
    at.session_state["pid"], at.session_state["vid"] = pid, vid
    ok(at.run())
    widget(at.text_area, "Paste Claude's fixes here").input("FIX 1: Frogs often find a new pond.").run()
    widget(at.button, "Propose Claude's fixes as corrections").click().run()
    assert not at.exception, at.exception
    assert any("1 correction proposed" in s.value for s in at.success)
    with session_scope(env.session_factory) as s:
        assert [r.status for r in corr.project_corrections(s, pid)] == [corr.PROPOSED]


def test_quality_control_page_has_the_fix_with_claude_tab(page_ctx):  # noqa: F811
    from tests.test_claims import _version_with
    from tests.test_qc_workspace import _page
    _version_with(page_ctx.session_factory, MARKED, "Pick a sunny spot away from tall trees.")
    at = _page()
    assert not at.exception, at.exception
    assert [t.label for t in at.tabs][8] == "Fix and proofread"
    assert any("Writing check: 1 sentence in 1 chapter needs fixing" in w.value for w in at.warning)
    assert any("FIX 1: " + MARKED in c.value for c in at.code)
