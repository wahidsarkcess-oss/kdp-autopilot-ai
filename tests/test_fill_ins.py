"""v0.20.3: fill-ins left for the author to replace ("[KDP-assigned ISBN]", "[Year]", "[Publisher]") are caught
wherever text is checked, and can't reach an approved book. Synthetic text only, no network."""

from __future__ import annotations

from dataclasses import replace

import pytest
import streamlit as st

from kdp_autopilot.config import Settings, reset_settings_cache
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import CheckStatus, RevisionSource
from kdp_autopilot.factory import chapter_checks
from kdp_autopilot.factory.chapter_checks import validate_chapter
from kdp_autopilot.factory.guards import check_text, find_placeholders
from kdp_autopilot.quality import checks as quality_checks
from kdp_autopilot.quality.checks import run_quality
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services.bootstrap import bootstrap
from kdp_autopilot.ui import open_items
from kdp_autopilot.ui.quality_pages import fix_hint
from tests import kdp_flow as kf
from tests.quality_data import clean_chapters
from tests.test_book_factory import build_to_briefs, write_all
from tests.test_production_services import DESIGN, build, design_id, locked_version
from tests.test_quality_checks import by_key, data

LEFT_IN = (
    "ISBN placeholder: [KDP-assigned ISBN]", "Copyright © [Year] by the author.", "Published by [Publisher].",
    "[ISBN to come]", "ISBN: 978-1-XXXX-XXXX-X", "Copyright © 20XX Sample Author.", "© YEAR Sample Author.",
    "[Book Title]", "[Copyright holder]", "[Pen Name]", "[Author Name]", "Visit [website] for more.",
    "Write to [email address].", "[XXXX]", "As shown in [Author, Year].", "[Edition]", "Only [Price].",
)
MEANT = (  # brackets and words a finished book can contain
    "[Two years later] the bear woke.", "See [12] and the quote [sic].", "[x] Done  [ ] Not yet",
    "A fact [SOURCE NEEDED].", "[Visit our website](https://example.com) for printables.", "![cover](cover.png)",
    "Dear [Name], thank you.", "Date: [Date]", "The year is 20XX in this story.", "The copyright year is shown.",
    "Trace the [big circle] slowly.", "[Note to parents: go slowly, one page a day, and praise every try]",
    "An ISBN expert explains.", "Size [XXL] only.", "[The bear growls]", "Write the year you were born.",
    "[Translated from the first draft by the author]",  # a long aside, even if it ends on a fill-in word
)


@pytest.mark.parametrize("text", LEFT_IN)
def test_fill_ins_are_found(text):
    assert find_placeholders(text), text


@pytest.mark.parametrize("text", MEANT)
def test_meant_text_is_left_alone(text):
    assert find_placeholders(text) == [], text


def test_the_owner_sees_what_was_found():
    assert find_placeholders("ISBN placeholder: [KDP-assigned ISBN]") == ["ISBN placeholder", "[KDP-assigned ISBN]"]
    assert find_placeholders("© [Year] [Author Name], [Year]") == ["[Author Name]", "[Year]"]  # each once


def test_claude_is_asked_not_to_write_them():
    from kdp_autopilot.factory import prompts

    assert "never leave a fill-in such as [Year], [Publisher] or [KDP-assigned ISBN]" in prompts.SYSTEM_RULES
    assert "the app adds the copyright page" in prompts.SYSTEM_RULES


def test_a_pasted_answer_with_a_fill_in_is_refused_and_a_saved_chapter_fails():
    text = "# Welcome\n\nTrace each line slowly.\n\nISBN placeholder: [KDP-assigned ISBN]\n"
    assert any(f.blocking and "[KDP-assigned ISBN]" in f.message for f in check_text(text))
    check = next(c for c in validate_chapter(text, title="Welcome", target_words=None, points=[])
                 if c.name == "No placeholders or AI remarks")
    assert check.status == CheckStatus.FAIL and "[KDP-assigned ISBN]" in check.detail


def test_the_quality_report_names_the_chapter():
    chapters = clean_chapters()
    chapters[1] = replace(chapters[1], content=chapters[1].content + "\n\nISBN placeholder: [KDP-assigned ISBN]\n")
    policy = by_key(run_quality(data(chapters=chapters)))["content_policy"]
    assert policy.status == CheckStatus.FAIL
    assert policy.evidence[0] == f"Placeholder text in '{chapters[1].title}': ISBN placeholder, [KDP-assigned ISBN]"
    assert policy.detail.startswith(f"Content that KDP would reject: Placeholder text in '{chapters[1].title}'")
    hint = fix_hint(policy.to_dict())
    assert "Manuscript Editor" in hint and "Cover Studio, Extra copyright page lines" in hint
    assert chapters[1].title.split()[0] in hint
    assert by_key(run_quality(data()))["content_policy"].status != CheckStatus.FAIL  # the clean book still passes


def test_the_open_items_send_a_placeholder_to_the_manuscript_editor():
    for item in ("Placeholder text in 'Your KDP listing': [Year]. Delete it in the Manuscript Editor.",
                 "KDP content policy screen: FAIL. Content that KDP would reject: Placeholder text in 'Welcome': "
                 "[Year]. Rule-based screen; it is not KDP's own review."):
        fix = open_items.fix_for(item)
        assert (fix.page, fix.label) == ("manuscript-editor", "Delete it in the Manuscript Editor"), item


# --- the approval gate and Cover Studio -------------------------------------------------------------------

@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("KDP_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("KDP_ENVIRONMENT", "test")
    monkeypatch.chdir(tmp_path)
    reset_settings_cache()
    st.cache_resource.clear()
    ctx = bootstrap(Settings(environment="test", data_dir=tmp_path / "data"))
    yield ctx
    ctx.engine.dispose()


def _book_saved_before_the_rule(env, monkeypatch) -> tuple[str, int]:
    """An approved book whose first chapter still says "[KDP-assigned ISBN]", saved, approved and checked while
    the app did not know that wording (the checks are blinded for the set-up only)."""
    factory, root = env.session_factory, env.settings.resolved_data_dir
    with monkeypatch.context() as blind:
        blind.setattr(chapter_checks, "find_placeholders", lambda text: [])
        blind.setattr(quality_checks, "find_placeholders", lambda text: [])
        pid = kf.new_project(factory)
        build_to_briefs(factory, pid)
        write_all(factory, pid)
        with session_scope(factory) as s:
            manuscript = bf.get_project(s, pid).manuscript
            chapter = manuscript.chapters[0]
            text = ms.latest_revision(s, chapter.id).content
            ms.add_revision(s, chapter.id, text + "\n\nISBN placeholder: [KDP-assigned ISBN]",
                            source=RevisionSource.OWNER_EDIT)
            vid = ms.create_version(s, manuscript.id).id
            ms.lock_version(s, vid)
        build(factory, root, vid, design_id(factory, pid), copyright_holder=DESIGN.author)
        kf.declare(factory, pid)
        kf.save_listing(factory, root, pid)
        kf.review(factory, root, vid)  # the old checks pass, and the report is reviewed
    return pid, vid


def test_a_report_made_before_the_rule_cannot_let_a_fill_in_through(env, monkeypatch):
    pid, _ = _book_saved_before_the_rule(env, monkeypatch)
    with session_scope(env.session_factory) as s:
        gate = qc.readiness(s, pid)
        problems = pub.current_items(s, pid, env.settings.resolved_data_dir).problems
    assert not gate.ready
    lines = [r for r in gate.reasons if "Placeholder text in" in r]
    assert len(lines) == 1 and lines[0].endswith("ISBN placeholder, [KDP-assigned ISBN]. Delete it in the "
                                                  "Manuscript Editor.")
    assert lines[0] in problems
    assert open_items.fix_for(lines[0]).page == "manuscript-editor"


def test_a_fresh_report_says_it_once(env, monkeypatch):
    pid, vid = _book_saved_before_the_rule(env, monkeypatch)
    with session_scope(env.session_factory) as s:
        qc.run_review(s, vid, files_root=env.settings.resolved_data_dir)  # the checks now see the fill-in
        gate = qc.readiness(s, pid)
    assert [r for r in gate.reasons if "Placeholder text in" in r] == [
        next(r for r in gate.reasons if r.startswith("KDP content policy screen: FAIL."))]


def test_cover_studio_refuses_a_fill_in_on_the_copyright_page(env):
    factory, root = env.session_factory, env.settings.resolved_data_dir
    pid = kf.new_project(factory)
    vid = locked_version(factory, pid)
    did = design_id(factory, pid)
    with pytest.raises(prod.ProductionError, match=r"copyright page lines still have a placeholder: \[ISBN to come\]"):
        build(factory, root, vid, did, copyright_extra="ISBN: [ISBN to come]")
    with pytest.raises(prod.ProductionError, match="placeholder"):
        build(factory, root, vid, did, copyright_holder="[Author Name]")
    assert build(factory, root, vid, did, copyright_extra="ISBN: 979-8-0000000-0-0\nFirst edition")
