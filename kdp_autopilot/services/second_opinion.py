"""Two helpers for the publication check, both by copy and paste, both meant for a new chat.

* **A cold reading**: somebody who knows nothing of the book's history reads the finished text and lists only problems
  (``verify.second_read``). It gives no scores, and nothing goes into the text by itself.
* **Looking statements up**: Claude searches the web for the statements nobody checked and names a source for each
  (``verify.facts``). A named source is a lead, not a proof: what happens with it is in ``services.claim_records``.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.db.models import ChapterRevision
from kdp_autopilot.factory import additions, prompts
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import claim_records as rec
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import gate
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import second_read as sr

OWNER = "owner"
GateError = gate.GateError


@dataclass(frozen=True)
class Reading:
    chapter_ids: tuple[int, ...]
    titles: tuple[str, ...]
    left_after: int
    request: GenerationRequest
    code: str = ""  # the READING line: which chapters, and which text of each, the prompt holds


# The first line of the answer to a cold reading: every chapter of the prompt with the start of its text's fingerprint. The
# chapters waiting can change between copying the prompt and pasting the answer (a chapter edited, a finding corrected), so
# the answer counts only for the chapters on this line whose text is still the one that was read.
_READING = re.compile(r"={2,}\s*READING\s+((?:\d+:[0-9a-f]{6}[\s,]*)+)={2,}", re.I)


def _print(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:6]


def reading_code(texts: dict[int, tuple[int, str, str]], chapter_ids) -> str:
    return "=== READING " + " ".join(f"{cid}:{_print(texts[cid][2])}" for cid in chapter_ids) + " ==="


def _still_read(session: Session, chapter_id: int, fingerprint: str, text: str) -> bool:
    """The chapter's text is the one the prompt held, or differs from it by a small correction only: the same rule as after a reading
    (``services.verification``)."""
    if _print(text) == fingerprint:
        return True
    rows = session.scalars(select(ChapterRevision.content).where(ChapterRevision.chapter_id == chapter_id).order_by(ChapterRevision.revision_no.desc()))
    old = next((content for content in rows if _print(content) == fingerprint), None)
    return old is not None and vf.small_change(old, text)


def read_code(answer: str) -> list[tuple[int, str]] | None:
    """The (chapter id, fingerprint) pairs of an answer's READING line, or None when it has none."""
    m = _READING.search(answer or "")
    if not m:
        return None
    return [(int(a), b.lower()) for a, b in re.findall(r"(\d+):([0-9a-f]{6})", m.group(1), re.I)]


def _written(session: Session, project) -> dict[int, tuple[int, str, str]]:
    return {c.id: (c.position, c.title, rev.content) for c in project.manuscript.chapters if (rev := ms.latest_revision(session, c.id)) is not None}


def reading_request(session: Session, project_id: str) -> Reading | None:
    """The next chapters for a cold reading, as many as fit in one message (None when none waits). A chapter where a serious finding of an earlier
    reading was corrected is read again, together with the chapter it disagreed with."""
    project = bf.get_project(session, project_id)
    texts = _written(session, project)
    read, _ = vf.reading(session, project_id, {cid: t[2] for cid, t in texts.items()})
    again = gate.to_read_again(session, project_id)
    waiting = [cid for cid in texts if cid not in read or cid in again]
    chosen, words = [], 0
    for cid in waiting:
        n = len(texts[cid][2].split())
        if chosen and words + n > sr.WORDS_PER_READ:
            break
        chosen.append(cid)
        words += n
    if not chosen:
        return None
    craft, m = cr.craft_for(session, project), project.manuscript
    first = min(texts[cid][0] for cid in chosen)
    earlier = cr.story_so_far(session, project, first) if first > 1 else ""
    prompt = sr.prompt(craft.spec, title=m.title or project.working_title or "", reader=" ".join(x for x in (m.target_reader or "", f"(ages {m.age_range})" if m.age_range else "") if x),
                       promise=m.subtitle or "", chapters=[texts[cid] for cid in chosen], others=f"What came before these chapters:\n{earlier}\n" if earlier else "")
    code = reading_code(texts, chosen)
    prompt += f"\n\nWhatever you find, start your answer with this line, exactly as it is here:\n{code}"
    return Reading(tuple(chosen), tuple(texts[c][1] for c in chosen), len(waiting) - len(chosen), GenerationRequest("COLD_READING", prompts.SYSTEM_RULES, prompt, max_output_tokens=8_000),
                   code)


def apply_reading(session: Session, project_id: str, chapter_ids: tuple[int, ...], answer: str, *, actor: str = OWNER,
                  changed: list[str] | None = None) -> tuple[int, int]:
    """Put the problems of a reading on the list. Returns (problems kept, problems whose words are not in the text).

    An answer with a READING line counts for exactly the chapters on it whose text has not changed since the prompt was made
    (their titles go into ``changed`` when they have); ``chapter_ids`` is then not used. Without one, it counts for
    ``chapter_ids``, which must be the chapters of the prompt that was answered."""
    if not (answer or "").strip():
        raise GateError("Paste Claude's answer first; the box is empty.")
    project = bf.get_project(session, project_id)
    whole = _written(session, project)
    code = read_code(answer)
    if code is not None:
        same = [cid for cid, fingerprint in code if cid in whole and _still_read(session, cid, fingerprint, whole[cid][2])]
        if changed is not None:
            changed.extend(whole[cid][1] if cid in whole else "a chapter that is gone" for cid, _ in code if cid not in same)
        if not same:
            raise GateError("Every chapter of that reading changed after the prompt was made, so the answer is about text that is no "
                            "longer in the book. Copy the new prompt and paste the answer to it.")
        chapter_ids = tuple(same)
    texts = {cid: t for cid, t in whole.items() if cid in chapter_ids}
    found, nothing = sr.read(answer)
    if not found and not nothing:
        raise GateError("No problems could be found in the answer. It must have lines such as '=== PROBLEM 1 | chapter 3 | sum | serious ===', or '=== NOTHING FOUND ==='.")
    by_number = {t[0]: (cid, t[2]) for cid, t in texts.items()}
    kept, lost = [], 0
    for f in found:
        cid, text = by_number.get(f.chapter, (None, ""))
        if cid is None or additions.locate(text, f.find) is None:
            cid = next((c for c, t in texts.items() if additions.locate(t[2], f.find) is not None), None)
        if cid is None:
            lost += 1
        else:
            kept.append((cid, _with_other_place(f, whole)))
    if found and not kept:
        raise GateError("Nothing in this answer quotes these chapters, so it can't be a reading of them. Copy the prompt again and paste the answer to it.")
    vf.keep_reading(session, project_id, {cid: t[2] for cid, t in texts.items()}, kept)
    record_audit(session, "cold_reading_added", actor=actor, entity_type="project", entity_id=project_id, details={"chapters": len(texts), "problems": len(kept), "left_out": lost})
    return len(kept), lost


def _with_other_place(f: sr.Found, texts: dict[int, tuple[int, str, str]]) -> sr.Found:
    """The finding with the chapter id of its other place, or without one when its words stand nowhere in the book."""
    if not f.other:
        return f
    order = sorted(texts, key=lambda cid: texts[cid][0] != f.other_chapter)  # the chapter it names first, then the rest
    where = next((cid for cid in order if additions.locate(texts[cid][2], f.other) is not None), None)
    return replace(f, other=f.other if where is not None else "", other_chapter=where or 0)


def lookup_request(session: Session, project_id: str, keys: tuple[str, ...] = ()) -> tuple[list[fc.Statement], GenerationRequest] | None:
    """The next statements for Claude to look up on the web (None when none waits). ``keys`` asks for these again."""
    project = bf.get_project(session, project_id)
    waiting = rec.to_look_up(el.report(session, project_id).evidence.records, keys)[:fc.PER_ROUND]
    if not waiting:
        return None
    return waiting, GenerationRequest("LOOK_UP", "", fc.lookup_prompt(project.manuscript.title or "", waiting), max_output_tokens=6_000)


def apply_lookup(session: Session, project_id: str, waiting: list[fc.Statement], answer: str, *, actor: str = OWNER) -> dict[str, int]:
    """Keep what Claude found: {"right": ..., "wrong": ..., "depends": ..., "not found": ...}. All of it is a suggestion: nothing is
    verified by it."""
    listed = fc.read_list(answer)
    if listed is not None:  # the LIST line says which statement each number was: any that may still be looked up
        waiting = [r.statement for r in rec.records(session, project_id) if r.state != fc.NO_FACT] or waiting
        if not set(listed) & {fc.short_key(x.key) for x in waiting}:
            raise GateError("Every statement of that answer was corrected, set aside or taken out after the prompt was made, so nothing "
                            "was kept. Copy the new prompt and paste the answer to it.")
    looked = fc.read_lookup(answer, waiting)
    if not looked:
        raise GateError("No line of the answer could be read. Each one must look like '1 | right | the organization | the title | its web address | its date | the sentence of the page'. Copy Claude's whole answer.")
    rec.apply_lookup(session, project_id, looked)
    out = {name: sum(x.verdict == name for x in looked) for name in ("right", "wrong", "depends", "not found")}
    record_audit(session, "statements_looked_up_by_claude", actor=actor, entity_type="project", entity_id=project_id, details=out)
    return out
