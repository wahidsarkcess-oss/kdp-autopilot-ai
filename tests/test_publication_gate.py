"""The publication gate on whole books: each test breaks one thing in a finished book and asks the app's own services."""

from __future__ import annotations

import pytest

from kdp_autopilot.domain.enums import AssetKind, CheckStatus, PublicationStatus
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import epubcheck as ec
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import gate
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import page_look as pl
from kdp_autopilot.services import production as prod
from kdp_autopilot.services import publishing as pub
from kdp_autopilot.services import quality as qc
from kdp_autopilot.services import verification as vf
from kdp_autopilot.verify import model as md
from tests import kdp_flow as kf
from tests.gate_flow import confirm, Shelf, finish


@pytest.fixture(scope="module")
def shelf(tmp_path_factory):
    return Shelf(tmp_path_factory.mktemp("gate"), ("herbs", "stats", "otter"))


def checks(report: gate.GateReport) -> set[str]:
    return {i.problem.check for i in report.blockers}


def approve(w, token):
    """Look through every page, confirm the password, approve."""
    kf.fresh(w.factory, token)
    with w.scope() as s:
        snap = pub.current_items(s, w.pid, w.root)
        assert not snap.problems, snap.problems
        pl.mark_looked(s, snap.print_files, snap.page_report.page_count, token, pages=list(range(1, snap.page_report.page_count + 1)), cover=True)
    with w.scope() as s:
        return pub.approve(s, w.pid, token, w.root).id


# --- a book that is ready ------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", ["herbs", "stats", "otter"])
def test_a_finished_book_reaches_final_approval(shelf, name):
    with shelf.copy(name) as w:
        r = w.check()
        assert r.status == md.TECHNICALLY_READY and r.clear and not r.ready and not r.blockers and not r.steps, (r.label, [i.problem.title for i in r.blockers], [p.title for p in r.steps])
        assert [q.status for q in r.questions] == [md.PASSED] * 4 + [md.AWAITING_APPROVAL, md.TECHNICALLY_READY]  # a good check is no approval
        assert w.reasons() == []
        assert {k: v.ok for k, v in r.made.evidence.files.items()} == {"pdf": True, "epub": True, "docx": True}
        token = kf.owner_token(w.factory)
        approve(w, token)
        with w.scope() as s:
            approval = pub.current_approval(s, w.pid)
            stamp = pub.approved_items(approval)["verification"]
            assert stamp["text"] == approval.manuscript_hash and set(stamp["files"]) == {"pdf", "epub", "docx"}
            assert pub.sync(s, w.pid, w.root).approval is not None
        r = w.check()
        assert r.status == md.READY and r.ready and [q.status for q in r.questions] == [md.PASSED] * 4 + [md.AUTHOR_APPROVED, md.READY]
        assert kf.status(w.factory, w.pid) == PublicationStatus.OWNER_APPROVED


def test_no_score_is_perfect_and_every_one_says_what_it_rests_on(shelf):
    with shelf.copy("stats") as w:
        score = w.check().made.score
    assert all(c.score < 100 for c in score.categories if c.key != "publishing")
    assert all(c.evidence and c.confidence != md.NONE for c in score.categories)
    originality = score.category("originality")
    assert originality.confidence == md.LIMITED and originality.score <= 85 and "other people's books" in " ".join(originality.limits)
    assert score.category("accuracy").confidence == md.PARTLY


# --- a high score is not enough ---------------------------------------------------------------------------------------------------

def test_a_high_score_with_a_critical_blocker_is_blocked(shelf):
    with shelf.copy("herbs") as w:
        before = w.check().made.score.overall
        assert before >= 80
        path = _file(w, AssetKind.INTERIOR_PDF)
        path.write_bytes(path.read_bytes()[:-2000])
        r = w.check()
        assert r.status == md.BLOCKED and "file_changed" in checks(r)
        quality = next(c for c in r.made.score.categories if c.key == "content")
        assert quality.score >= 80  # the text is as good as it was; the book is still not ready
        with w.scope() as s:
            assert any("changed on disk" in p for p in pub.current_items(s, w.pid, w.root).problems)


def test_a_high_score_without_the_rights_declaration_is_not_ready(session_factory, settings):
    pid = finish(session_factory, settings.resolved_data_dir, "herbs", declared=False)
    from kdp_autopilot.db.session import session_scope
    with session_scope(session_factory) as s:
        r = gate.check(s, pid, settings.resolved_data_dir)
        assert r.made.score.category("content").score >= 80
        assert r.status == md.BLOCKED
        assert {p.requirement for p in r.steps if p.severity == md.BLOCKER} >= {md.RIGHTS, md.AI_USE}
        shop = r.made.score.category("publishing")
        assert shop.score <= 40 and shop.confidence == md.UNVERIFIED
        assert {q.key: q.status for q in r.questions}[gate.COMPLIANCE] == md.BLOCKED
        assert any("declaration" in p for p in pub.current_items(s, pid, settings.resolved_data_dir).problems)


def test_an_incomplete_manuscript_is_in_progress(session_factory, settings):
    from kdp_autopilot.db.session import session_scope
    from tests.test_editorial import begin, write
    pid = begin(session_factory)
    write(session_factory, pid, count=2)
    with session_scope(session_factory) as s:
        r = gate.check(s, pid, settings.resolved_data_dir)
        assert r.status == md.IN_PROGRESS and any(p.check == "step_write" for p in r.steps)
        assert any(i.problem.requirement == md.SECTIONS for i in r.blockers)
        assert qc.readiness(s, pid).ready is False


def test_a_chapter_that_lost_its_end_is_a_blocker(shelf):
    with shelf.copy("herbs") as w:
        text = w.text(2)
        w.change(2, text[len(text) // 5:], "\n\nHere is what you do next:")
        r = w.check()
        assert {"chapter_thin", "chapter_abrupt"} & checks(r) and r.status == md.BLOCKED


# --- facts and sums ------------------------------------------------------------------------------------------------------------------

def test_a_claim_nobody_looked_up_waits_and_holds_accuracy_down(shelf):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nBasil was brought to Europe by Marco Polo in 1295 and contains more iron than beef.\n\n")
        r = w.check()
        issue = next(i for i in r.blockers if i.problem.check == "facts_waiting")
        assert "Marco Polo" in " ".join(issue.problem.items) and len(issue.problem.items) == 1  # the others stay looked up
        accuracy = r.made.score.category("accuracy")
        assert accuracy.confidence == md.UNVERIFIED and accuracy.score <= 75
        assert any("nobody has looked up to the end" in x for x in w.reasons())
        key = next(s.key for s in r.made.evidence.waiting)
        with w.scope() as s:
            with pytest.raises(rec.RecordError, match="which source you read"):
                rec.read_by_person(s, w.pid, key, rec.SUPPORTS, rec.make_source(name="looked it up"), confirmed=True)
            confirm(s, w.pid, key)
        assert "facts_waiting" not in checks(w.check())


def test_a_made_up_authority_is_a_blocker_until_it_is_named_or_gone(shelf):
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nStudies show that 87% of basil plants die within a week.\n\n")
        r = w.check()
        assert r.status == md.BLOCKED and "made_up_authority" in checks(r)


def test_a_wrong_answer_in_the_key_is_found_and_closes_only_when_it_is_right(shelf):
    with shelf.copy("stats") as w:
        w.change(5, "third of five values is the median, which is 8.", "third of five values is the median, which is 11.")
        r = w.check()
        issue = next(i for i in r.blockers if i.problem.check == "answer_wrong")
        assert r.status == md.BLOCKED and "11" in issue.problem.quote and issue.problem.chapter
        assert r.made.score.category("accuracy").score <= 35 and r.made.score.overall <= 49
        with w.scope() as s:
            looked = gate.reviewed(s, w.pid, issue.key)
            assert looked.status == gate.OPEN and looked.reviewed  # looking at it closes nothing
        w.change(5, "which is 11.", "which is 8.")
        r = w.check()
        closed = next(i for i in r.issues if i.key == issue.key)
        assert closed.status == gate.FIXED and closed.auto and closed.number == issue.number


def test_a_sum_the_app_cannot_do_waits_for_a_person(shelf):
    with shelf.copy("stats") as w:
        w.change(5, "480 ÷ 40 = 12", "480 ÷ 40 = 12 names")  # another answer: what was said about the old one no longer counts
        r = w.check()
        assert "answers_by_hand" in checks(r) and r.made.score.category("accuracy").confidence == md.UNVERIFIED
        with w.scope() as s:
            keys = [e.key for e in r.made.evidence.sums_by_hand]
            with pytest.raises(gate.GateError):
                gate.confirm_answers(s, w.pid, keys, confirmed=False)
            assert gate.confirm_answers(s, w.pid, keys, confirmed=True) == 1
        assert "answers_by_hand" not in checks(w.check())


# --- pictures and figures ---------------------------------------------------------------------------------------------------------------

def test_a_missing_picture_and_a_changed_one_are_blockers(shelf):
    from kdp_autopilot.services import book_factory as bf
    from kdp_autopilot.services import book_pictures as bp
    from tests.test_sample_books import BLUE
    with shelf.copy("otter") as w:
        with w.scope() as s:
            project = bf.get_project(s, w.pid)
            cid = project.manuscript.chapters[4].id
            bp.save_drawing(s, w.root, project, cid, BLUE.format(x=333))
        r = w.check()
        assert "file_old_picture" in checks(r) and r.status == md.BLOCKED
        with w.scope() as s:
            bp.remove(s, w.pid, cid)
        r = w.check()
        assert "pictures_there" in checks(r)
        assert any(i.problem.requirement == md.PICTURES for i in r.blockers)


def test_a_reference_to_a_figure_that_is_not_there_is_a_blocker(shelf):
    with shelf.copy("stats") as w:
        w.change(1, "\n\n", "\n\nFigure 2.9 shows the same data as a circle.\n\n")
        w.again("stats")
        r = w.check()
        issue = next(i for i in r.blockers if i.problem.check == "pdf_figure_reference")
        assert "Figure 2.9" in issue.problem.title and issue.problem.page


# --- approvals belong to one text ---------------------------------------------------------------------------------------------------------

def test_a_changed_chapter_takes_back_only_what_it_touches(shelf):
    with shelf.copy("herbs") as w:
        token = kf.owner_token(w.factory)
        approve(w, token)
        w.change(1, "\n\n", "\n\nA new sentence that nobody has read yet stands here.\n\n")
        r = w.check()
        assert r.version_no is None and r.status != md.READY and any(p.check == "step_approve" for p in r.steps)
        stages = {x.number: x for x in r.made.stages}
        assert stages[4].done and "words changed since" in stages[4].detail  # one sentence: the edit still counts, and says so
        assert not stages[7].done and "7 of 8 chapters are as you approved them" in stages[7].detail
        assert not stages[8].done
        assert not any(i.problem.check == "facts_waiting" for i in r.blockers)  # what was looked up stays looked up
        with w.scope() as s:
            result = pub.sync(s, w.pid, w.root)
            assert result.invalidated_now and pub.current_approval(s, w.pid) is None
        with pytest.raises(pub.PublishingError), w.scope() as s:
            auth.confirm_password(s, token, kf.PASSWORD)
            pub.approve(s, w.pid, token, w.root)


def test_a_chapter_changed_much_after_its_edit_needs_a_new_edit(shelf):
    with shelf.copy("herbs") as w:
        words = " ".join(f"Then the {x} pot is turned a little toward the window and left there until the soil feels dry." for x in
                         "first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth".split())
        w.change(2, "\n\n", f"\n\n{words}\n\n")
        r = w.check()
        assert any(p.check == "step_edit" and p.title.startswith("1 chapter") for p in r.steps)
        content = r.made.score.category("content")
        assert content.score <= 70 and content.confidence == md.LIMITED
        assert r.made.read_share < 0.95


def test_a_file_changed_after_approval_cancels_the_approval(shelf):
    with shelf.copy("herbs") as w:
        token = kf.owner_token(w.factory)
        approve(w, token)
        path = _file(w, AssetKind.EPUB)
        path.write_bytes(path.read_bytes() + b"x")
        with w.scope() as s:
            assert any("changed on disk" in x for x in pub.sync(s, w.pid, w.root).invalidated_now)


def test_an_approval_from_before_stays_valid(shelf):
    import hashlib
    import json

    from sqlalchemy import text
    with shelf.copy("herbs") as w:
        approve(w, kf.owner_token(w.factory))
        with w.scope() as s:  # as v0.37 wrote it: no word about the check behind it
            items = json.loads(pub.current_approval(s, w.pid).approved_items_json)
            items.pop("verification")
            raw = json.dumps(items, sort_keys=True, separators=(",", ":"))
            for name, in s.execute(text("select name from sqlite_master where type='trigger' and tbl_name='publication_approvals'")).all():
                s.execute(text(f"drop trigger {name}"))
            s.execute(text("update publication_approvals set approved_items_json=:a, fingerprint=:b"), {"a": raw, "b": hashlib.sha256(raw.encode()).hexdigest()})
        with w.scope() as s:
            assert pub.sync(s, w.pid, w.root).approval is not None
        r = w.check()
        assert r.status == md.READY and r.ready and [q.status for q in r.questions] == [md.PASSED] * 4 + [md.AUTHOR_APPROVED, md.READY]


# --- the files --------------------------------------------------------------------------------------------------------------------------------

def _file(w, kind):
    with w.scope() as s:
        build = prod.project_builds(s, w.pid)[0]
        return prod.asset_path(w.root, prod.build_files(build)[kind])


def _swap(w, kind, data: bytes) -> None:
    """Another file under the same record, as if the app itself had written it wrongly."""
    import hashlib
    with w.scope() as s:
        asset = prod.build_files(prod.project_builds(s, w.pid)[0])[kind]
        prod.asset_path(w.root, asset).write_bytes(data)
        asset.sha256, asset.size_bytes = hashlib.sha256(data).hexdigest(), len(data)


@pytest.fixture
def writable_assets(monkeypatch):
    """Stored files never change in the app; the database refuses it. These tests need a wrong file on record."""
    from sqlalchemy import text

    def open_up(w):
        with w.scope() as s:
            for name, in s.execute(text("select name from sqlite_master where type='trigger' and tbl_name='assets'")).all():
                s.execute(text(f"drop trigger {name}"))
    return open_up


def test_a_pdf_that_is_not_the_approved_text_fails(shelf, writable_assets):
    from io import BytesIO

    from pypdf import PdfReader, PdfWriter
    with shelf.copy("herbs") as w:
        writable_assets(w)
        reader, writer = PdfReader(str(_file(w, AssetKind.INTERIOR_PDF))), PdfWriter()
        for i, page in enumerate(reader.pages):
            if i != 7:  # one page is lost
                writer.add_page(page)
        out = BytesIO()
        writer.write(out)
        _swap(w, AssetKind.INTERIOR_PDF, out.getvalue())
        r = w.check()
        assert r.status == md.BLOCKED and not r.made.evidence.files["pdf"].ok
        assert {"pdf_text_missing"} & checks(r)
        assert r.made.evidence.files["epub"].ok  # the other files are judged by themselves
        assert r.made.score.category("publishing").score <= 40


def test_a_broken_pdf_epub_and_word_file_are_each_reported(shelf, writable_assets):
    with shelf.copy("herbs") as w:
        writable_assets(w)
        for kind in (AssetKind.INTERIOR_PDF, AssetKind.EPUB, AssetKind.MANUSCRIPT_DOCX):
            _swap(w, kind, b"this is not a book")
        assert {"pdf_unreadable", "epub_unreadable", "docx_unreadable"} <= checks(w.check())


def test_without_epubcheck_the_report_says_so_and_never_that_it_passed(shelf):
    with shelf.copy("herbs") as w:
        r = w.check()
        epub = r.made.evidence.files["epub"]
        assert epub.ok and any("EPUBCheck" in x and "not run" in x for x in epub.limits)
        assert not r.made.evidence.basis.epubcheck
        assert r.made.score.category("publishing").score <= 95
        with w.scope() as s:
            text = gate.report_markdown(s, w.pid, w.root)
            assert "EPUBCheck, the official test for EPUB files, was not run" in text and "EPUBCheck: passed" not in text
            # A report that could not be read is no result.
            build = prod.project_builds(s, w.pid)[0]
            vf.keep_epubcheck(s, build, ec.EpubcheckResult(CheckStatus.NOT_EVALUABLE, "empty"))
            assert vf.epubcheck(s, build) == {}
            vf.keep_epubcheck(s, build, ec.EpubcheckResult(CheckStatus.FAIL, "EPUBCheck found 1 error.", "5.1", ("Error: x",)))
        r = w.check()
        assert "epub_epubcheck" in checks(r) and r.status == md.BLOCKED
        with w.scope() as s:
            vf.keep_epubcheck(s, prod.project_builds(s, w.pid)[0], ec.EpubcheckResult(CheckStatus.PASS, "EPUBCheck 5.1 found no errors or warnings in this exact EPUB.", "5.1"))
        assert w.check().made.evidence.basis.epubcheck


# --- warnings, explanations and the list -------------------------------------------------------------------------------------------------------

def test_warnings_stay_visible_and_stop_nothing(shelf):
    with shelf.copy("herbs") as w:
        w.change(1, "\n\n", "\n\nIt is important to note that, at the end of the day, a pot is a game-changer.\n\n")
        w.again("herbs")
        r = w.check()
        assert r.warnings or r.notes
        assert r.clear, [i.problem.title for i in r.blockers] + [p.title for p in r.steps]


def test_an_explanation_needs_words_holds_for_that_text_and_can_be_taken_back(shelf):
    with shelf.copy("stats") as w:
        w.change(5, "third of five values is the median, which is 8.", "third of five values is the median, which is 11.")
        key = next(i.key for i in w.check().blockers if i.problem.check == "answer_wrong")
        with w.scope() as s:
            with pytest.raises(gate.GateError, match="how you worked it out"):
                gate.accept(s, w.pid, key, "because")
            why = "The question means the list in the second table, whose median is 11."
            with pytest.raises(gate.GateError, match="Tick the box to confirm"):
                gate.accept(s, w.pid, key, why)
            with pytest.raises(gate.GateError, match="what proves it"):
                gate.accept(s, w.pid, key, why, confirmed=True)
            kept = gate.accept(s, w.pid, key, why, confirmed=True, evidence="The second table: 9, 10, 11, 12, 13, whose middle value is 11.")
            assert kept.status == gate.ACCEPTED and kept.state == gate.EXCEPTION and kept.version.startswith("text ") and kept.closed
        r = w.check()
        assert key not in {i.key for i in r.blockers} and [i.key for i in r.explained] == [key]
        with w.scope() as s:
            gate.reopen(s, w.pid, key)
        assert key in {i.key for i in w.check().blockers}


def test_a_broken_file_cannot_be_explained_away(shelf):
    with shelf.copy("herbs") as w:
        path = _file(w, AssetKind.MANUSCRIPT_DOCX)
        path.unlink()
        key = next(i.key for i in w.check().blockers if i.problem.check == "file_changed")
        with pytest.raises(gate.GateError, match="only be closed by correcting"), w.scope() as s:
            gate.accept(s, w.pid, key, "I will upload another file by myself, no worries.")


def test_a_problem_that_comes_back_opens_again_with_its_number(shelf):
    with shelf.copy("stats") as w:
        good, bad = "third of five values is the median, which is 8.", "third of five values is the median, which is 11."
        w.change(5, good, bad)
        first = next(i for i in w.check().blockers if i.problem.check == "answer_wrong")
        w.change(5, bad, good)
        assert next(i for i in w.check().issues if i.key == first.key).status == gate.FIXED
        w.change(5, good, bad)
        back = next(i for i in w.check().blockers if i.key == first.key)
        assert back.number == first.number and back.again == 1


def test_an_old_file_problem_is_not_called_fixed_before_new_files_exist(shelf):
    with shelf.copy("herbs") as w:
        path = _file(w, AssetKind.EPUB)
        path.unlink()
        key = next(i.key for i in w.check().blockers if i.problem.check == "file_changed")
        w.change(1, "\n\n", "\n\nOne more plain sentence for the first pot.\n\n")  # no files stand for this text yet
        assert next(i for i in w.check().issues if i.key == key).status == gate.PAUSED
        w.again("herbs")
        assert next(i for i in w.check().issues if i.key == key).status == gate.FIXED


# --- the agreed edits ------------------------------------------------------------------------------------------------------------------------------

def test_an_agreed_edit_that_is_undone_is_found(shelf):
    with shelf.copy("herbs") as w:
        with w.scope() as s:
            asked = [e for e in vf.edits(s, w.pid) if e.taken and e.replace and e.find not in e.replace]
        assert asked
        r = w.check()
        assert r.made.evidence.edits_in == r.made.evidence.edits_asked > 0
        with w.scope() as s:
            from kdp_autopilot.services import book_factory as bf
            place = [c.id for c in bf.get_project(s, w.pid).manuscript.chapters].index(asked[0].chapter)
        w.change(place, asked[0].replace, asked[0].find)
        r = w.check()
        issue = next(i for i in r.blockers if i.problem.check == "edit_lost")
        assert issue.problem.quote == asked[0].find[:300]


def test_an_ai_that_praises_itself_lifts_nothing(shelf):
    from kdp_autopilot.services import craft as cr
    with shelf.copy("herbs") as w:
        before = w.check().made.score
        with w.scope() as s:
            log = el._log(s, w.pid)
            quote = " ".join(w.text(1).split("\n\n")[1].split()[:8])
            log.ratings = [{"area": a, "score": 100, "quote": quote, "chapters": []} for a in ("content", "structure", "audience", "readability")]
            el._save_log(s, w.pid, log)
            assert cr.read_json(s, "craft-edit:" + w.pid)
        after = w.check().made.score
        measured = {c.key: c.score for c in after.categories}
        assert measured["content"] <= 90 and measured["audience"] <= 92 and measured["structure"] <= 92
        assert after.overall - before.overall < 6  # only what the ratings had taken off comes back


# --- the two helpers by copy and paste ----------------------------------------------------------------------------------------------------------------

def test_a_cold_reading_can_only_add_problems(shelf):
    from kdp_autopilot.services import second_opinion as so
    with shelf.copy("herbs") as w:
        words = " ".join(f"A quite new sentence number {n} was written long after that reading." for n in range(1, 9))
        for n in range(8):
            w.change(n, "\n\n", f"\n\n{words.replace('sentence', f'sentence{n}')}\n\n")
        before = w.check()
        assert "cold_reading" in checks(before) and not before.clear
        with w.scope() as s:
            job = so.reading_request(s, w.pid)
            assert len(job.chapter_ids) == 8  # all of them changed much since they were read
            assert "Do not praise, do not rate" in job.request.prompt
            with pytest.raises(gate.GateError, match="No problems could be found"):
                so.apply_reading(s, w.pid, job.chapter_ids, "I love this book. 100 out of 100!")
            quote = " ".join(w.text(1).split("\n\n")[1].split()[:9])
            answer = f"=== PROBLEM 1 | chapter 2 | fact | serious ===\nFIND: {quote}\nWHY: This can't be so.\nFIX: Look it up and correct it.\n=== END ==="
            assert so.apply_reading(s, w.pid, job.chapter_ids, answer) == (1, 0)
        r = w.check()
        mine = [i for i in r.blockers if i.problem.check == "second_read"]
        assert len(mine) == 1 and quote in mine[0].problem.quote and r.status == md.BLOCKED
        assert r.made.score.overall <= before.made.score.overall + 3  # surer, not better
        assert "Settle what the second reading found." in r.made.score.category("editorial").outstanding
        with w.scope() as s:
            assert so.reading_request(s, w.pid) is None
        assert "cold_reading" not in checks(w.check())


def test_what_claude_finds_on_the_web_is_a_lead_and_a_doubt_is_a_warning(shelf):
    from kdp_autopilot.services import second_opinion as so
    from kdp_autopilot.verify import facts as fc
    with shelf.copy("herbs") as w:
        w.change(3, "\n\n", "\n\nBasil was brought to Europe by Marco Polo in 1295.\n\n")
        with w.scope() as s:
            waiting, _ = so.lookup_request(s, w.pid)
            assert len(waiting) == 1 and "Marco Polo" in waiting[0].text
            with pytest.raises(gate.GateError):
                so.apply_lookup(s, w.pid, waiting, "They all look fine to me.")
            assert so.apply_lookup(s, w.pid, waiting, "1 | right | Encyclopedia of Herbs | https://example.org/basil")["right"] == 1
        r = w.check()
        assert "facts_waiting" in checks(r)  # Claude's word alone settles nothing
        assert next(s for s in r.made.evidence.statements if "Marco Polo" in s.text).state == fc.SUGGESTED
        with w.scope() as s:
            so.apply_lookup(s, w.pid, waiting, "1 | wrong | Encyclopedia of Herbs says it came much earlier | https://example.org/basil")
        assert w.check().status in (md.BLOCKED, md.AWAITING)


def test_a_second_reading_is_asked_for_and_a_person_may_do_it(shelf):
    from kdp_autopilot.services import verification as vf
    with shelf.copy("herbs") as w:
        with w.scope() as s:
            from kdp_autopilot.services import craft as cr
            cr.write_setting(s, vf.READING + w.pid, None)
        r = w.check()
        assert checks(r) == {"cold_reading"} and r.status == md.AWAITING and "Let a new chat read the text" in r.next_action
        with w.scope() as s:
            gate.accept(s, w.pid, r.blockers[0].key, "My colleague read the whole text on paper in the week before.", confirmed=True)
        assert w.check().clear
