"""The life of an issue, exceptions, separate questions, approvals tied to one text, and the report. Real books and the real services.

Approvals, explanations and readings are test data."""

from __future__ import annotations

import io

import pytest
from pypdf import PdfReader

from kdp_autopilot.domain.enums import AssetKind
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import gate
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import second_opinion as so
from kdp_autopilot.verify import model as md
from tests import kdp_flow as kf
from tests.gate_flow import Shelf
from tests.test_publication_gate import approve, checks

ABSENT = "timeline_absent"


@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    return Shelf(tmp_path_factory.mktemp("issues"), ("herbs", "stats", "ferry"))


def issue(w, check: str) -> gate.Issue:
    return next(i for i in w.check().issues if i.problem.check == check)


def reading(w, *found: str, chapters: int | None = None) -> None:
    """One cold reading of the chapters that wait, with these findings."""
    with w.scope() as s:
        job = so.reading_request(s, w.pid)
        assert job is not None and (chapters is None or len(job.chapter_ids) == chapters)
        so.apply_reading(s, w.pid, job.chapter_ids, "\n".join(found) if found else "=== NOTHING FOUND ===")


# --- the novella ----------------------------------------------------------------------------------------------------------------

def test_the_novella_is_stopped_by_its_contradiction_with_both_places(shelf):
    with shelf.copy("ferry") as w:
        r = w.check()
        i = issue(w, ABSENT)
        assert r.status == md.BLOCKED and i.state == gate.OPEN and i.problem.severity == md.BLOCKER
        assert i.problem.chapter and i.problem.other_chapter and i.problem.quote and i.problem.other and i.problem.fix
        quality = next(q for q in r.questions if q.key == gate.QUALITY)
        assert quality.status == md.BLOCKED and "Mrs. Abernathy" in quality.detail
        assert r.made.score.overall <= 49  # good prose does not outweigh it


def test_correcting_either_place_settles_it_and_the_same_check_says_so(shelf):
    with shelf.copy("ferry") as w:
        i = issue(w, ABSENT)
        with w.scope() as s:
            with pytest.raises(gate.GateError, match="may go into your book"):
                gate.correct(s, w.pid, i.key, "x", confirmed=False)
            _, words = gate.passage(s, w.pid, i, other=True)
            done = gate.correct(s, w.pid, i.key, words.replace("on Sunday, over that thing", "tonight, on the last boat"), other=True, confirmed=True, acknowledge_locked=True, files_root=w.root)
        assert done.state == gate.RESOLVED and done.how == "check" and done.number == i.number
        assert "tonight, on the last boat" in w.text(2) and ABSENT not in checks(w.check())


def test_it_comes_back_as_reopened_with_its_number(shelf):
    with shelf.copy("ferry") as w:
        i = issue(w, ABSENT)
        w.change(2, "in the car on Sunday, over that thing", "in the car tonight")
        assert issue(w, ABSENT).state == gate.RESOLVED
        w.change(2, "in the car tonight", "in the car on Sunday, over that thing")
        back = issue(w, ABSENT)
        assert back.state == gate.REOPENED and back.number == i.number and back.again == 1 and w.check().status == md.BLOCKED


# --- an exception is no repair --------------------------------------------------------------------------------------------------------

WHY = "She comes back for the meeting and the last trip, as chapter nine tells."


def test_a_serious_exception_needs_words_a_confirmation_and_stays_visible(shelf):
    with shelf.copy("ferry") as w:
        i = issue(w, ABSENT)
        with w.scope() as s:
            with pytest.raises(gate.GateError, match="why both places are right"):
                gate.accept(s, w.pid, i.key, "ok", confirmed=True)
            with pytest.raises(gate.GateError, match="Tick the box to confirm"):
                gate.accept(s, w.pid, i.key, WHY)
            kept = gate.accept(s, w.pid, i.key, WHY, confirmed=True)
        assert kept.state == gate.EXCEPTION and kept.confirmed and kept.version and kept.closed and kept.id == i.id
        r = w.check()
        assert i.key not in {x.key for x in r.blockers} and [x.id for x in r.explained] == [i.id] and i.id not in {x.id for x in r.fixed}  # kept is not resolved
        with w.scope() as s:
            report = gate.report_markdown(s, w.pid, w.root)
            rows = [x for x in gate.history(s, w.pid) if x[2] == "You kept an issue, with an explanation"]
        assert "## Accepted exceptions (1)" in report and WHY in report and "It was not corrected" in report and i.id in report
        assert len(rows) == 1 and i.id in rows[0][3] and rows[0][0]


def test_an_exception_ends_when_its_words_change(shelf):
    with shelf.copy("ferry") as w:
        i = issue(w, ABSENT)
        with w.scope() as s:
            gate.accept(s, w.pid, i.key, WHY, confirmed=True)
        w.change(0, "\n\n", "\n\nIt was a plain evening, like most of them.\n\n")  # another chapter: nothing to do with it
        assert issue(w, ABSENT).state == gate.EXCEPTION
        w.change(5, "Mrs. Abernathy was in the second row in a hat.", "Mrs. Abernathy was in the third row in a hat.")
        assert issue(w, ABSENT).state == gate.REOPENED


def test_facts_sums_and_safety_need_more_than_a_reason(shelf):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nStudies show that 87% of basil plants die within a week.\n\n")
        i = issue(w, "made_up_authority")
        with w.scope() as s:
            with pytest.raises(gate.GateError, match="what proves it"):
                gate.accept(s, w.pid, i.key, "I remember reading this somewhere.", confirmed=True)
            with pytest.raises(gate.GateError, match="what proves it"):
                gate.accept(s, w.pid, i.key, "I remember reading this somewhere.", confirmed=True, evidence="the internet")
            kept = gate.accept(s, w.pid, i.key, "The study is the one below.", confirmed=True, evidence="Test data: Journal of Pot Plants 12 (2019), page 4")
        assert kept.evidence and kept.needs_proof
        assert not w.check().clear  # the statement itself still needs its source: an exception of the one is none of the other
        facts = next(i for i in w.check().blockers if i.problem.check.startswith("facts_"))
        with w.scope() as s, pytest.raises(gate.GateError, match="only be closed by correcting"):
            gate.accept(s, w.pid, facts.key, "I know that it is right.", confirmed=True, evidence="Test data: my own book, page 2")


# --- what only a reader can find ------------------------------------------------------------------------------------------------------------

PROBLEM = "=== PROBLEM 1 | chapter {n} | {kind} | serious ===\nFIND: {find}\nAND: chapter {m}: {other}\nWHY: The two don't fit.\nFIX: Change one of them.\nNEW: {new}\nON PURPOSE: {meant}"


def reset(w) -> None:
    from kdp_autopilot.services import craft as cr
    from kdp_autopilot.services import verification as vf
    with w.scope() as s:
        cr.write_setting(s, vf.READING + w.pid, None)


def sentence(w, chapter: int, n: int = 2) -> str:
    return " ".join(w.text(chapter).split("\n\n")[n].split()[:10])


def test_a_finding_of_a_reader_is_corrected_first_and_resolved_only_after_a_new_reading(shelf):
    with shelf.copy("herbs") as w:
        reset(w)
        here, there = sentence(w, 1), sentence(w, 4)
        reading(w, PROBLEM.format(n=2, m=5, kind="contradiction", find=here, other=there, new="Quite other words stand here now", meant="no"))
        i = issue(w, "second_read")
        assert (i.state, i.problem.other, i.problem.better) == (gate.OPEN, there, "Quite other words stand here now")
        with w.scope() as s:
            assert gate.reviewed(s, w.pid, i.key).state == gate.IN_PROGRESS
            done = gate.correct(s, w.pid, i.key, "Quite other words stand here now", confirmed=True, acknowledge_locked=True, files_root=w.root)
        assert done.state == gate.CORRECTED and done.id == i.id
        r = w.check()
        assert i.key in {x.key for x in r.blockers} and not r.clear and i.id not in {x.id for x in r.fixed}  # changed words are not proven words
        reading(w, chapters=2)  # the place, and the one it disagreed with
        done = next(x for x in w.check().issues if x.key == i.key)
        assert done.state == gate.RESOLVED and done.how == "reading"


def test_the_author_can_read_the_corrected_place_again_themselves(shelf):
    with shelf.copy("herbs") as w:
        reset(w)
        here = sentence(w, 1)
        reading(w, PROBLEM.format(n=2, m=5, kind="contradiction", find=here, other=sentence(w, 4), new="none", meant="no"))
        i = issue(w, "second_read")
        w.change(1, here, "Something else")
        assert issue(w, "second_read").state == gate.CORRECTED
        with w.scope() as s:
            with pytest.raises(gate.GateError, match="Tick the box"):
                gate.confirm_corrected(s, w.pid, i.key, confirmed=False)
            assert gate.confirm_corrected(s, w.pid, i.key, confirmed=True).state == gate.RESOLVED
        assert next(x for x in w.check().issues if x.key == i.key).how == "you"


def test_a_new_reading_that_forgets_a_finding_does_not_close_it(shelf):
    with shelf.copy("herbs") as w:
        reset(w)
        reading(w, PROBLEM.format(n=2, m=5, kind="contradiction", find=sentence(w, 1), other=sentence(w, 4), new="none", meant="no"))
        i = issue(w, "second_read")
        reset(w)
        reading(w)
        assert issue(w, "second_read").state == gate.OPEN and i.key in {x.key for x in w.check().blockers}


def test_what_may_be_meant_is_a_question_and_no_mistake(shelf):
    with shelf.copy("ferry") as w:
        reset(w)
        here, there = sentence(w, 3), sentence(w, 8)
        reading(w, PROBLEM.format(n=4, m=9, kind="person", find=here, other=there, new="none", meant="maybe, Ivo lies here and the reader learns it later"))
        i = issue(w, "second_read")
        assert i.problem.severity == md.WARNING and i.problem.on_purpose and "or it is meant this way" in i.problem.title
        assert i.key not in {x.key for x in w.check().blockers}
        with w.scope() as s:
            assert gate.accept(s, w.pid, i.key, "Ivo lies to her here; chapter nine tells the truth.").state == gate.EXCEPTION
            assert here in " ".join(w.text(3).split())  # and nothing in the book was changed


def test_the_second_reading_of_a_story_asks_for_places_days_and_promises(shelf):
    with shelf.copy("ferry") as w:
        reset(w)
        with w.scope() as s:
            prompt = so.reading_request(s, w.pid).request.prompt
    for words in ("for every scene its day and place", "person:", "time:", "place:", "story:", "promise", "important object", "ON PURPOSE", "Mysteries, lies, wrong beliefs"):
        assert words in prompt


# --- five questions, and no confusion between them -----------------------------------------------------------------------------------------------

def test_ready_for_the_app_approved_by_the_author_and_ready_to_publish_are_three_things(shelf):
    from kdp_autopilot.services import page_look as pl
    with shelf.copy("herbs") as w:
        r = w.check()
        assert r.status == md.TECHNICALLY_READY and r.label == "Technically ready" and not r.ready
        token = kf.owner_token(w.factory)
        kf.fresh(w.factory, token)
        with w.scope() as s:
            snap = pub.current_items(s, w.pid, w.root)
            pl.mark_looked(s, snap.print_files, snap.page_report.page_count, token, pages=list(range(1, snap.page_report.page_count + 1)), cover=True)
        r = w.check()
        assert r.status == md.AWAITING_APPROVAL and "Only your approval is missing" in r.questions[-1].detail
        with w.scope() as s:
            pub.approve(s, w.pid, token, w.root)
        r = w.check()
        assert r.status == md.READY and r.questions[-2].status == md.AUTHOR_APPROVED and "KDP makes its own review" in r.questions[-1].detail


def test_a_change_after_the_approval_takes_back_only_what_it_touched(shelf):
    with shelf.copy("herbs") as w:
        token = kf.owner_token(w.factory)
        approve(w, token)
        code = w.check().code
        w.change(1, "\n\n", "\n\nA pot of this size needs 3 cups of water on every single day.\n\n")
        r = w.check()
        assert r.status != md.READY and not r.clear and r.code != code
        last = next(a for a in r.approvals if a.what.startswith("The book for publication"))
        text_ = next(a for a in r.approvals if a.what == "The text, by you")

        assert text_.holds is False and r.touched is not None and len(r.touched.changed) == 1 and len(r.touched.same) == 7
        assert any("pot of this size" in x for x in r.touched.facts) and len(r.touched.facts) == 1  # one statement to check, the others keep their word
        with w.scope() as s:
            assert pub.sync(s, w.pid, w.root).invalidated_now
        r = w.check()
        last = next(a for a in r.approvals if a.what.startswith("The book for publication"))
        assert last.holds is False and "manuscript changed" in last.detail and "no longer counts" in next(q for q in r.questions if q.key == gate.APPROVAL).detail
        assert next(a for a in r.approvals if a.what.startswith("The edit")).holds  # a small change leaves the edit alone


def test_files_of_an_older_text_never_pass_for_new_ones(shelf):
    with shelf.copy("herbs") as w:
        token = kf.owner_token(w.factory)
        approve(w, token)
        w.change(1, "\n\n", "\n\nOne more plain sentence for the first pot.\n\n")
        r = w.check()
        files = next(q for q in r.questions if q.key == gate.FILES)
        assert files.status == md.NOT_ASSESSED and "not made from this text" in files.detail and r.build_id is None and not r.made.evidence.files
        with w.scope() as s:
            assert "not made from this text yet" in gate.report_markdown(s, w.pid, w.root)


def test_new_files_of_the_same_text_need_a_new_approval(shelf):
    with shelf.copy("herbs") as w:
        token = kf.owner_token(w.factory)
        approve(w, token)
        with w.scope() as s:
            build = prod.project_builds(s, w.pid)[0]
            first = pub.current_approval(s, w.pid)
            assert pub.approved_items(first)["build"]["files"][AssetKind.INTERIOR_PDF.value] == prod.build_files(build)[AssetKind.INTERIOR_PDF].sha256
            path = prod.absolute_path(w.root, prod.build_files(build)[AssetKind.EPUB]) if hasattr(prod, "absolute_path") else None
        if path is not None:
            path.write_bytes(path.read_bytes() + b"x")
            assert w.check().status == md.BLOCKED
            with w.scope() as s:
                assert pub.sync(s, w.pid, w.root).approval is None


def test_a_high_score_is_no_approval_and_no_answer_to_an_open_question(shelf):
    with shelf.copy("stats") as w:
        high = w.check().made.score.overall
        w.change(5, "third of five values is the median, which is 8.", "third of five values is the median, which is 11.")
        r = w.check()
        answers = {q.key: q.status for q in r.questions}
        assert high >= 80 and r.status == md.BLOCKED and answers[gate.VERIFICATION] == md.BLOCKED and answers[gate.QUALITY] != md.BLOCKED and answers[gate.APPROVAL] == md.AWAITING_APPROVAL


# --- the report ----------------------------------------------------------------------------------------------------------------------------------------

def test_the_report_holds_everything_it_must_and_belongs_to_one_moment(shelf):
    with shelf.copy("herbs") as w:
        r = w.check()
        with w.scope() as s:
            text_ = gate.report_markdown(s, w.pid, w.root)
            pdf = gate.report_pdf(s, w.pid, w.root)
        for words in ("| Title |", "| Kind of book |", "| Shop categories |", "approved version 1", "| Overall score |", "| Your approval | Awaiting author approval |", "| Statements to check |", "| Confirmed by a person |",
                      "| Supported by an opened source, read by Claude only |", "| Contradicted by a source |", "| Not settled yet |", "| Accepted exceptions |", "| Verified resolved |", "| Serious problems |", "## Ten scores", "## The files", "## History",
                      "**Next:**", "Nobody at Amazon has seen this book", f"Report {r.code}"):
            assert words in text_, words
        assert text_.count("| Partly checked |") + text_.count("| Limited verification |") + text_.count("| Checked by the app |") == 10
        pages = PdfReader(io.BytesIO(pdf)).pages
        flat = " ".join(" ".join(p.extract_text() for p in pages).split())
        assert len(pages) >= 4 and r.code in flat and "Human verified" in flat and "Technically ready" in flat
        w.change(1, "\n\n", "\n\nOne more plain sentence for the first pot.\n\n")
        assert w.check().code != r.code  # so the old report can't pass for a new one


def test_each_score_says_who_looked_and_who_did_not(shelf):
    with shelf.copy("herbs") as w:
        score = w.check().made.score
    assert all(c.checked_by.startswith("Looked at by") for c in score.categories if c.judged)
    assert "proofreader" in score.category("editorial").checked_by and "a plagiarism service" in score.category("originality").checked_by and "a person (" in score.category("accuracy").checked_by
    assert "not an independent proofreading" in " ".join(score.category("editorial").limits) and "no proof that nobody else wrote the same" in " ".join(score.category("originality").limits)


def test_the_list_of_approved_chapters(shelf):
    with shelf.copy("herbs") as w:
        w.change(1, "\n\n", "\n\nOne more plain sentence for the first pot.\n\n")
        with w.scope() as s:
            version, same, changed = el.approved_chapters(s, bf.get_project(s, w.pid))
            assert version.version_no == 1 and len(same) == 7 and len(changed) == 1


def test_the_pdf_report_sets_details_under_their_point_and_keeps_names():
    import io

    from pypdf import PdfReader

    from kdp_autopilot.bookcraft.score import _small
    from kdp_autopilot.production.report_pdf import render_report_pdf
    text = "# Report\n\n| | |\n|---|---|\n| Title | A book |\n\n## What stops it\n\n- **KDP-001. Must fix**\n  - Where: chapter 3\n  - Status: open\n- **KDP-002. Must fix**\n"
    page = PdfReader(io.BytesIO(render_report_pdf(text, title="Report"))).pages[0]
    left = {}
    page.extract_text(visitor_text=lambda t, cm, tm, *_: left.setdefault(t.strip()[:9], cm[4] + tm[4]) if t.strip() else None)
    assert left["Where: ch"] > left["KDP-001. "] == left["KDP-002. "] and left["Where: ch"] == left["Status: o"]
    assert [_small(x) for x in ("Mrs. Abernathy is away", "PDF pages are right", "Ivo Brandt is older", "The answer is wrong")] == [
        "Mrs. Abernathy is away", "PDF pages are right", "Ivo Brandt is older", "the answer is wrong"]
