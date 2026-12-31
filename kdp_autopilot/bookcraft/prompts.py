"""The parts of the prompts that depend on the kind of book.

``services.quick_book`` puts them together with the topic, the plan and the author's sources. Each kind brings its own
planning and writing rules (``kinds``), so a novel is never planned like a guide, and a workbook never written like an
essay. The fixed rules (nothing invented, nothing copied) are sent with every prompt.
"""

from __future__ import annotations

import json

from kdp_autopilot.bookcraft import kinds as k
from kdp_autopilot.bookcraft.notes import MARK
from kdp_autopilot.bookcraft.plan import ChapterPlan, Craft

DEPTHS: dict[str, tuple[str, str]] = {
    "usual": ("Usual for this kind of book", ""),
    "starter": ("Lighter: first steps for complete beginners",
                "Depth: the reader is a complete beginner. Cover fewer things and explain each one fully; leave out "
                "rare cases."),
    "deep": ("Deeper: for readers who know the basics",
             "Depth: the reader already knows the basics. Skip the usual introduction, go into hard cases, trade-offs "
             "and reasons, and say where experts disagree."),
}


def kind_menu() -> str:
    return "\n".join(f"- {x.key}: {x.label}. {x.hint}" for x in k.KINDS.values())


def planning(kind: k.WrittenKind | None) -> str:
    """How to plan this kind of book, and what else the plan must hold."""
    think = """Before you write the plan, work out (and use, but do not show your working):
- who buys this, what they already tried, and what they would complain about in the books they can get now;
- the few things this book must do better, and what it will leave out;
- which facts you are sure of, and which the author must look up. List the second kind in "facts_to_check" as a plain question or statement, without inventing a figure or a source."""
    if kind is None:
        return (f"Kind of book: choose the one that suits the topic best and give its key in \"kind\":\n{kind_menu()}\n"
                f"Then plan it the way a good editor of that kind of book would.\n\n{think}")
    return f"Kind of book: {kind.label}.\nHow to plan this kind of book:\n{kind.plan_rules}\n\n{think}"


def bible(craft: Craft | None) -> str:
    """The fixed facts of the book: people, places, terms, what is promised. The same in every prompt."""
    if craft is None:
        return ""
    lines = []
    if craft.promise:
        lines.append(f"What this book promises: {craft.promise}")
    if craft.style:
        lines.append(f"Way of writing: {craft.style}")
    if craft.pov:
        lines.append(f"Point of view and tense: {craft.pov}")
    if craft.setting:
        lines.append(f"Setting: {craft.setting}")
    if craft.characters:
        lines.append("People (never change these):")
        for p in craft.characters:
            bits = [p.role, f"age {p.age}" if p.age else "", p.looks, f"wants: {p.wants}" if p.wants else "",
                    f"talks: {p.voice}" if p.voice else ""]
            lines.append(f"- {p.name}: " + "; ".join(b for b in bits if b))
    if craft.terms:
        lines.append("Terms (use each word in this sense only):")
        lines += [f"- {t.term}: {t.meaning}" for t in craft.terms]
    if craft.entry_parts:
        lines.append("Parts of every entry, in this order: " + "; ".join(craft.entry_parts))
    if craft.threads:
        lines.append("Threads that must pay off:")
        lines += [f"- {t.what} (opens in {t.opens or '?'}, ends in {t.closes or '?'})" for t in craft.threads]
    unchecked = [f.text for f in craft.facts if not f.checked]
    if unchecked:
        lines.append("Not checked yet by the author. Do not state these as fact; write around them or leave the "
                     "figure out:")
        lines += [f"- {t}" for t in unchecked]
    checked = [f"{f.text}" + (f" ({f.note})" if f.note else "") for f in craft.facts if f.checked]
    if checked:
        lines.append("Checked by the author; you may state these:")
        lines += [f"- {t}" for t in checked]
    return "\n".join(lines)


def chapter_extras(kind: k.WrittenKind, plan: ChapterPlan) -> str:
    """What the plan adds to one chapter's brief."""
    lines = []
    if plan.objectives:
        lines.append("What must change in it:" if kind.fiction else "Objectives:")
        lines += [f"  - {o}" for o in plan.objectives]
    if plan.new_value:
        lines.append(f"What only this {kind.chapter_word} gives: {plan.new_value}")
    if plan.opening:
        lines.append(f"How it starts: {plan.opening}")
    if plan.visual and kind.blocks:
        lines.append(f"A figure or table that may help here: {plan.visual}")
    if plan.picture and kind.key == "childrens":
        lines.append(f"What the picture will show (do not describe it in the text): {plan.picture}")
    return "\n".join(lines)


def writing(kind: k.WrittenKind) -> str:
    """How to write this kind of book, and the special blocks it may use."""
    from kdp_autopilot.bookcraft.kinds import _NO_TICS
    parts = [f"How to write this kind of book ({kind.label}):", kind.chapter_rules]
    if not kind.fiction:
        parts += ["", _NO_TICS]
    if kind.blocks:
        parts += ["", kind.blocks]
    return "\n".join(parts)


def notes_request(kind: k.WrittenKind, titles: list[str]) -> str:
    example = {"chapters": {t: {"summary": "two or three sentences: what it said or what happened",
                                "facts": ["a fact later chapters must keep (age, place, figure, who knows what)"],
                                "terms": ["a term it introduced"], "examples": ["an example or scene it used"],
                                "open": ["a question it leaves for later"]} for t in titles[:1]}}
    return (f"After the last {kind.chapter_word}, on a line of its own, write {MARK} and then one JSON object with a "
            f"note for each {kind.chapter_word} you wrote (the app removes it from the book and uses it to keep later "
            f"{kind.chapters_word} consistent):\n" + json.dumps(example, ensure_ascii=False))


def continue_request(kind: k.WrittenKind, title: str, so_far: str, target: int | None) -> str:
    """Finish a chapter that stopped partway, from exactly where it stopped."""
    done = len(so_far.split())
    left = f" About {max(80, (target or done * 2) - done):,} words are left." if target or done else ""
    tail = so_far[-1800:]
    if len(so_far) > 1800:
        tail = tail[tail.find("\n") + 1:] if "\n" in tail[:300] else tail
    return (f"The {kind.chapter_word} \"{title}\" stopped partway. Do not write it again. Here is how it ends so far:\n"
            f"\"\"\"\n{tail}\n\"\"\"\n"
            f"Continue from exactly that point, in the same voice, and finish the {kind.chapter_word}.{left} Start with "
            f"the line \"# {title}\" and then the next words only: repeat nothing that is already there.")


def section_request(kind: k.WrittenKind, title: str, heading: str, passage: str, before: str, after: str,
                    reasons: list[str], wish: str) -> str:
    """Write one section again without touching the rest of its chapter."""
    why = "\n".join(f"- {r}" for r in reasons) or "- it is weaker than the rest"
    more = f"\nThe author's own wish: {wish}" if wish.strip() else ""
    return f"""Task: write ONE part of the {kind.chapter_word} "{title}" again. Everything else stays as it is.

What is wrong with it now:
{why}{more}

The words just before it:
\"\"\"
{before[-900:] or '(it is the start)'}
\"\"\"

The part to write again{f' (under the heading "{heading}")' if heading else ''}:
\"\"\"
{passage}
\"\"\"

The words just after it:
\"\"\"
{after[:600] or '(it is the end)'}
\"\"\"

Keep its facts, names, numbers and purpose, and about the same length unless the reason above says otherwise. It must join the words before and after it. {'Keep its heading line. ' if heading else ''}Reply with the new part only."""
