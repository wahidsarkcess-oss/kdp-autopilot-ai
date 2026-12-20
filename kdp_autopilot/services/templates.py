"""Book templates: a fixed structure for every chapter of a workbook, a clinical skills manual and the like.

A template only adds guidance to the plan and chapter prompts (and, for clinical material, turns on the stricter
claim check). It never writes content itself and never marks anything as verified. The choice is kept per book in
its own setting, so books made before templates existed are unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import UserSetting
from kdp_autopilot.domain.enums import BookType
from kdp_autopilot.services import claims as claims_svc
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
_KEY = "project.template:"


@dataclass(frozen=True)
class BookTemplate:
    key: str
    label: str
    summary: str  # one line for the owner
    book_type: BookType
    parts: tuple[str, ...]  # the sections every chapter has, in order
    back_matter: str = ""  # what the plan should put at the end of the book (as its last chapter)
    clinical: bool = False  # every figure must also be verified before approval

    def plan_guidance(self) -> str:
        lines = [f"Template: {self.label}. {self.summary}",
                 "Give every chapter these sections, in this order: " + "; ".join(self.parts) + "."]
        if self.back_matter:
            lines.append(f"Make the last chapter: {self.back_matter}")
        if self.clinical:
            lines.append(CLINICAL_RULES)
        return "\n".join(lines)

    def chapter_guidance(self) -> str:
        lines = ["Structure every chapter with these ## sections, in this order: " + "; ".join(self.parts) + "."]
        if self.clinical:
            lines.append(CLINICAL_RULES)
        return "\n".join(lines)


# What a real nursing manuscript taught the app (v0.17.0): asking for [SOURCE NEEDED] after every clinical
# statement filled the book with markers and unsourced figures that Quality Control then blocked one by one.
CLINICAL_RULES = (
    "This is clinical material, and students will rely on it. Follow current, widely accepted guidance only. "
    "State a clinical figure, range, threshold, dose or timing only when one of the author's sources listed in "
    "this prompt supports it, and cite that source in brackets, for example (Royal College of Physicians, 2017). "
    "Never cite any other source and never invent a dose, value, threshold, study or statistic. Without such a "
    "source, teach the principle and tell the reader to use their organisation's chart, policy or the current "
    "national guideline instead of giving the figure; do not write [SOURCE NEEDED]. Do not use 'always', 'never', "
    "'usually', 'often' or 'commonly' with a clinical fact you are not citing. Put case studies, practice "
    "calculations, exercises, review questions and answers under their own ## headings (for example '## Case "
    "study', '## Practice', '## Review questions', '## Answers') and make clear that the patients in them are "
    "fictional. Remind the reader to follow their own organisation's policies and local protocols.")

TEMPLATES: tuple[BookTemplate, ...] = (
    BookTemplate(
        "educational_workbook", "Educational workbook",
        "Teach one idea at a time, then let the reader practise it.", BookType.WORKBOOK,
        ("Learning objectives", "Key ideas explained simply", "Worked example", "Practice exercises",
         "Reflection questions", "Chapter summary"),
        back_matter="Answer key: worked answers to every practice exercise in the book, by chapter."),
    BookTemplate(
        "nursing_clinical", "Nursing clinical skills manual",
        "Step-by-step clinical skills with rationales, safety points and competency checklists.", BookType.EDUCATIONAL,
        ("Learning objectives", "Indications and contraindications", "Equipment", "Preparation and patient safety",
         "Step-by-step procedure with the rationale for each step", "Safety alerts and common errors",
         "Documentation", "Competency checklist", "Case study", "Review questions"),
        back_matter="Answer key to the review questions, by chapter, with a short rationale for each answer.",
        clinical=True),
    BookTemplate(
        "practice_exercises", "Practice exercise book",
        "Mostly exercises, from easy to hard, with short explanations.", BookType.WORKBOOK,
        ("What you will practise", "Quick reminder of the method", "Warm-up exercises", "Core exercises",
         "Challenge exercises", "Check yourself"),
        back_matter="Answer key: answers to every exercise, by chapter."),
    BookTemplate(
        "case_studies", "Case study book",
        "Learn from realistic, clearly fictional scenarios and what they teach.", BookType.EDUCATIONAL,
        ("Learning objectives", "The scenario (fictional, with no real people or organisations)",
         "Questions to think about", "Discussion", "Key lessons", "Apply it yourself")),
    BookTemplate(
        "assessment_checklists", "Assessment and checklist book",
        "Checklists and self-assessments the reader can use again and again.", BookType.WORKBOOK,
        ("Purpose of this checklist", "How to use it", "The checklist", "Self-assessment questions",
         "Scoring and what it means", "Next steps"),
        back_matter="Answer key and scoring guide for the self-assessments, by chapter."),
)
BY_KEY = {t.key: t for t in TEMPLATES}


def template(key: str | None) -> BookTemplate | None:
    if key is None:
        return None
    if key not in BY_KEY:
        raise ValueError(f"Unknown book template: {key}")
    return BY_KEY[key]


def template_for(session: Session, project_id: str) -> BookTemplate | None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == _KEY + project_id))
    return BY_KEY.get(row.value) if row is not None else None


def set_template(session: Session, project_id: str, key: str | None, *, actor: str = OWNER) -> None:
    """Remember the book's template; a clinical template also turns on the stricter claim check (never off)."""
    chosen = template(key)
    row = session.scalar(select(UserSetting).where(UserSetting.key == _KEY + project_id))
    before = row.value if row is not None else None
    if before == key:
        return
    if chosen is None:
        if row is not None:
            session.delete(row)
    elif row is None:
        session.add(UserSetting(key=_KEY + project_id, value=chosen.key))
    else:
        row.value = chosen.key
    record_audit(session, "book_template_chosen", actor=actor, entity_type="project", entity_id=project_id,
                 details={"before": before, "after": key})
    if chosen is not None and chosen.clinical and not claims_svc.is_clinical(session, project_id):
        claims_svc.set_clinical(session, project_id, True, actor=actor)
    session.flush()
