"""Configurable KDP print and eBook specifications, and the layout calculations built on them.

KDP changes its rules from time to time, so nothing here is a hard-coded
limit. ``DEFAULT_SPEC`` holds the values this build starts with (taken from
KDP's published paperback and eBook guidance as known when Phase 5 was
written). The owner can change every number in Cover Studio; the edited
profile is saved in the database, and each production build stores a copy of
the profile it used. Compare the values with KDP's own help pages before
publishing.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from kdp_autopilot.domain.enums import PaperType

POINTS_PER_INCH = 72.0


class TrimSize(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    width_in: float = Field(gt=2, lt=20)
    height_in: float = Field(gt=2, lt=20)

    @property
    def key(self) -> str:
        return f"{self.width_in:g}x{self.height_in:g}"

    @property
    def label(self) -> str:
        return f'{self.width_in:g}" x {self.height_in:g}"'


class PageLimits(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    min_pages: int = Field(ge=1, le=2000)
    max_pages: int = Field(ge=1, le=2000)
    page_thickness_in: float = Field(gt=0, lt=0.02)  # spine width added per page

    @model_validator(mode="after")
    def _ordered(self) -> "PageLimits":
        if self.min_pages > self.max_pages:
            raise ValueError("min_pages must not be above max_pages")
        return self


class GutterStep(BaseModel):
    """Inside margin needed for books up to ``max_pages`` pages."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_pages: int = Field(ge=1, le=2000)
    inside_margin_in: float = Field(gt=0, lt=3)


class KdpSpec(BaseModel):
    """Every KDP number the production studio uses. All of them can be edited by the owner."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    profile_note: str = Field(
        default="Starting values from KDP's published guidance as known when this build was written. "
                "Compare with KDP's current help pages before publishing.", max_length=500)
    trim_sizes: tuple[TrimSize, ...]
    bleed_in: float = Field(gt=0, lt=1)
    min_outside_margin_no_bleed_in: float = Field(gt=0, lt=3)
    min_outside_margin_bleed_in: float = Field(gt=0, lt=3)
    gutter_steps: tuple[GutterStep, ...]
    paper: dict[PaperType, PageLimits]
    spine_text_min_pages: int = Field(ge=1, le=2000)
    spine_text_margin_in: float = Field(ge=0, lt=1)
    cover_safe_margin_in: float = Field(ge=0, lt=2)
    barcode_width_in: float = Field(ge=0, lt=6)
    barcode_height_in: float = Field(ge=0, lt=6)
    barcode_offset_in: float = Field(ge=0, lt=3)
    min_image_dpi: int = Field(ge=72, le=1200)
    kindle_cover_width_px: int = Field(ge=100, le=10000)
    kindle_cover_height_px: int = Field(ge=100, le=10000)
    kindle_cover_min_width_px: int = Field(ge=100, le=10000)
    kindle_cover_min_height_px: int = Field(ge=100, le=10000)
    dimension_tolerance_in: float = Field(default=0.01, ge=0, lt=0.2)

    @field_validator("trim_sizes")
    @classmethod
    def _trims(cls, value):
        if not value:
            raise ValueError("at least one trim size is needed")
        keys = [t.key for t in value]
        if len(set(keys)) != len(keys):
            raise ValueError("trim sizes must be unique")
        return value

    @field_validator("gutter_steps")
    @classmethod
    def _gutters(cls, value):
        if not value:
            raise ValueError("at least one gutter step is needed")
        pages = [s.max_pages for s in value]
        if pages != sorted(set(pages)):
            raise ValueError("gutter steps must have increasing page counts")
        inches = [s.inside_margin_in for s in value]
        if inches != sorted(inches):
            raise ValueError("gutter margins must not shrink as page counts grow")
        return value

    @field_validator("paper")
    @classmethod
    def _paper(cls, value):
        missing = [p.value for p in PaperType if p not in value]
        if missing:
            raise ValueError("page limits are missing for: " + ", ".join(missing))
        return value

    @model_validator(mode="after")
    def _consistent(self) -> "KdpSpec":
        if self.min_outside_margin_bleed_in < self.min_outside_margin_no_bleed_in:
            raise ValueError("the outside margin with bleed must not be smaller than without bleed")
        if (self.kindle_cover_min_width_px > self.kindle_cover_width_px
                or self.kindle_cover_min_height_px > self.kindle_cover_height_px):
            raise ValueError("the Kindle cover minimum must not be above the recommended size")
        return self

    def trim(self, key: str) -> TrimSize:
        for t in self.trim_sizes:
            if t.key == key:
                return t
        raise ValueError(f"Trim size {key} is not in the KDP specification profile")


DEFAULT_SPEC = KdpSpec(
    trim_sizes=tuple(TrimSize(width_in=w, height_in=h) for w, h in (
        (5, 8), (5.06, 7.81), (5.25, 8), (5.5, 8.5), (6, 9), (6.14, 9.21), (6.69, 9.61), (7, 10), (7.44, 9.69),
        (7.5, 9.25), (8, 10), (8.25, 6), (8.25, 8.25), (8.5, 8.5), (8.5, 11), (8.27, 11.69), (8.25, 11))),
    bleed_in=0.125,
    min_outside_margin_no_bleed_in=0.25,
    min_outside_margin_bleed_in=0.375,
    gutter_steps=tuple(GutterStep(max_pages=p, inside_margin_in=m) for p, m in (
        (150, 0.375), (300, 0.5), (500, 0.625), (700, 0.75), (828, 0.875))),
    paper={
        PaperType.BW_WHITE: PageLimits(min_pages=24, max_pages=828, page_thickness_in=0.002252),
        PaperType.BW_CREAM: PageLimits(min_pages=24, max_pages=776, page_thickness_in=0.0025),
        PaperType.STANDARD_COLOR_WHITE: PageLimits(min_pages=72, max_pages=600, page_thickness_in=0.002252),
        PaperType.PREMIUM_COLOR_WHITE: PageLimits(min_pages=24, max_pages=828, page_thickness_in=0.002347),
    },
    spine_text_min_pages=80,
    spine_text_margin_in=0.0625,
    cover_safe_margin_in=0.125,
    barcode_width_in=2.0,
    barcode_height_in=1.2,
    barcode_offset_in=0.25,
    min_image_dpi=300,
    kindle_cover_width_px=1600,
    kindle_cover_height_px=2560,
    kindle_cover_min_width_px=625,
    kindle_cover_min_height_px=1000,
)


def spec_from_json(raw: str | None) -> KdpSpec:
    """The saved profile, or the defaults when nothing valid is saved."""
    if not raw:
        return DEFAULT_SPEC
    return KdpSpec.model_validate_json(raw)


def parse_trim_list(raw: str) -> tuple[TrimSize, ...]:
    """Parse '6x9, 5.5x8.5' (or one per line) into trim sizes."""
    out = []
    for token in raw.replace("\n", ",").split(","):
        token = token.strip().lower().replace('"', "").replace(" ", "")
        if not token:
            continue
        if "x" not in token:
            raise ValueError(f"'{token}' is not a trim size like 6x9")
        w, _, h = token.partition("x")
        try:
            out.append(TrimSize(width_in=float(w), height_in=float(h)))
        except ValueError as exc:
            raise ValueError(f"'{token}' is not a valid trim size") from exc
    return tuple(out)


# --- calculations --------------------------------------------------------------------------

def required_gutter(spec: KdpSpec, pages: int) -> float:
    """Minimum inside (gutter) margin for a page count. Above the last step, the last value applies."""
    for step in spec.gutter_steps:
        if pages <= step.max_pages:
            return step.inside_margin_in
    return spec.gutter_steps[-1].inside_margin_in


def min_outside_margin(spec: KdpSpec, bleed: bool) -> float:
    return spec.min_outside_margin_bleed_in if bleed else spec.min_outside_margin_no_bleed_in


def interior_page_size(spec: KdpSpec, trim: TrimSize, bleed: bool) -> tuple[float, float]:
    """PDF page size in inches. With bleed, KDP adds the bleed to the outside edge and to top and bottom."""
    if not bleed:
        return trim.width_in, trim.height_in
    return trim.width_in + spec.bleed_in, trim.height_in + 2 * spec.bleed_in


def spine_width(spec: KdpSpec, pages: int, paper: PaperType) -> float:
    return pages * spec.paper[paper].page_thickness_in


def spine_text_allowed(spec: KdpSpec, pages: int) -> bool:
    return pages >= spec.spine_text_min_pages


def pixels_needed(width_in: float, height_in: float, dpi: int) -> tuple[int, int]:
    return math.ceil(width_in * dpi), math.ceil(height_in * dpi)


@dataclass(frozen=True)
class Box:
    """A rectangle in inches, measured from the bottom-left corner of the page."""

    x: float
    y: float
    width: float
    height: float

    @property
    def right(self) -> float:
        return self.x + self.width

    @property
    def top(self) -> float:
        return self.y + self.height

    def inset(self, amount: float) -> "Box":
        return Box(self.x + amount, self.y + amount, max(0.0, self.width - 2 * amount),
                   max(0.0, self.height - 2 * amount))

    def as_dict(self) -> dict:
        return {"x": round(self.x, 4), "y": round(self.y, 4), "width": round(self.width, 4),
                "height": round(self.height, 4)}


@dataclass(frozen=True)
class CoverGeometry:
    """Paperback full cover: back panel, spine and front panel side by side, with bleed all round."""

    trim: TrimSize
    pages: int
    paper: PaperType
    bleed: float
    spine: float
    width: float
    height: float
    back: Box  # trim box of the back cover
    spine_box: Box
    front: Box  # trim box of the front cover
    spine_text: bool

    def as_dict(self) -> dict:
        return {"trim": self.trim.key, "pages": self.pages, "paper": self.paper.value, "bleed_in": self.bleed,
                "spine_in": round(self.spine, 4), "width_in": round(self.width, 4),
                "height_in": round(self.height, 4), "back": self.back.as_dict(), "spine": self.spine_box.as_dict(),
                "front": self.front.as_dict(), "spine_text_allowed": self.spine_text}


def cover_geometry(spec: KdpSpec, trim: TrimSize, pages: int, paper: PaperType) -> CoverGeometry:
    bleed = spec.bleed_in
    spine = spine_width(spec, pages, paper)
    width = 2 * bleed + 2 * trim.width_in + spine
    height = 2 * bleed + trim.height_in
    back = Box(bleed, bleed, trim.width_in, trim.height_in)
    spine_box = Box(bleed + trim.width_in, bleed, spine, trim.height_in)
    front = Box(bleed + trim.width_in + spine, bleed, trim.width_in, trim.height_in)
    return CoverGeometry(trim, pages, paper, bleed, spine, width, height, back, spine_box, front,
                         spine_text_allowed(spec, pages))


def barcode_box(spec: KdpSpec, geometry: CoverGeometry) -> Box:
    """Area kept clear on the back cover, in the lower corner next to the spine, where KDP prints the barcode."""
    back = geometry.back
    return Box(back.right - spec.barcode_offset_in - spec.barcode_width_in, back.y + spec.barcode_offset_in,
               spec.barcode_width_in, spec.barcode_height_in)


@dataclass(frozen=True)
class Margins:
    inside: float
    outside: float
    top: float
    bottom: float


@dataclass(frozen=True)
class InteriorGeometry:
    trim: TrimSize
    bleed: bool
    bleed_in: float
    page_width: float
    page_height: float
    margins: Margins

    def trim_box(self, page_no: int) -> Box:
        """Where the trimmed page sits on the PDF page. Recto (odd) pages have their bleed on the right."""
        if not self.bleed:
            return Box(0, 0, self.trim.width_in, self.trim.height_in)
        x = 0.0 if page_no % 2 == 1 else self.bleed_in
        return Box(x, self.bleed_in, self.trim.width_in, self.trim.height_in)

    def live_area(self, page_no: int) -> Box:
        """Area inside the margins; all text (page numbers too) must stay inside it."""
        t = self.trim_box(page_no)
        m = self.margins
        left = m.inside if page_no % 2 == 1 else m.outside
        right = m.outside if page_no % 2 == 1 else m.inside
        return Box(t.x + left, t.y + m.bottom, t.width - left - right, t.height - m.top - m.bottom)

    def as_dict(self) -> dict:
        m = self.margins
        return {"trim": self.trim.key, "bleed": self.bleed, "page_width_in": round(self.page_width, 4),
                "page_height_in": round(self.page_height, 4),
                "margins_in": {"inside": m.inside, "outside": m.outside, "top": m.top, "bottom": m.bottom}}


def interior_geometry(spec: KdpSpec, trim: TrimSize, bleed: bool, margins: Margins) -> InteriorGeometry:
    w, h = interior_page_size(spec, trim, bleed)
    return InteriorGeometry(trim, bleed, spec.bleed_in, w, h, margins)


def effective_margins(spec: KdpSpec, pages: int, bleed: bool, *, inside_min: float, outside: float, top: float,
                      bottom: float) -> Margins:
    """Owner's margins, raised where KDP's minimums for this page count require it."""
    floor = min_outside_margin(spec, bleed)
    return Margins(inside=max(inside_min, required_gutter(spec, pages)), outside=max(outside, floor),
                   top=max(top, floor), bottom=max(bottom, floor))


@dataclass(frozen=True)
class Calculation:
    """Everything the cover calculator shows for one trim, page count and paper."""

    interior_width: float
    interior_height: float
    gutter: float
    min_outside: float
    spine: float
    cover: CoverGeometry
    cover_pixels: tuple[int, int]
    front_pixels_with_bleed: tuple[int, int]
    kindle_pixels: tuple[int, int]
    page_limits: PageLimits
    pages_ok: bool


def calculate(spec: KdpSpec, trim: TrimSize, pages: int, paper: PaperType, bleed: bool) -> Calculation:
    w, h = interior_page_size(spec, trim, bleed)
    geometry = cover_geometry(spec, trim, pages, paper)
    limits = spec.paper[paper]
    return Calculation(
        interior_width=w, interior_height=h, gutter=required_gutter(spec, pages),
        min_outside=min_outside_margin(spec, bleed), spine=geometry.spine, cover=geometry,
        cover_pixels=pixels_needed(geometry.width, geometry.height, spec.min_image_dpi),
        front_pixels_with_bleed=pixels_needed(trim.width_in + spec.bleed_in, trim.height_in + 2 * spec.bleed_in,
                                              spec.min_image_dpi),
        kindle_pixels=(spec.kindle_cover_width_px, spec.kindle_cover_height_px),
        page_limits=limits, pages_ok=limits.min_pages <= pages <= limits.max_pages,
    )
