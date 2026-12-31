"""Two optional helpers for the publication check, both by copy and paste, both meant for a new chat.

* **A cold reading**: somebody who knows nothing of the book's history reads the finished text and lists only problems
  (``verify.second_read``). It gives no scores, and nothing goes into the text by itself.
* **Looking statements up**: Claude searches the web for the statements nobody checked and names a source for each
  (``verify.facts``). A named source is a lead, not a proof: the owner opens it and says so.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.orm import Session

from kdp_autopilot.ai.base import GenerationRequest
from kdp_autopilot.factory import additions, prompts
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services import editorial as el
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services import verification as vf
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.gate import GateError
from kdp_autopilot.verify import facts as fc
from kdp_autopilot.verify import second_read as sr

OWNER = "owner"


@dataclass(frozen=True)
class Reading:
    chapter_ids: tuple[int, ...]
    titles: tuple[str, ...]
    left_after: int
    request: GenerationRequest


def _written(session: Session, project) -> dict[int, tuple[int, str, str]]:
    return {c.id: (c.position, c.title, rev.content) for c in project.manuscript.chapters if (rev := ms.latest_revision(session, c.id)) is not None}


def reading_request(session: Session, project_id: str) -> Reading | None:
    """The next chapters for a cold reading, as many as fit in one message (None when every chapter was read)."""
    project = bf.get_project(session, project_id)
    texts = _written(session, project)
    read, _ = vf.reading(session, project_id, {cid: t[2] for cid, t in texts.items()})
    waiting = [cid for cid in texts if cid not in read]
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
    return Reading(tuple(chosen), tuple(texts[c][1] for c in chosen), len(waiting) - len(chosen), GenerationRequest("COLD_READING", prompts.SYSTEM_RULES, prompt, max_output_tokens=8_000))


def apply_reading(session: Session, project_id: str, chapter_ids: tuple[int, ...], answer: str, *, actor: str = OWNER) -> tuple[int, int]:
    """Put the problems of a reading on the list. Returns (problems kept, problems whose words are not in the text)."""
    if not (answer or "").strip():
        raise GateError("Paste Claude's answer first; the box is empty.")
    project = bf.get_project(session, project_id)
    texts = {cid: t for cid, t in _written(session, project).items() if cid in chapter_ids}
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
            kept.append((cid, f))
    if found and not kept:
        raise GateError("Nothing in this answer quotes these chapters, so it can't be a reading of them. Copy the prompt again and paste the answer to it.")
    vf.keep_reading(session, project_id, {cid: t[2] for cid, t in texts.items()}, kept)
    record_audit(session, "cold_reading_added", actor=actor, entity_type="project", entity_id=project_id, details={"chapters": len(texts), "problems": len(kept), "left_out": lost})
    return len(kept), lost


def lookup_request(session: Session, project_id: str) -> tuple[list[fc.Statement], GenerationRequest] | None:
    """The next statements for Claude to look up on the web (None when none waits)."""
    project = bf.get_project(session, project_id)
    waiting = [s for s in el.report(session, project_id).evidence.statements if s.state == fc.WAITING][:fc.PER_ROUND]
    if not waiting:
        return None
    return waiting, GenerationRequest("LOOK_UP", "", fc.lookup_prompt(project.manuscript.title or "", waiting), max_output_tokens=6_000)


def apply_lookup(session: Session, project_id: str, waiting: list[fc.Statement], answer: str, *, actor: str = OWNER) -> dict[str, int]:
    """Keep what Claude found: {"right": ..., "wrong": ..., "depends": ..., "not found": ...}."""
    looked = fc.read_lookup(answer, waiting)
    if not looked:
        raise GateError("No line of the answer could be read. Each one must look like '1 | right | the source | its web address'. Copy Claude's whole answer.")
    vf.keep_lookup(session, project_id, looked)
    out = {name: sum(x.verdict == name for x in looked) for name in ("right", "wrong", "depends", "not found")}
    record_audit(session, "statements_looked_up_by_claude", actor=actor, entity_type="project", entity_id=project_id, details=out)
    return out
