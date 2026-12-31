"""The readiness report and the editing steps of a written book, on the Create a book page and on their own page.

UI only: everything is worked out in ``services.editorial``. The page shows one next thing to do first, and keeps the
long lists closed until they are wanted.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.bookcraft import edits as ed
from kdp_autopilot.bookcraft import score as sc
from kdp_autopilot.bookcraft.checks.base import CRITICAL, MAJOR, Status
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import openrouter as orr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import openrouter_panel as orp
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget

COPY = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then copy Claude's whole answer and "
        "paste it in the box below.")
ICONS = {sc.READY: ":material/verified:", sc.UNFINISHED: ":material/hourglass_top:", sc.WORK: ":material/construction:", sc.STOPPED: ":material/block:"}
COLORS = {sc.READY: "green", sc.UNFINISHED: "blue", sc.WORK: "orange", sc.STOPPED: "red"}


def _say(prefix: str, kind: str, text: str) -> None:
    st.session_state.setdefault(f"{prefix}_says", []).append((kind, text))


def _said(prefix: str) -> None:
    for kind, text in st.session_state.pop(f"{prefix}_says", []):
        getattr(st, kind)(theme.no_images(text))


def _plain(text: object) -> str:
    return theme.md(" ".join(str(text).split()))


def report_of(ctx: AppContext, project_id: str) -> el.EditorialReport:
    with session_scope(ctx.session_factory) as session:
        return el.report(session, project_id)


# --- the report ------------------------------------------------------------------------------------------------------------

def render_summary(made: el.EditorialReport, *, limit: int = 3) -> None:
    """The score, the status and the few things that help most."""
    s = made.score
    with st.container(border=True):
        cols = st.columns([1, 2])
        cols[0].metric("Overall score", f"{s.overall:.0f} / 100")
        cols[1].markdown(f"{ICONS[s.status]} :{COLORS[s.status]}[**{s.label}**]  \n{_plain(made.kind.label)}")
        if made.legacy:
            st.caption("This book was made before version 0.37, so the report is advice only. It stops nothing.")
        if s.todos:
            st.markdown("**What helps most now**")
            for t in s.todos[:limit]:
                mark = ":red[Must fix]" if t.severity == CRITICAL else ":orange[Fix]" if t.severity == MAJOR else ":gray[Hint]"
                st.markdown(f"- {mark} **{_plain(t.title)}.** {_plain(t.detail)}")
        elif made.next_stage:
            st.markdown(f"**Next:** {_plain(made.next_stage.name)}. {_plain(made.next_stage.detail)}")
        else:
            st.markdown("Nothing is left to fix.")


def render_details(ctx: AppContext, project_id: str, made: el.EditorialReport, *, prefix: str) -> None:
    s = made.score
    with st.expander("The ten scores", icon=":material/analytics:"):
        for c in s.categories:
            st.progress(min(1.0, c.score / 100), text=f"{c.label}: {c.score:.0f}" + (f" · {theme.no_images(c.note)}" if c.note else ""))
    with st.expander(f"The eight stages ({sum(x.done for x in made.stages)} of {len(made.stages)} done)", icon=":material/checklist:"):
        for x in made.stages:
            sign = ":green[✓]" if x.done else ":gray[○]"
            st.markdown(f"{sign} **{x.number}. {x.name}.** {_plain(x.detail)}")
            st.caption(x.criteria)
    problems = [r for r in s.results if r.status in (Status.FAIL, Status.WARN)]
    with st.expander(f"Everything the checks found ({len(problems)})", icon=":material/rule:"):
        order = {CRITICAL: 0, MAJOR: 1}
        for r in sorted(problems, key=lambda r: (r.status != Status.FAIL, order.get(r.severity, 2))):
            tag = ":red[Must fix]" if (r.status, r.severity) == (Status.FAIL, CRITICAL) else ":orange[Fix]" if r.status == Status.FAIL else ":gray[Hint]"
            st.markdown(f"{tag} **{_plain(r.label)}.** {_plain(r.detail)}")
            for f in r.findings[:8]:
                where = f"*{_plain(f.chapter)}*: " if f.chapter else ""
                quote = f'  \n  “{_plain(f.quote[:240])}”' if f.quote else ""
                st.markdown(f"  - {where}{_plain(f.message)}{quote}" + (f"  \n  {_plain(f.fix)}" if f.fix else ""))
        good = [r.label for r in s.results if r.status == Status.PASS]
        st.caption("Passed: " + ", ".join(good) + "." if good else "Nothing has passed yet.")
        skipped = [r.label for r in s.results if r.status == Status.SKIP]
        if skipped:
            st.caption("Could not be judged yet: " + ", ".join(skipped) + ".")
    with st.expander("What this report can't tell", icon=":material/info:"):
        for x in s.limits:
            st.markdown(f"- {x}")
    with session_scope(ctx.session_factory) as session:
        text = el.report_markdown(session, project_id)
    st.download_button("Download the report", text, file_name="readiness-report.md", mime="text/markdown", key=f"{prefix}_report", icon=":material/download:")


# --- editing -----------------------------------------------------------------------------------------------------------------

def _locked_note(ctx: AppContext, project_id: str, prefix: str) -> bool | None:
    """None when the text is not approved; otherwise whether the owner allows changes to it."""
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        locked = ms.is_locked(session, project.manuscript.id)
    if not locked:
        return None
    return st.checkbox("The text is approved. Change it anyway; I'll read and approve the new text afterwards", key=f"{prefix}_unlock")


def render_editing(ctx: AppContext, project_id: str, made: el.EditorialReport, *, prefix: str) -> None:
    """Tidy, the editing round, parts to write again and facts to look up."""
    _said(prefix)
    allowed = _locked_note(ctx, project_id, prefix)
    if allowed is False:
        return
    unlock = bool(allowed)
    _tidy(ctx, project_id, prefix, unlock)
    _round(ctx, project_id, made, prefix, unlock)
    _rewrites(ctx, project_id, made, prefix, unlock)
    render_facts(ctx, project_id, prefix)


def _tidy(ctx: AppContext, project_id: str, prefix: str, unlock: bool) -> None:
    with session_scope(ctx.session_factory) as session:
        what = el.tidy_preview(session, project_id)
    if not what:
        return
    total = sum(what.values())
    st.markdown(f"**Tidy the text.** The app can correct {theme.plural(total, 'small slip')} by itself: "
                + ", ".join(f"{name} ({n})" for name, n in what.items()) + ". It changes nothing else.")
    if st.button("Tidy the text", key=f"{prefix}_tidy", icon=":material/auto_fix_high:"):
        try:
            with session_scope(ctx.session_factory) as session:
                chapters, done = el.tidy_book(session, project_id, acknowledge_locked=unlock)
        except el.EditorialError as exc:
            st.error(str(exc))
            return
        _say(prefix, "success", f"{theme.plural(sum(done.values()), 'slip')} corrected in {theme.plural(chapters, 'chapter')}.")
        st.rerun()


def _round(ctx: AppContext, project_id: str, made: el.EditorialReport, prefix: str, unlock: bool) -> None:
    with session_scope(ctx.session_factory) as session:
        job = el.round_request(session, project_id, results=made.score.results)
    if job is None:
        st.success("Every chapter has had its editing round.")
        return
    names = ", ".join(f"'{t}'" for t in job.titles[:3]) + (f" and {len(job.titles) - 3} more" if len(job.titles) > 3 else "")
    st.markdown(f"**Edit with Claude: {theme.no_images(names)}**")
    st.caption(f"Claude reads this text as a strict editor, once for structure, language, facts and proofreading. {theme.plural(job.left_after, 'chapter')} "
               "will be left after this round. You see every change before it goes in.")
    answer_key, scope = f"{prefix}_edit_answer", f"edit-round:{project_id}"
    if orp.is_ready(ctx):
        with st.expander("Or let OpenRouter do this round", icon=":material/smart_toy:"):
            outcome = orp.render_run(ctx, orr.Task.EDITING, job.request, key=f"{prefix}_edit_or", label="Edit with OpenRouter")
            if outcome is not None:
                st.session_state[f"{prefix}_draft"] = (job.chapter_ids, outcome.result.text, f"OpenRouter ({outcome.result.model})")
    st.caption(COPY)
    st.code(format_prompt_for_copy(job.request), language=None, wrap_lines=True, height=200)
    answer = draft_text_area(ctx, "Paste Claude's edits here", key=answer_key, scope=scope, height=180)
    if st.button("Show me the changes", type="primary", key=f"{prefix}_edit_read"):
        st.session_state[f"{prefix}_draft"] = (job.chapter_ids, answer, "Claude")
    if waiting := st.session_state.get(f"{prefix}_draft"):
        _preview(ctx, project_id, prefix, unlock, *waiting, answer_key=answer_key, scope=scope)
    with st.expander("I edited these chapters myself"):
        sure = st.checkbox("I, or an editor I trust, went through these chapters for structure, language, facts and slips", key=f"{prefix}_own")
        if st.button("Count them as edited", key=f"{prefix}_own_go", disabled=not sure):
            with session_scope(ctx.session_factory) as session:
                n = el.mark_edited(session, project_id, job.chapter_ids, confirmed=sure)
            _say(prefix, "success", f"{theme.plural(n, 'chapter')} counted as edited by you.")
            st.rerun()


def _preview(ctx: AppContext, project_id: str, prefix: str, unlock: bool, ids: tuple[int, ...], answer: str, tool: str, *, answer_key: str,
             scope: str) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            draft = el.read_round(session, project_id, ids, answer)
    except el.EditorialError as exc:
        st.session_state.pop(f"{prefix}_draft", None)
        st.error(str(exc))
        return
    usable = draft.usable
    st.markdown(f"**{theme.plural(len(usable), 'change')} ready.** Untick any you don't want.")
    keep = []
    with st.container(border=True, height=420 if len(usable) > 4 else "content"):
        for n, p in enumerate(draft.planned):
            if not p.ok:
                keep.append(False)
                continue
            yes = st.checkbox(f"{draft.titles.get(p.fix.chapter, '')}: {p.fix.why or p.fix.kind}", value=True, key=f"{prefix}_k_{hash(answer) & 0xffffff}_{n}")
            st.markdown(f":red[{_plain(p.fix.find[:400])}]  \n:green[{_plain(p.fix.replace[:400]) if p.fix.replace else '(taken out)'}]")
            keep.append(yes)
        if not usable:
            st.markdown("Claude found nothing to change word for word.")
    left_out = [p for p in draft.planned if not p.ok]
    if left_out or draft.problems:
        with st.expander(f"Left out ({len(left_out) + len(draft.problems)})"):
            for p in left_out:
                st.markdown(f"- “{_plain(p.fix.find[:160])}”: {_plain(p.reason)}")
            for text in draft.problems:
                st.markdown(f"- {_plain(text)}")
    if draft.rewrites or draft.facts:
        st.caption(f"{theme.plural(len(draft.rewrites), 'part')} to write again and {theme.plural(len(draft.facts), 'statement')} to look up will be listed "
                   "below afterwards.")
    if st.button("Put the ticked changes in", type="primary", key=f"{prefix}_edit_apply"):
        try:
            with session_scope(ctx.session_factory) as session:
                done = el.apply_round(session, project_id, draft, keep, tool=tool, acknowledge_locked=unlock)
        except el.EditorialError as exc:
            st.error(f"Nothing was changed. {exc}")
            return
        st.session_state.pop(f"{prefix}_draft", None)
        forget(ctx, answer_key, scope)
        _say(prefix, "success", f"{theme.plural(done.changed, 'change')} put in. {theme.plural(len(ids), 'chapter')} edited.")
        for text in done.skipped:
            _say(prefix, "warning", text)
        st.rerun()


def _rewrites(ctx: AppContext, project_id: str, made: el.EditorialReport, prefix: str, unlock: bool) -> None:
    """Write one part again: the parts the editor sent back first, then any part the owner picks."""
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        chapters = {c.id: (c.title, rev.content) for c in project.manuscript.chapters if (rev := ms.latest_revision(session, c.id)) is not None}
        wanted = el.open_rewrites(session, project_id)
    if not chapters:
        return
    for _, r in wanted:
        if r["chapter"] in chapters:
            st.warning(theme.no_images(f"Write again: '{chapters[r['chapter']][0]}'" + (f", {r['heading']}" if r["heading"] else "") + f". {r['why']}"))
    with st.expander("Write one part again", icon=":material/edit:", expanded=bool(wanted)):
        first = next((r for _, r in wanted if r["chapter"] in chapters), None)
        ids = list(chapters)
        cid = st.selectbox("Chapter", ids, index=ids.index(first["chapter"]) if first else 0, format_func=lambda c: chapters[c][0], key=f"{prefix}_sec_ch")
        title, content = chapters[cid]
        parts = ed.sections(content)
        names = [f"{p.heading or ('The start' if i == 0 else f'Part {i + 1}')} ({p.words} words)" for i, p in enumerate(parts)]
        guess = next((i for i, p in enumerate(parts) if first and cid == first["chapter"] and first["heading"].lower() in (p.heading.lower(), names[i].lower())
                      and first["heading"]), 0)
        index = st.selectbox("Part", range(len(parts)), index=min(guess, len(parts) - 1), format_func=lambda i: names[i], key=f"{prefix}_sec_{cid}")
        part = parts[index]
        text = content[part.start:part.end].strip()
        st.markdown(theme.no_images("> " + _plain(text[:300]) + (" …" if len(text) > 300 else "")))
        wish = st.text_input("What should change? (optional)", key=f"{prefix}_sec_wish", max_chars=300, placeholder="for example: shorter, with an example")
        reasons = [r["why"] for _, r in wanted if r["chapter"] == cid and (not r["heading"] or r["heading"].lower() == part.heading.lower())]
        reasons += [f.message for r in made.score.results if r.status in (Status.FAIL, Status.WARN) for f in r.findings if f.chapter == title and f.quote
                    and f.quote[:60] in " ".join(text.split())][:5]
        with session_scope(ctx.session_factory) as session:
            request = el.section_request(session, project_id, cid, index, reasons=reasons, wish=wish)
        key, scope = f"{prefix}_sec_answer", f"section:{cid}:{index}"
        tool, answer = "Claude", None
        if orp.is_ready(ctx):
            outcome = orp.render_run(ctx, orr.Task.EDITING, request, key=f"{prefix}_sec_or", label="Write this part with OpenRouter")
            if outcome is not None:
                tool, answer = f"OpenRouter ({outcome.result.model})", outcome.result.text
        st.caption(COPY)
        st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=160)
        pasted = draft_text_area(ctx, "Paste the new part here", key=key, scope=scope, height=160)
        if st.button("Put the new part in", type="primary", key=f"{prefix}_sec_go"):
            answer = pasted
        if answer is not None:
            try:
                with session_scope(ctx.session_factory) as session:
                    change = el.apply_section(session, project_id, cid, index, answer, before=text, tool=tool, acknowledge_locked=unlock)
            except el.EditorialError as exc:
                st.error(str(exc))
                return
            forget(ctx, key, scope)
            _say(prefix, "success", f"The part was replaced ({change:+d} words). The rest of '{title}' is unchanged.")
            st.rerun()
        mine = [i for i, r in wanted if r["chapter"] == cid]
        if mine and st.button("It is good as it is", key=f"{prefix}_sec_keep"):
            with session_scope(ctx.session_factory) as session:
                el.close_rewrite(session, project_id, mine[0])
            st.rerun()


def render_facts(ctx: AppContext, project_id: str, prefix: str) -> None:
    """The facts of the plan and the statements the editor doubts, each to look up and tick."""
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        craft = cr.stored(session, project_id)
        planned = list(enumerate(craft.facts)) if craft else []
        doubts = el.open_facts(session, project_id)
        titles = {c.id: c.title for c in project.manuscript.chapters}
    left = [(i, f) for i, f in planned if not f.checked]
    if not planned and not doubts:
        return
    with st.expander(f"Facts to look up ({len(left) + len(doubts)})", icon=":material/search:", expanded=bool(doubts)):
        st.caption("Look each one up in a source you trust, then tick it. A tick is your word, not the app's. Facts without a tick are not stated as fact in "
                   "the next chapters.")
        for i, fact in planned:
            cols = st.columns([3, 2])
            done = cols[0].checkbox(fact.text, value=fact.checked, key=f"{prefix}_fact_{i}")
            note = cols[1].text_input("What you found (optional)", value=fact.note, key=f"{prefix}_factn_{i}", max_chars=300)
            if (done, " ".join(note.split())) != (fact.checked, fact.note) and (done or fact.checked):
                with session_scope(ctx.session_factory) as session:
                    cr.tick_fact(session, bf.get_project(session, project_id), i, done, note)
                st.rerun()
        for i, doubt in doubts:
            st.markdown(f"*{_plain(titles.get(doubt['chapter'], ''))}*: “{_plain(doubt['find'])}”  \n{_plain(doubt['check'])}")
            if st.button("I checked it, it is right", key=f"{prefix}_doubt_{i}"):
                with session_scope(ctx.session_factory) as session:
                    el.close_fact(session, project_id, i)
                st.rerun()


# --- its own page -------------------------------------------------------------------------------------------------------------

def render_page(ctx: AppContext) -> None:
    st.title("Edit and score a book")
    st.caption("Ten scores for any written book, what holds it back, and the editing steps that help. Every score comes from checks on your own text; a book "
               "never gets a high score just for being finished.")
    with session_scope(ctx.session_factory) as session:
        books = [(p.id, p.manuscript.title or p.working_title) for p in bf.list_projects(session)
                 if any(ms.latest_revision(session, c.id) is not None for c in p.manuscript.chapters)]
    if not books:
        st.info("No written book yet. Start one on the Create a book page.")
        theme.link("create-book", "Create a book")
        return
    names = theme.told_apart(books)
    pid = st.selectbox("Book", list(names), format_func=names.get, key="er_project")
    made = report_of(ctx, pid)
    render_summary(made, limit=5)
    render_details(ctx, pid, made, prefix="er")
    st.divider()
    st.subheader("Edit the text")
    render_editing(ctx, pid, made, prefix="er")
