"""The facts of a book, one panel for each statement. UI only: every rule is in ``services.claim_records``.

Made for a phone. Three steps on top do the same for all statements at once (Claude finds sources, the app opens them, Claude
compares them with your words). Below, each statement has its own panel with its own source: there is no box that stands for
several statements. A person's own reading is the only step that ends in "Human verified", so it is never done for the author.
"""

from __future__ import annotations

from datetime import date

import streamlit as st

from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import gate
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import second_opinion as so
from kdp_autopilot.services import source_check as sc
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import risk as rk
from kdp_autopilot.verify import sources as src

PER_PAGE = 8
LOOKS = {fc.NOT_CHECKED: ("gray", "radio_button_unchecked"), fc.SUGGESTED: ("blue", "link"), fc.ACCESSED: ("blue", "travel_explore"), fc.INSUFFICIENT: ("orange", "help"), fc.SUPPORTED: ("green", "fact_check"),
         fc.CONTRADICTED: ("red", "cancel"), fc.HUMAN: ("green", "verified_user"), fc.CORRECTED: ("blue", "edit_note"), fc.RECHECK: ("orange", "update"), fc.SAID: ("orange", "person"), fc.NO_FACT: ("gray", "remove")}
RISKS = {rk.HIGH: "red", rk.MEDIUM: "orange", rk.LOW: "gray"}
COPY = ("Copy this prompt (the copy button is at its top right), paste it into a new chat at claude.ai, then copy Claude's whole answer and "
        "paste it in the box below.")
OPEN, RISKY, DONE, ALL = "To do", "Can harm somebody", "Settled", "All"
READ, NAME, WORDS, CORRECT, AGAIN, ASIDE, MORE = ("I read a source", "Name another source", "Copy in what a source says", "Correct the sentence", "Ask Claude about this one", "It is no fact", "Raise the risk, or start again")
VERDICTS = {"It says the same": rec.SUPPORTS, "It says something else": rec.CONTRADICTS, "It does not settle it": rec.INSUFFICIENT}
DONE_WORDS = {"SUGGESTED": "named a source", "OPENED": "opened the source", "NOT_OPENED": "could not open the source", "PASTED": "copied in the words of a source", "COMPARED": "compared the source with the statement", "READ": "read the source",
              "SAID": "said that it is right, without a source", "NO_FACT": "set it aside as no fact", "RESET": "opened it again", "RISK": "raised the risk", "PROPOSED": "suggested other words", "REJECTED": "rejected the suggested words", "CORRECTED": "corrected the sentence"}
AGREES = {rec.SUPPORTS: "it says the same", rec.CONTRADICTS: "it says something else", rec.INSUFFICIENT: "it does not settle it", rec.DEPENDS: "it is not always so"}


def _plain(text: object) -> str:
    return theme.md(" ".join(str(text).split()))


def _say(kind: str, text: str) -> None:
    st.session_state.setdefault("gate_says", []).append((kind, text))


def _do(ctx: AppContext, action, done: str) -> None:
    try:
        with session_scope(ctx.session_factory) as session:
            action(session)
    except (rec.RecordError, gate.GateError) as exc:
        st.error(str(exc))
        return
    _say("success", done)
    st.rerun()


def _sign(state: str) -> str:
    color, icon = LOOKS[state]
    return f":{color}[:material/{icon}: **{fc.STATE_LABELS[state]}**]"


# --- all of them at once --------------------------------------------------------------------------------------------------

# Only the LIST line says which statement each numbered line is about: the list waiting now may not be the one copied.
NEEDS_LIST = ("The answer must start with the LIST line from the prompt, so the app knows which statement each line is about. "
              "Copy Claude's whole answer, or ask Claude: 'Start your answer with the LIST line from my message.'")


def _find(ctx: AppContext, project_id: str, prefix: str, keys: tuple[str, ...] = ()) -> None:
    """Claude looks for sources, by copy and paste."""
    with session_scope(ctx.session_factory) as session:
        job = so.lookup_request(session, project_id, keys)
    if job is None:
        st.caption("There is nothing left to look for.")
        return
    waiting, request = job
    st.caption(COPY + " Turn on web search in that chat. What Claude names is a lead, not a proof.")
    st.code(request.prompt, language=None, wrap_lines=True, height=180)
    key, scope = f"{prefix}_look_answer", f"look-up:{project_id}" + (f":{keys[0][:16]}" if keys else "")
    answer = draft_text_area(ctx, "Paste Claude's answer here", key=key, scope=scope, height=140)
    if st.button("Read the answer", key=f"{prefix}_look_read"):
        if fc.read_list(answer) is None:
            st.error(NEEDS_LIST)
            return
        try:
            with session_scope(ctx.session_factory) as session:
                found = so.apply_lookup(session, project_id, waiting, answer)
        except (gate.GateError, rec.RecordError) as exc:
            st.error(str(exc))
            return
        forget(ctx, key, scope)
        _say("success", f"Claude named a source for {found['right'] + found['wrong'] + found['depends']}, doubts {found['wrong'] + found['depends']} and found nothing for {found['not found']}. Nobody has opened these sources yet.")
        st.rerun()


def _open(ctx: AppContext, project_id: str, prefix: str, rows: list[rec.Record], keys: tuple[str, ...] = ()) -> None:
    """The app opens the named addresses, when the owner allows it."""
    jobs = [(r, s) for r, s in rec.to_open(rows) if not keys or r.key in keys]
    hosts = list(dict.fromkeys(src.host_of(s.url) for _, s in jobs))
    with session_scope(ctx.session_factory) as session:
        allowed = sc.enabled(session)
    st.caption(f"The app visits {theme.plural(len({s.url for _, s in jobs}), 'page')} ({', '.join(theme.md(h) for h in hosts[:4])}{' and others' if len(hosts) > 4 else ''}) and keeps the sentences that speak about your statement. It never says by itself that a page agrees.")
    yes = allowed or st.checkbox("The app may open web addresses that I send it to", key=f"{prefix}_net", help="Only public https pages, only when you press the button, and never Amazon. You can switch it off on the Quality Control page.")
    if st.button("Open them now", key=f"{prefix}_open_go", icon=":material/travel_explore:", type="primary", disabled=not yes):
        try:
            with session_scope(ctx.session_factory) as session, st.spinner("Opening the pages..."):
                if not allowed:
                    sc.set_enabled(session, True)
                got = rec.open_sources(session, project_id, keys)
        except rec.RecordError as exc:
            st.error(str(exc))
            return
        _say("success" if got["opened"] else "warning", f"Opened {got['opened']}, and {got['about']} of them speak about the statement." + (f" {got['failed']} could not be opened: try another source for those, or open them yourself." if got["failed"] else ""))
        st.rerun()


def _compare(ctx: AppContext, project_id: str, prefix: str, keys: tuple[str, ...] = ()) -> None:
    """Claude reads the kept sentences of the sources against the statements, by copy and paste."""
    with session_scope(ctx.session_factory) as session:
        job = rec.compare_request(session, project_id, keys)
    if job is None:
        st.caption("There is nothing left to compare.")
        return
    items, prompt = job
    st.caption(COPY + " It holds the words of the sources, so Claude doesn't need the web for it.")
    st.code(prompt, language=None, wrap_lines=True, height=180)
    key, scope = f"{prefix}_cmp_answer", f"compare:{project_id}" + (f":{keys[0][:16]}" if keys else "")
    answer = draft_text_area(ctx, "Paste Claude's answer here", key=key, scope=scope, height=140)
    if st.button("Read the answer", key=f"{prefix}_cmp_read"):
        if fc.read_list(answer) is None:
            st.error(NEEDS_LIST)
            return
        try:
            with session_scope(ctx.session_factory) as session:
                count, made_up = rec.apply_compare(session, project_id, items, answer)
        except rec.RecordError as exc:
            st.error(str(exc))
            return
        forget(ctx, key, scope)
        _say("success", f"The source agrees with {count[rec.SUPPORTS]}, disagrees with {count[rec.CONTRADICTS]} and does not settle {count[rec.INSUFFICIENT]}, as Claude reads it." + (
            f" {made_up} answer(s) quoted words that are not in the source, and count as not settled." if made_up else ""))
        st.rerun()


def _steps(ctx: AppContext, project_id: str, rows: list[rec.Record], prefix: str) -> None:
    look, visit, compare = len(rec.to_look_up(rows)), len(rec.to_open(rows)), len(rec.to_compare(rows))
    if not (look or visit or compare):
        return
    names = {"1": f"1. Find sources ({look})", "2": f"2. Open them ({visit})", "3": f"3. Compare ({compare})"}
    have = [x for x, n in (("1", look), ("2", visit), ("3", compare)) if n]
    st.markdown("**For all at once**")
    step = st.segmented_control("For all at once", have, format_func=names.__getitem__, key=f"{prefix}_step", label_visibility="collapsed")
    if step == "1":
        _find(ctx, project_id, f"{prefix}_all")
    elif step == "2":
        _open(ctx, project_id, f"{prefix}_all", rows)
    elif step == "3":
        _compare(ctx, project_id, f"{prefix}_all")


# --- one statement ----------------------------------------------------------------------------------------------------------------

def _source_lines(s: rec.Source, subject: str) -> None:
    st.markdown(f"**Source:** {_plain(s.label)}" + (f"  \n:gray[{_plain(', '.join(x for x in (s.section, f'published {s.published}' if s.published else '', f'opened {s.accessed}' if s.accessed else 'not opened yet') if x))}]"))
    if s.url and not s.accessed:  # an opened page says more about itself below
        level, why = src.authority(s.url, subject)
        st.caption(f"{src.AUTHORITY_LABELS[level]}: {theme.md(why)}")
    if s.link:
        st.link_button(f"Open {src.host_of(s.link)}", s.link, icon=":material/open_in_new:")


def _inspected(e: rec.Event) -> None:
    look = e.inspection
    signs = {src.YES: ":green[✓]", src.NO: ":red[✕]", src.UNSURE: ":orange[!]", src.READER: ":gray[○]"}
    if look is not None:
        st.markdown("\n".join(f"- {signs.get(x.answer, ':gray[○]')} **{_plain(x.question)}** {_plain(x.detail)}" for x in look.looks))
        if e.detail.get("went_to"):
            st.caption(f"The address led to another site: {theme.md(e.detail['went_to'])}.")
        if e.detail.get("quote_there") is False:
            st.caption("Claude gave a sentence as the page's words. The app did not find that sentence on the page.")
    if e.excerpt:
        st.caption("What the source says, word for word:")
        for line in e.excerpt.split("\n")[:5]:
            st.markdown(f"> {_plain(line[:500])}")


def _evidence(r: rec.Record) -> None:
    """What is known about it, in the order it happened."""
    if (s := r.best_source) is not None:
        _source_lines(s, r.statement.subject)
    elif r.state == fc.SAID:
        st.caption("No source is on record. It rests on your word.")
    shown = next((e for e in reversed(r.fresh) if e.kind in ("OPENED", "PASTED") and (s is None or e.source is not None and e.source.key == s.key)), None) if r.best_source is not None else None
    if shown is not None:
        st.markdown(f"**Opened by {'the app' if shown.kind == 'OPENED' else 'you'} on {shown.at[:10]}**")
        _inspected(shown)
    elif (bad := r.last("NOT_OPENED")) is not None:
        st.warning(f"The app could not open it on {bad.at[:10]}: {theme.no_images(theme.md(bad.explanation))} The statement waits. Name another source, or open this one yourself.")
    d = r.deciding
    if d is not None and d.kind in ("READ", "COMPARED"):
        st.markdown(f"**{_plain(d.reviewer)}{f' on {d.at[:10]}' if d.at else ''}:** {AGREES.get(d.verdict, '')}." + (f" {_plain(d.explanation)}" if d.explanation else ""))
        if d.kind == "COMPARED" and d.excerpt:
            st.markdown(f"> {_plain(d.excerpt[:500])}")
    if r.disputed:
        st.warning("Another source on record says something else.")
    if r.replaces:
        st.caption(f"It took the place of: “{_plain(r.replaces[:300])}”")


def _pick_source(r: rec.Record, key: str, *, details: bool = True) -> rec.Source | None:
    """The boxes for one source of this one statement. A source on record can be taken over."""
    known = r.sources
    names = {s.key: s.label[:80] for s in known}
    choice = st.selectbox("Which source?", [*names, ""], format_func=lambda x: names.get(x, "Another source"), key=f"{key}_which") if known else ""
    old = next((s for s in known if s.key == choice), rec.Source())
    tail = (choice or "new")[:12]
    org = st.text_input("Who published it?", old.organisation, key=f"{key}_org_{tail}", max_chars=300, placeholder="for example: University of Minnesota Extension")
    title = st.text_input("Its exact title", old.title or old.name, key=f"{key}_title_{tail}", max_chars=400)
    url = st.text_input("Web address, if it has one", old.url, key=f"{key}_url_{tail}", max_chars=1000, placeholder="https://")
    name, published, accessed, section = old.name, old.published, old.accessed, old.section
    if details:
        section = st.text_input("Page or section", old.section, key=f"{key}_sec_{tail}", max_chars=300)
        with st.popover("Dates and another name"):
            name = st.text_input("Name of the source, if it differs", old.name if old.name != old.title else "", key=f"{key}_name_{tail}", max_chars=300)
            published = st.text_input("When it was published", old.published, key=f"{key}_pub_{tail}", max_chars=40)
            accessed = st.date_input("When you opened it", value=date.fromisoformat(old.accessed) if len(old.accessed) == 10 else date.today(), max_value=date.today(), key=f"{key}_acc_{tail}").isoformat()
    try:
        return rec.make_source(name=name, organisation=org, title=title, url=url, published=published, accessed=accessed if details else "", section=section)
    except rec.RecordError as exc:
        st.error(str(exc))
        return None


def _act(ctx: AppContext, project_id: str, r: rec.Record, key: str, locked: bool) -> None:
    s = r.statement
    options = [READ, NAME, WORDS, CORRECT, AGAIN, *([ASIDE] if s.risk != rk.HIGH else []), MORE]
    what = st.selectbox("What do you want to do?", options, index=None, placeholder="Choose", key=f"{key}_do")
    if what == READ:
        source = _pick_source(r, f"{key}_r")
        verdict = st.radio("What does it say about your sentence?", list(VERDICTS), index=None, key=f"{key}_verdict")
        words = st.text_area("What the source says about it, in your words", key=f"{key}_expl", height=90, max_chars=2000)
        reader = st.text_input("Who read it, if it was not you", key=f"{key}_who", max_chars=200, help="For example the nurse or electrician who checked it for you.")
        sure = st.checkbox("This source was opened and read by a person", key=f"{key}_sure")
        if st.button("Save it", key=f"{key}_read_go", type="primary", disabled=not (sure and verdict and source)):
            _do(ctx, lambda x: rec.read_by_person(x, project_id, r.key, VERDICTS[verdict], source, confirmed=sure, explanation=words, reader=reader), f"{s.id}: saved what the source says.")
    elif what == NAME:
        source = _pick_source(r, f"{key}_n", details=False)
        if st.button("Put it on the list", key=f"{key}_name_go", disabled=source is None or not source.key):
            _do(ctx, lambda x: rec.suggest(x, project_id, r.key, source), f"{s.id}: a source is named. Nobody has opened it yet.")
    elif what == WORDS:
        st.caption("For a book, or a page that the app can't open. Copy the sentence or two that speak about this.")
        source = _pick_source(r, f"{key}_w")
        words = st.text_area("The exact words of the source", key=f"{key}_words", height=110, max_chars=2400)
        if st.button("Keep these words", key=f"{key}_words_go", disabled=source is None):
            _do(ctx, lambda x: rec.paste_source(x, project_id, r.key, source, words), f"{s.id}: the words of the source are kept. Nobody has compared them yet.")
    elif what == CORRECT:
        _correct(ctx, project_id, r, key, locked)
    elif what == AGAIN:
        rows = [r]
        if rec.to_open(rows):
            _open(ctx, project_id, f"{key}_one", rows, (r.key,))
        elif rec.to_compare(rows):
            _compare(ctx, project_id, f"{key}_one", (r.key,))
        else:
            _find(ctx, project_id, f"{key}_one", (r.key,))
    elif what == ASIDE:
        note = st.text_input("Why is there nothing to look up?", key=f"{key}_aside", max_chars=400, placeholder="for example: my own opinion, or an invented example")
        if st.button("Set it aside", key=f"{key}_aside_go"):
            _do(ctx, lambda x: rec.set_aside(x, project_id, r.key, note), f"{s.id} is set aside.")
    elif what == MORE:
        if s.risk != rk.HIGH and st.button("A mistake here could harm somebody", key=f"{key}_risk"):
            _do(ctx, lambda x: rec.raise_risk(x, project_id, r.key), f"{s.id} now needs a person to read a strong source.")
        if r.fresh and st.button("Start again with this statement", key=f"{key}_reset"):
            _do(ctx, lambda x: rec.reopen(x, project_id, r.key), f"{s.id} is open again. What was recorded stays in its history.")


def _correct(ctx: AppContext, project_id: str, r: rec.Record, key: str, locked: bool) -> None:
    with session_scope(ctx.session_factory) as session:
        was = rec.passage_in(session, r)
    if was is None:
        st.info("The app can't change this one here (it is a row of a table, a fact of your plan, or it stands in the text twice). Change it in the Manuscript Editor.")
        return
    better = r.better
    if better:
        st.caption("Suggested by Claude. It is a suggestion, not a checked fact: compare it with the source." if rec.by_claude(r) else "You wrote these words down earlier.")
    st.markdown(f"Now: “{_plain(was)}”")
    text = st.text_area("The corrected words", better or was, key=f"{key}_new_{len(better)}", height=110, max_chars=2000)
    same = r.best_source is not None and st.checkbox(f"I read the source, and it says exactly this: {theme.md(r.best_source.label[:80])}", key=f"{key}_same")
    unlock = not locked or st.checkbox("The text is approved. Change it all the same: I will read and approve it again", key=f"{key}_unlock")
    sure = st.checkbox("Put these words into my book", key=f"{key}_put")
    if st.button("Correct it", key=f"{key}_fix_go", type="primary", disabled=not (sure and unlock)):
        _do(ctx, lambda x: rec.correct(x, project_id, r.key, text, confirmed=sure, acknowledge_locked=locked and unlock, source_says_so=same),
            f"{r.statement.id} is corrected in a new version of the text, and the chapter was checked again: the old words are gone. " + ("" if same else "The new words wait for a source."))
    if better and st.button("Reject the suggestion", key=f"{key}_no", type="tertiary"):
        _do(ctx, lambda x: rec.reject(x, project_id, r.key), f"{r.statement.id}: the suggestion is rejected. Your words stay.")


def _history(r: rec.Record) -> None:
    if not r.events:
        return
    with st.popover(f"Its history ({len(r.events)})"):
        for e in reversed(r.events[-30:]):
            st.markdown(f"**{e.at[:16].replace('T', ' ') or 'Earlier'}** · {_plain(e.reviewer or rec.BY_LABELS[e.by])} {DONE_WORDS.get(e.kind, e.kind.lower())}" + (f", {AGREES[e.verdict]}" if e.verdict in AGREES else "") + (f". {_plain(e.source.label)}" if e.source is not None else "") +
                        (f"  \n:gray[Before: {_plain(e.detail.get('was', ''))}]  \n:gray[After: {_plain(e.detail.get('text', ''))}]" if e.kind == "CORRECTED" else "") + (f"  \n:gray[{_plain(e.explanation[:300])}]" if e.explanation else "") + (f"  \n:gray[For text version {e.version_no}]" if e.version_no else ""))


def _panel(ctx: AppContext, project_id: str, r: rec.Record, *, prefix: str, locked: bool) -> None:
    s, key = r.statement, f"{prefix}_f{r.key[:14]}"
    _, icon = LOOKS[s.state]
    short = s.text if len(s.text) <= 70 else s.text[:68].rsplit(" ", 1)[0] + "..."
    with st.expander(f"{s.id} · {fc.STATE_LABELS[s.state]}{' · can harm' if s.risk == rk.HIGH else ''}: {theme.md(short)}", icon=f":material/{icon}:"):
        st.markdown(f"“{_plain(s.text)}”  \n:gray[{_plain(s.chapter or 'From your plan')}{f', under “{_plain(s.before)}”' if s.before and s.before != s.chapter else ''}]")
        st.markdown(f"{_sign(s.state)} · :{RISKS[s.risk]}[{rk.RISK_SHORT[s.risk]}]")
        st.caption(f"{fc.STATE_MEANS[s.state]} {theme.md(s.why)}")
        _evidence(r)
        if s.risk == rk.HIGH and not s.settled:
            st.caption("Only a person who reads a strong source can settle this one. The app and Claude don't replace a professional.")
        if r.better and r.state != fc.HUMAN:
            st.info(f"Suggested correction: “{_plain(r.better)}” Choose '{CORRECT}' to use, change or reject it.")
        _act(ctx, project_id, r, key, locked)
        _history(r)


def _add(ctx: AppContext, project_id: str, r: gate.GateReport, prefix: str) -> None:
    maybe = r.made.evidence.maybe
    with st.popover("Add a statement that the app missed", icon=":material/add:"):
        with session_scope(ctx.session_factory) as session:
            chapters = {c.id: c.title for c in bf.get_project(session, project_id).manuscript.chapters}
        if maybe:
            picked = st.selectbox("The app is not sure about these", [None, *range(len(maybe))], format_func=lambda i: "Choose a sentence" if i is None else maybe[i].text[:120], key=f"{prefix}_maybe")
            if picked is not None and st.button("Put it on the list", key=f"{prefix}_maybe_go"):
                m = maybe[picked]
                _do(ctx, lambda x: rec.add_statement(x, project_id, m.chapter_id, m.text), "The statement is on the list.")
        where = st.selectbox("Chapter", list(chapters), format_func=chapters.get, key=f"{prefix}_add_ch")
        words = st.text_area("The exact sentence", key=f"{prefix}_add_words", height=80, max_chars=1200)
        if st.button("Add it", key=f"{prefix}_add_go"):
            _do(ctx, lambda x: rec.add_statement(x, project_id, where, words), "The statement is on the list.")


def render(ctx: AppContext, project_id: str, r: gate.GateReport, *, prefix: str) -> None:
    """Every statement of the book with its own source."""
    rows = r.made.evidence.records
    if not rows:
        return
    told = r.made.evidence.tally
    left = [x for x in rows if not x.statement.settled]
    st.markdown(f"#### Facts and their sources ({len(left)} to do)" if left else "#### Facts and their sources")
    st.caption(f"{told.total} statements: {told.human} confirmed by a person, {told.supported} supported by a source that Claude read, {told.contradicted} contradicted, {told.unresolved} to do.")
    _steps(ctx, project_id, rows, f"{prefix}_fx")
    groups = {OPEN: left, RISKY: [x for x in rows if x.statement.risk == rk.HIGH], DONE: [x for x in rows if x.statement.settled], ALL: rows}
    have = [name for name, x in groups.items() if x]
    which = st.segmented_control("Show", have, default=have[0], key=f"{prefix}_fx_which", label_visibility="collapsed") or have[0]
    rank = {state: n for n, state in enumerate((fc.CONTRADICTED, fc.RECHECK, fc.CORRECTED, fc.INSUFFICIENT, fc.ACCESSED, fc.SUGGESTED, fc.NOT_CHECKED))}
    chosen = sorted(groups.get(which, left), key=lambda x: (not x.doubted, x.state != fc.CONTRADICTED, rk.RISK_ORDER[x.statement.risk], rank.get(x.state, 9), x.statement.number))
    pages = (len(chosen) - 1) // PER_PAGE + 1
    page = st.selectbox("Page", range(1, pages + 1), key=f"{prefix}_fx_page_{which}", format_func=lambda n: f"Page {n} of {pages}") if pages > 1 else 1
    with session_scope(ctx.session_factory) as session:
        locked = ms.is_locked(session, bf.get_project(session, project_id).manuscript.id)
    for x in chosen[(page - 1) * PER_PAGE:page * PER_PAGE]:
        _panel(ctx, project_id, x, prefix=f"{prefix}_fx", locked=locked)
    _add(ctx, project_id, r, f"{prefix}_fx")
