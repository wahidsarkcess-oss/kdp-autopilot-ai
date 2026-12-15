"""Validated shapes for each Book Factory stage's answer.

A model's answer is parsed into these models; anything that does not fit is
refused with a plain explanation, so bad or partial output never reaches the
manuscript.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kdp_autopilot.domain.enums import BookType

CONCEPT_COUNT = 5


def _clean(value: str) -> str:
    return " ".join(value.split())


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


class Concept(_Strict):
    working_title: str = Field(min_length=3, max_length=200)
    premise: str = Field(min_length=30, max_length=2000)
    target_reader: str = Field(min_length=10, max_length=800)
    angle: str = Field(min_length=20, max_length=1500, description="What makes it different and useful")
    book_type: BookType
    estimated_pages: int | None = Field(default=None, ge=8, le=1000)

    @field_validator("working_title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _clean(value)

    @field_validator("book_type", mode="before")
    @classmethod
    def _book_type(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip().upper().replace(" ", "_").replace("-", "_")
        return value


class ConceptSet(_Strict):
    concepts: list[Concept]

    @model_validator(mode="after")
    def _five_distinct(self) -> "ConceptSet":
        if len(self.concepts) != CONCEPT_COUNT:
            raise ValueError(f"expected exactly {CONCEPT_COUNT} concepts, got {len(self.concepts)}")
        titles = [c.working_title.lower() for c in self.concepts]
        if len(set(titles)) != len(titles):
            raise ValueError("two concepts have the same working title")
        return self


class TitleCandidate(_Strict):
    title: str = Field(min_length=2, max_length=200)
    subtitle: str | None = Field(default=None, max_length=250)
    rationale: str | None = Field(default=None, max_length=800)

    @field_validator("title", "subtitle")
    @classmethod
    def _tidy(cls, value: str | None) -> str | None:
        return _clean(value) or None if value is not None else None


class TitleSet(_Strict):
    candidates: list[TitleCandidate] = Field(min_length=3, max_length=10)

    @model_validator(mode="after")
    def _distinct(self) -> "TitleSet":
        keys = [(c.title.lower(), (c.subtitle or "").lower()) for c in self.candidates]
        if len(set(keys)) != len(keys):
            raise ValueError("two title candidates are identical")
        return self


class ReaderProfile(_Strict):
    target_reader: str = Field(min_length=20, max_length=2000)
    reader_needs: list[str] = Field(min_length=2, max_length=10)
    learning_outcomes: list[str] = Field(min_length=3, max_length=12)
    reading_level: str = Field(min_length=2, max_length=100)
    age_range: str | None = Field(default=None, max_length=50)
    tone: str = Field(min_length=2, max_length=200)

    @field_validator("reader_needs", "learning_outcomes")
    @classmethod
    def _items(cls, values: list[str]) -> list[str]:
        cleaned = [_clean(v) for v in values if isinstance(v, str) and v.strip()]
        for item in cleaned:
            if not 5 <= len(item) <= 400:
                raise ValueError("each item must be between 5 and 400 characters")
        if len({v.lower() for v in cleaned}) != len(cleaned):
            raise ValueError("items repeat")
        return cleaned


class OutlineChapter(_Strict):
    title: str = Field(min_length=2, max_length=200)
    summary: str = Field(min_length=20, max_length=2000)
    key_points: list[str] = Field(min_length=1, max_length=15)

    @field_validator("title")
    @classmethod
    def _title(cls, value: str) -> str:
        return _clean(value)

    @field_validator("key_points")
    @classmethod
    def _points(cls, values: list[str]) -> list[str]:
        cleaned = [_clean(v) for v in values if isinstance(v, str) and v.strip()]
        if not cleaned:
            raise ValueError("at least one key point is required")
        if any(len(v) > 400 for v in cleaned):
            raise ValueError("each key point must be 400 characters or fewer")
        return cleaned


class Outline(_Strict):
    chapters: list[OutlineChapter] = Field(min_length=2, max_length=60)

    @model_validator(mode="after")
    def _distinct(self) -> "Outline":
        titles = [c.title.lower() for c in self.chapters]
        if len(set(titles)) != len(titles):
            raise ValueError("two chapters have the same title")
        return self


class ChapterBrief(_Strict):
    chapter_number: int = Field(ge=1, le=60)
    purpose: str = Field(min_length=20, max_length=2000)
    points_to_cover: list[str] = Field(min_length=1, max_length=20)
    activities: list[str] = Field(default_factory=list, max_length=15)
    target_words: int = Field(ge=50, le=20_000)

    @field_validator("points_to_cover", "activities")
    @classmethod
    def _items(cls, values: list[str]) -> list[str]:
        cleaned = [_clean(v) for v in values if isinstance(v, str) and v.strip()]
        if any(len(v) > 500 for v in cleaned):
            raise ValueError("each item must be 500 characters or fewer")
        return cleaned


class ChapterBriefSet(_Strict):
    briefs: list[ChapterBrief] = Field(min_length=1, max_length=60)

    def check_against(self, chapter_count: int) -> None:
        numbers = sorted(b.chapter_number for b in self.briefs)
        if numbers != list(range(1, chapter_count + 1)):
            raise ValueError(
                f"expected one brief for each of chapters 1-{chapter_count}, got chapter numbers {numbers}"
            )
