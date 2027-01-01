"""The "Is it ready?" card and the report behind it. UI only: everything is decided in ``services.gate``.

Made for a phone: one answer, one next step and one button first. The lists stay closed until they are wanted, and only
those that hold something are shown.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.bookcraft.checks.base import Status
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import gate
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import second_opinion as so
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import facts_panel, open_items, theme
from kdp_autopilot.ui.drafts import draft_text_area, forget
from kdp_autopilot.verify import model as md
from kdp_autopilot.verify.model import BLOCKER, Problem

LOOKS = {md.READY: ("green", "verified"), md.AUTHOR_APPROVED: ("green", "how_to_reg"), md.TECHNICALLY_READY: ("blue", "task_alt"), md.AWAITING_APPROVAL: ("orange", "how_to_reg"), md.PASSED: ("green", "check_circle"), md.BLOCKED: ("red", "block"), md.NEEDS_ATTENTION: ("orange", "construction"),
         md.AWAITING: ("orange", "pending_actions"), md.IN_PROGRESS: ("blue", "hourglass_top"), md.NOT_ASSESSED: ("gray", "radio_button_unchecked")}
STATES = {gate.OPEN: "gray", gate.IN_PROGRESS: "blue", gate.CORRECTED: "blue", gate.AWAITING: "orange", gate.RESOLVED: "green", gate.EXCEPTION: "orange", gate.REOPENED: "red"}
GOOD = (md.PASSED, md.AUTHOR_APPROVED)
SURE = {md.CHECKED: "green", md.PARTLY: "blue", md.LIMITED: "orange", md.UNVERIFIED: "red", md.NONE: "gray"}
COPY = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then copy Claude's whole answer and "
        "paste it in the box below.")
# Where each step is done: the page and the words on its button.
_PAGES = {"step_rights": ("quality-control", "Declare rights and AI use"), "step_ai": ("quality-control", "Declare rights and AI use"),
          "step_originality": ("originality-guard", "Open the originality check"), "step_originality_open": ("originality-guard", "Open the originality check"),
          "step_originality_look": ("originality-guard", "Open the originality check"), "step_listing": ("kdp-listing-builder", "Write the shop listing"),
          "step_quality": ("quality-control", "Open Quality Control"), "step_quality_look": ("quality-control", "Open Quality Control"),
          "step_files": ("create-book", "Make the book files"), "step_approve": ("create-book", "Read and approve the text"),
          "step_edit": ("edit-and-score", "Open the editing"), "step_write": ("create-book", "Go on writing"), "step_halfway": ("create-book", "Go on writing"),
          "step_plan": ("create-book", "Plan the book"), "cold_reading": ("edit-and-score", "Open the second reading")}


def _plain(text: object) -> str:
    return theme.md(md.grammar(" ".join(str(text).split())))


def _say(kind: str, text: str) -> None:
    st.session_state.setdefault("gate_says", []).append((kind, text))


def report_of(ctx: AppContext, project_id: str, *, again: bool = False) -> gate.GateReport:
    with session_scope(ctx.session_factory) as session:
        return gate.check(session, project_id, ctx.settings.resolved_data_dir, again=again)


def page_for(problem: Problem) -> tuple[str, str] | None:
    """The page where this is put right, and the words for its button."""
    if problem.check in _PAGES:
        return _PAGES[problem.check]
    if problem.check.startswith("step_qc_"):
        return "quality-control", "Open Quality Control"
    if problem.check.startswith(("pdf_", "epub_", "docx_", "file_")):
        return "create-book", "Make the files again"
    return ("manuscript-editor", "Open the chapter") if problem.chapter else None


def _chapter_id(ctx: AppContext, project_id: str, title: str | None) -> int | None:
    with session_scope(ctx.session_factory) as session:
        return next((c.id for c in bf.get_project(session, project_id).manuscript.chapters if c.title == title), None)


def _open(ctx: AppContext, project_id: str, problem: Problem, *, key: str, here: str = "", primary: bool = False) -> None:
    """A button that opens the page where this is put right, on this book and this chapter."""
    goal = page_for(problem)
    if goal is None:
        return
    page, label = goal
    if page == here:
        st.caption(f"→ {label}, further down on this page.")
        return
    nav = st.session_state.get("_nav_pages") or {}
    if page not in nav:
        st.caption(f"→ {label}")
        return
    if st.button(label, key=key, icon=":material/arrow_forward:", type="primary" if primary else "secondary", width="stretch"):
        st.session_state.update(open_items.aim(page, open_items.WRITTEN, project_id))
        if page == "manuscript-editor" and (cid := _chapter_id(ctx, project_id, problem.chapter)) is not None:
            st.session_state["editor_chapter_next"] = cid
        st.switch_page(nav[page])


# --- the card -----------------------------------------------------------------------------------------------------------------

def _badge(status: str) -> str:
    color, icon = LOOKS[status]
    return f":material/{icon}: :{color}[**{md.STATUS_LABELS[status]}**]"


def render_card(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str, here: str = "", next_step: bool = True) -> None:
    """One answer, the five separate questions behind it, and the next thing to do."""
    for kind, text in st.session_state.pop("gate_says", []):
        getattr(st, kind)(theme.no_images(text))
    s = r.made.score
    with st.container(border=True):
        st.markdown(f"**Is it ready?** · {_plain(r.made.kind.label)}")
        st.markdown(f"### {_badge(r.status)}")
        shown = f"{s.overall:.0f} out of 100" if r.status != md.NOT_ASSESSED else "not assessed"
        st.markdown(f"Quality score **{shown}** · :{SURE[s.confidence]}[{md.CONFIDENCE_LABELS[s.confidence].lower()}]")
        for q in r.questions[:-1]:
            color, icon = LOOKS[q.status]
            st.markdown(f":{color}[:material/{icon}:] **{q.label}:** {q.status_label.lower()}" + (f". {_plain(q.detail)}" if q.status not in GOOD else ""))
        if r.status in (md.TECHNICALLY_READY, md.AWAITING_APPROVAL):
            st.caption("The app finds nothing open. That is not your approval, and not KDP's: you approve the book with your password, and Amazon makes its own review.")
        elif r.ready:
            st.caption("You approved exactly this text and these files. Amazon still makes its own review.")
        if r.made.legacy:
            st.caption("This book was made before version 0.37. Most checks only advise here; wrong sums, broken files and missing declarations still stop it.")
        if r.approved_on and not next_step and not r.ready:
            st.caption(f"Your approval of {r.approved_on} still stands. This check is newer than it was then.")
        if next_step:
            st.markdown(f"**Next:** {_plain(r.next_action)}")
            first = _first(r)
            if first is not None:
                _open(ctx, project_id, first, key=f"{prefix}_gate_next", here=here, primary=True)
        if st.button("Check again", key=f"{prefix}_gate_again", icon=":material/refresh:"):
            report_of(ctx, project_id, again=True)
            _say("success", "Checked again: the newest text and the files made from it.")
            st.rerun()
        if r.status != md.NOT_ASSESSED:
            st.caption(f"Report {r.code}. A report you downloaded earlier with other letters is about an older state of the book.")


def _first(r: gate.GateReport) -> Problem | None:
    hard = [i.problem for i in r.blockers if i.problem.severity == BLOCKER]
    hard.sort(key=lambda p: p.check.startswith(("pdf_", "epub_", "docx_", "file_")))
    rest = [*hard, *r.to_do]
    return rest[0] if rest else None


# --- the lists -----------------------------------------------------------------------------------------------------------------

def _issue(ctx: AppContext, project_id: str, issue: gate.Issue, *, prefix: str, here: str, full: bool = True) -> None:
    p, key = issue.problem, f"{prefix}_{issue.key}"
    color = "red" if p.severity == BLOCKER else "orange" if p.holds else "gray"
    with st.container(border=True):
        st.markdown(f":{color}[**{md.SEVERITY_LABELS[p.severity]}**] · {issue.id} · :{STATES[issue.state]}[{issue.label.lower()}]" + (" · came back" if issue.again and issue.state != gate.REOPENED else ""))
        st.markdown(f"**{_plain(p.title)}**  \n:gray[{_plain(p.where())}]")
        if p.quote:
            st.markdown(f"“{_plain(p.quote[:260])}”")
        if p.other:
            st.markdown(f":gray[{_plain(p.other_chapter)}]  \n“{_plain(p.other[:260])}”")
        if p.on_purpose:
            st.caption("It may be meant this way: a memory, a lie or a riddle. The app changes nothing by itself. If it is meant, say so below.")
        if p.detail:
            st.caption(theme.no_images(_plain(p.detail)))
        st.markdown(f"{_plain(p.why)} **{_plain(p.fix)}**")
        if p.items and p.check not in ("facts_waiting", "facts_health", "facts_said", "facts_by_claude", "answers_by_hand"):
            st.markdown("\n".join(f"- {_plain(x)}" for x in p.items[:8]) + (f"\n- and {len(p.items) - 8} more" if len(p.items) > 8 else ""))
        if p.check.startswith("facts_") or p.check == "fact_wrong":
            st.caption("Each one has its own panel under 'Facts and their sources' below.")
        elif p.check == "answers_by_hand":
            st.caption("They are listed under 'Work out by hand' below.")
        if not full:
            return
        _open(ctx, project_id, p, key=f"{key}_open", here=here)
        if p.chapter and p.quote and p.requirement in (md.EDITING, md.READERS, md.SECTIONS, md.CONSISTENCY, md.FACTS):
            if st.button("Write this part again with Claude", key=f"{key}_part", icon=":material/edit:", width="stretch"):
                _write_again(ctx, project_id, p, prefix=prefix, here=here)
        if issue.status == gate.CORRECTED:
            _confirm(ctx, project_id, issue, key)
        if p.quote and p.check != "fact_wrong" and not p.advice:
            _correct_here(ctx, project_id, issue, key)
        if p.keeps and issue.status == gate.OPEN:
            _keep(ctx, project_id, issue, key)
        if issue.state in (gate.OPEN, gate.REOPENED) and st.button("I am working on it", key=f"{key}_seen", type="tertiary"):
            _do(ctx, lambda s: gate.reviewed(s, project_id, issue.key), f"{issue.id} is in progress.")


def _confirm(ctx: AppContext, project_id: str, issue: gate.Issue, key: str) -> None:
    """Only a reader can tell whether a corrected passage is right now."""
    with st.expander("I read it again myself"):
        sure = st.checkbox("I read the corrected place" + (" and the place it disagreed with" if issue.problem.other else "") + ", and it is right now", key=f"{key}_again")
        if st.button("It is settled", key=f"{key}_again_go", disabled=not sure):
            _do(ctx, lambda s: gate.confirm_corrected(s, project_id, issue.key, confirmed=sure), f"{issue.id} is resolved: you read the corrected place again.")


def _correct_here(ctx: AppContext, project_id: str, issue: gate.Issue, key: str) -> None:
    """Change the words of one of the two places, as a new version."""
    p = issue.problem
    with st.expander("Correct it here"):
        other = bool(p.other and p.other_chapter != "the plan") and st.radio("Which place do you want to change?", [p.chapter or "", p.other_chapter], key=f"{key}_side") == p.other_chapter and p.other_chapter != p.chapter
        with session_scope(ctx.session_factory) as session:
            spot = gate.passage(session, project_id, issue, other=other)
            locked = ms.is_locked(session, bf.get_project(session, project_id).manuscript.id)
        if spot is None:
            st.caption("These words don't stand in the chapter just once. Open the chapter and change them there.")
            return
        if p.better and not other:
            st.caption("The suggested words come from Claude. Read them before you use them.")
        text = st.text_area("The corrected words", p.better if p.better and not other else spot[1], key=f"{key}_fix_{int(other)}", height=110, max_chars=3000)
        unlock = not locked or st.checkbox("The text is approved. Change it all the same: I will read and approve it again", key=f"{key}_unlock")
        sure = st.checkbox("Put these words into my book", key=f"{key}_put")
        if st.button("Correct it", key=f"{key}_fix_go", disabled=not (sure and unlock)):
            _do(ctx, lambda s: gate.correct(s, project_id, issue.key, text, other=other, confirmed=sure, acknowledge_locked=locked and unlock, files_root=ctx.settings.resolved_data_dir),
                f"{issue.id}: your words are in a new version of the text, and the book was checked again. The old words stay in the history.")


def _keep(ctx: AppContext, project_id: str, issue: gate.Issue, key: str) -> None:
    """An exception: the explanation, what proves it where a reason is not enough, and the author's own confirmation."""
    p = issue.problem
    with st.expander("It is right as it is"):
        st.caption("It stays in the book and in every report as an exception that you decided. It opens again when the text around it changes." + (" Here a reason alone is not enough: say what proves it." if issue.needs_proof and p.holds else ""))
        why = st.text_input(f"Say {p.keeps}", key=f"{key}_why", max_chars=600)
        proof = st.text_input("What proves it? A source, a document you have, or the calculation", key=f"{key}_proof", max_chars=600) if issue.needs_proof and p.holds else ""
        sure = not p.holds or st.checkbox(f"I read {issue.id}, and I decide that it stays", key=f"{key}_sure")
        if st.button("Keep it, with this explanation", key=f"{key}_keep"):
            _do(ctx, lambda s: gate.accept(s, project_id, issue.key, why, confirmed=bool(sure), evidence=proof), f"{issue.id} is an accepted exception, with your explanation.")


def _write_again(ctx: AppContext, project_id: str, p: Problem, *, prefix: str, here: str) -> None:
    cid = _chapter_id(ctx, project_id, p.chapter)
    nav = st.session_state.get("_nav_pages") or {}
    st.session_state["edit_part_next"] = (cid, p.quote, p.title)
    if here == "edit-and-score" or "edit-and-score" not in nav:
        _say("info", "The part is chosen under 'Write one part again', further down on this page.")
        st.rerun()
    st.session_state["er_project"] = project_id
    st.switch_page(nav["edit-and-score"])


def _do(ctx: AppContext, action, done: str) -> bool:
    try:
        with session_scope(ctx.session_factory) as session:
            action(session)
    except (gate.GateError, vf.EvidenceError) as exc:
        st.error(str(exc))
        return False
    _say("success", done)
    st.rerun()
    return True


def render_blockers(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str, here: str = "") -> None:
    held = r.blockers
    count = len(held) + len(r.steps)
    if count:
        with st.expander(f"What stops it ({count})", icon=":material/block:", expanded=0 < len(held) <= 3):
            for issue in held[:15]:
                _issue(ctx, project_id, issue, prefix=f"{prefix}_b", here=here)
            if len(held) > 15:
                st.caption(f"{len(held) - 15} more are in the report you can download below.")
            for n, p in enumerate(r.steps):
                color = "red" if p.severity == BLOCKER else "orange"
                st.markdown(f":{color}[**{md.SEVERITY_LABELS[p.severity]}**] **{_plain(p.title)}.** {_plain(p.fix)}")
                _open(ctx, project_id, p, key=f"{prefix}_step_{n}", here=here)
    if r.warnings:
        with st.expander(f"Look at ({len(r.warnings)}), these don't stop it", icon=":material/visibility:"):
            for issue in r.warnings[:20]:
                _issue(ctx, project_id, issue, prefix=f"{prefix}_w", here=here, full=not issue.problem.advice)
            if len(r.warnings) > 20:
                st.caption(f"{len(r.warnings) - 20} more are in the report you can download below.")


def render_answers(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str) -> None:
    waiting = r.made.evidence.sums_by_hand
    if not waiting:
        return
    with st.expander(f"Work out by hand ({len(waiting)})", icon=":material/calculate:"):
        st.caption("The app could not work these answers out from the question. Work each one out yourself, or have somebody do it.")
        for e in waiting:
            st.markdown(f"**{_plain(e.unit)}, {_plain(e.name)}**  \n{_plain(e.question[:400])}  \nAnswer in the book: {_plain(e.answer[:240])}")
        sure = st.checkbox("I worked these answers out and they are right", key=f"{prefix}_hand")
        if st.button("Note it", key=f"{prefix}_hand_go", disabled=not sure):
            _do(ctx, lambda s: gate.confirm_answers(s, project_id, [e.key for e in waiting], confirmed=sure), f"{theme.plural(len(waiting), 'answer')} worked out by you.")


def render_reading(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str) -> None:
    """The optional second reading, by copy and paste."""
    if r.made.legacy or r.made.read_share < 0.95:
        return
    with session_scope(ctx.session_factory) as session:
        job = so.reading_request(session, project_id)
    if job is None:
        return
    with st.expander("A second, cold reading", icon=":material/menu_book:", expanded=any(i.problem.check == "cold_reading" for i in r.blockers) and r.to_do[:1] == [p for p in r.to_do if p.check == "cold_reading"][:1]):
        st.caption("A new chat reads the finished text and lists only problems. It knows nothing of the edit and gives no scores. If somebody you trust read the finished text instead, say so under 'What stops it'.")
        if job.left_after:
            st.caption(f"This message holds {theme.plural(len(job.titles), 'chapter')}; {job.left_after} will be left.")
        st.caption(COPY)
        st.code(format_prompt_for_copy(job.request), language=None, wrap_lines=True, height=180)
        key, scope = f"{prefix}_cold_answer", f"cold-reading:{project_id}"
        answer = draft_text_area(ctx, "Paste the answer here", key=key, scope=scope, height=140)
        if st.button("Put its problems on the list", key=f"{prefix}_cold_go"):
            if so.read_code(answer) is None:
                # Only the READING line says which chapters (and which of their text) the answer read: the list waiting
                # now may not be the one that was copied.
                st.error("The answer must start with the READING line from the prompt, so the app knows which chapters were read. "
                         "Copy Claude's whole answer, or ask Claude: 'Start your answer with the READING line from my message.'")
                return
            changed: list[str] = []
            try:
                with session_scope(ctx.session_factory) as session:
                    kept, lost = so.apply_reading(session, project_id, job.chapter_ids, answer, changed=changed)
            except gate.GateError as exc:
                st.error(str(exc))
                return
            forget(ctx, key, scope)
            note = (f" Not counted as read, because they changed after the prompt was made: {', '.join(changed)}." if changed else "")
            _say("success", (f"{theme.plural(kept, 'problem')} on the list." + (f" {lost} left out: their words are not in the text." if lost else "")
                             if kept else "The reading found nothing.") + note)
            st.rerun()


# --- the scores and the rest ------------------------------------------------------------------------------------------------------

def render_scores(r: gate.GateReport, *, prefix: str) -> None:
    s = r.made.score
    with st.expander("The ten scores", icon=":material/analytics:"):
        st.caption("How good the book looks to the checks, and how sure each score is. A high score is no promise that a book will sell.")
        more = st.toggle("Show what each score rests on", key=f"{prefix}_why")
        for c in s.categories:
            st.progress(min(1.0, c.score / 100) if c.judged else 0.0, text=f"{c.label}: {f'{c.score:.0f}' if c.judged else 'not assessed'}")
            st.markdown(f":{SURE[c.confidence]}[{c.confidence_label}]" + (f" · {_plain(c.note)}" if c.note else ""))
            if more and c.checked_by:
                st.caption(theme.no_images(theme.md(c.checked_by)))
            if more:
                rows = [*(f"- {_plain(x)}" for x in c.evidence), *(f"- :orange[Not known:] {_plain(x)}" for x in c.limits), *(f"- :blue[To do:] {_plain(x)}" for x in c.outstanding)]
                st.markdown("\n".join(rows))


def render_rest(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str) -> None:
    """The files, what is settled, the stages, every check, and the whole report as a file."""
    if st.toggle("Show the whole report", key=f"{prefix}_all"):
        _files(r)
        settled = [*r.explained, *r.fixed]
        if settled:
            with st.expander(f"Resolved ({len(r.fixed)}) and kept as exceptions ({len(r.explained)})", icon=":material/task_alt:"):
                for i in r.explained:
                    st.markdown(f":orange[**{i.id}** accepted exception.] {_plain(i.problem.title)}  \n:gray[Your words: {_plain(i.reason)}]" + (f"  \n:gray[What proves it: {_plain(i.evidence)}]" if i.evidence else "") +
                                f"  \n:gray[{i.closed[:10]}{f', for {i.version}' if i.version else ''}. It was not corrected.]")
                    if st.button("Open it again", key=f"{prefix}_re_{i.key}", type="tertiary"):
                        _do(ctx, lambda s, key=i.key: gate.reopen(s, project_id, key), f"{i.id} is open again.")
                for i in r.fixed[:40]:
                    st.markdown(f":green[✓] **{i.id}** {_plain(i.problem.title)}  \n:gray[Resolved on {i.closed[:10]}: {gate.HOW.get(i.how, gate.HOW['check'])}.]")
        _approvals(r)
        with st.expander("Every requirement", icon=":material/fact_check:"):
            for key, status, detail in r.requirements:
                color, icon = LOOKS[status]
                st.markdown(f":{color}[:material/{icon}:] {_plain(md.REQUIREMENT_LABELS[key])}" + (f"  \n:gray[{_plain(detail)}]" if detail else ""))
        with st.expander(f"The eight editing stages ({sum(x.done for x in r.made.stages)} of {len(r.made.stages)} done)", icon=":material/checklist:"):
            for x in r.made.stages:
                st.markdown(f"{':green[✓]' if x.done else ':gray[○]'} **{x.number}. {x.name}.** {_plain(x.detail)}")
                st.caption(x.criteria)
        results = r.made.score.results
        with st.expander(f"Every check of the text ({len(results)})", icon=":material/rule:"):
            names = {Status.PASS: ":green[passed]", Status.WARN: ":orange[look]", Status.FAIL: ":red[failed]", Status.SKIP: ":gray[nothing to judge]"}
            st.markdown("\n".join(f"- {names[x.status]} **{_plain(x.label)}.** {_plain(x.detail)}" for x in results))
        if len(r.runs) > 1:
            with st.expander("How the book came along", icon=":material/history:"):
                st.dataframe([{"Checked (UTC)": x["at"][:16].replace("T", " "), "Score": round(x["score"]), "Status": md.STATUS_LABELS.get(x["status"], x["status"]), "Stops it": x["blockers"]}
                              for x in reversed(r.runs)], hide_index=True, width="stretch")
        with session_scope(ctx.session_factory) as session:
            steps = gate.history(session, project_id, 40)
        if steps:
            with st.expander("Who did what, and when", icon=":material/manage_history:"):
                for at, who, what, rest in steps:
                    st.markdown(f":gray[{at} UTC] **{_plain(who)}:** {_plain(what)}" + (f". {_plain(rest)}" if rest else ""))
        with st.expander("What this report can't tell", icon=":material/info:"):
            for text in r.made.score.limits:
                st.markdown(f"- {text}")
    name = f"publication-report-{r.code.lower()}"
    made = st.session_state.get(f"{prefix}_pdf")
    if made is None or made[0] != r.code:
        if st.button("Make the report as a PDF", key=f"{prefix}_pdf_make", icon=":material/picture_as_pdf:"):
            with session_scope(ctx.session_factory) as session, st.spinner("Writing the report..."):
                st.session_state[f"{prefix}_pdf"] = (r.code, gate.report_pdf(session, project_id, ctx.settings.resolved_data_dir))
            st.rerun()
    else:
        st.download_button("Download the report (PDF)", made[1], file_name=f"{name}.pdf", mime="application/pdf", key=f"{prefix}_report_pdf", icon=":material/download:", type="primary")
    with session_scope(ctx.session_factory) as session:
        text = gate.report_markdown(session, project_id, ctx.settings.resolved_data_dir)
    st.download_button("Download the report as text", text, file_name=f"{name}.md", mime="text/markdown", key=f"{prefix}_report", icon=":material/download:", type="tertiary")


def _approvals(r: gate.GateReport) -> None:
    """What was approved for which text, and what the latest change concerns."""
    if not r.approvals:
        return
    with st.expander("What you approved, and for which text", icon=":material/how_to_reg:"):
        for a in r.approvals:
            sign = ":green[✓]" if a.holds else ":gray[○]" if a.holds is None else ":orange[!]"
            st.markdown(f"{sign} **{_plain(a.what)}**" + (f" · {_plain(a.version)}" if a.version else "") + (f" · {a.on}" if a.on else "") + (f"  \n:gray[{_plain(a.detail)}]" if a.detail else ""))
        if (t := r.touched) is not None:
            st.markdown(f"**Changed since you approved version {t.version_no}:** {_plain(', '.join(t.changed))}  \n:gray[{theme.plural(len(t.same), 'other chapter')} still as you approved.]")
            rows = [*t.facts, *t.issues]
            if rows:
                st.markdown("\n".join(f"- {_plain(x)}" for x in rows[:10]) + (f"\n- and {len(rows) - 10} more" if len(rows) > 10 else ""))


def _files(r: gate.GateReport) -> None:
    e = r.made.evidence
    with st.expander("The files", icon=":material/draft:"):
        if not e.files:
            st.markdown("No files from the approved text have been checked yet.")
        for kind, report in e.files.items():
            st.markdown(f"**{vf.FILE_NAMES[kind]}: {':green[passed]' if report.ok else ':red[has a problem]'}**")
            signs = {"PASS": ":green[✓]", "WARN": ":orange[!]", "FAIL": ":red[✕]"}
            st.markdown("\n".join(f"- {signs.get(x.status, '○')} {_plain(x.label)}. {_plain(x.detail)}" for x in report.lines))
            for x in report.limits:
                if not (kind == "epub" and e.epubcheck):
                    st.caption(f"Not covered: {x}")
        if e.epubcheck:
            st.caption(f"EPUBCheck: {theme.no_images(e.epubcheck['detail'])}")


def render(ctx: AppContext, project_id: str, *, prefix: str, here: str = "") -> gate.GateReport:
    """The card and everything behind it."""
    r = report_of(ctx, project_id)
    render_card(ctx, project_id, r, prefix=prefix, here=here)
    if r.status != md.NOT_ASSESSED:
        render_blockers(ctx, project_id, r, prefix=prefix, here=here)
        facts_panel.render(ctx, project_id, r, prefix=prefix)
        render_answers(ctx, project_id, r, prefix=prefix)
        render_scores(r, prefix=prefix)
        render_reading(ctx, project_id, r, prefix=prefix)
        render_rest(ctx, project_id, r, prefix=prefix)
    return r
