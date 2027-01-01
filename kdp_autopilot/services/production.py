"""Production Studio service (Phase 5): cover designs, production builds and stored files.

* Every file the studio keeps (uploaded cover pictures and every generated
  file) is stored under ``<data folder>/production/<project id>/`` and named
  by its SHA-256 hash. The ``assets`` row keeps the hash and size, so a file
  that changed or vanished on disk is detected before it is used again.
* Builds never overwrite anything: each build adds new rows, and the source
  manuscript (chapter revisions and manuscript versions) is only read.
* The formatting checks are run on the written files before they are stored;
  the quality gate re-checks file integrity each time it uses a build.
* Nothing here uploads to KDP or publishes anything.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import (
    Asset,
    CoverDesign as CoverDesignRow,
    ManuscriptVersion,
    ProductionBuild,
    ProductionBuildAsset,
    Project,
    UserSetting,
)
from kdp_autopilot.domain.enums import AssetKind, CheckStatus, PaperType, QualityCategory
from kdp_autopilot.factory.guards import find_placeholders, is_stand_in
from kdp_autopilot.files import UploadError, sanitize_filename
from kdp_autopilot.production import glyphs, layouts
from kdp_autopilot.production.book import BookChapter, BookContent, copyright_lines
from kdp_autopilot.production.cover import CoverDesign, design_warnings, front_cover_files, render_full_cover
from kdp_autopilot.production.docx_writer import render_docx
from kdp_autopilot.production.epub_writer import render_epub
from kdp_autopilot.production.fonts import available_families, get_family
from kdp_autopilot.production.images import check_image_upload
from kdp_autopilot.production.kdp_specs import (
    DEFAULT_SPEC,
    KdpSpec,
    Margins,
    cover_geometry,
    spec_from_json,
)
from kdp_autopilot.production.pages import COLOR_PAPER, render_pages
from kdp_autopilot.production.pdf_interior import render_interior
from kdp_autopilot.production.validate import BuildFiles, validate_build
from kdp_autopilot.quality.checks import FORMATTING_CHECKS, QualityCheck
from kdp_autopilot.services import manuscripts as ms
from kdp_autopilot.services.audit import record_audit

OWNER = "owner"
SPEC_KEY = "production.kdp_spec"
FILES_DIR = "production"
MEDIA_TYPES = {
    AssetKind.COVER_IMAGE_UPLOAD: "image/png",
    AssetKind.MANUSCRIPT_DOCX: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    AssetKind.INTERIOR_PDF: "application/pdf",
    AssetKind.EPUB: "application/epub+zip",
    AssetKind.FRONT_COVER_PNG: "image/png",
    AssetKind.KINDLE_COVER_JPG: "image/jpeg",
    AssetKind.COVER_PDF: "application/pdf",
    AssetKind.MANUSCRIPT_MARKDOWN: "text/markdown",
}
EXTENSIONS = {
    AssetKind.COVER_IMAGE_UPLOAD: ".png", AssetKind.MANUSCRIPT_DOCX: ".docx", AssetKind.INTERIOR_PDF: ".pdf",
    AssetKind.EPUB: ".epub", AssetKind.FRONT_COVER_PNG: ".png", AssetKind.KINDLE_COVER_JPG: ".jpg",
    AssetKind.COVER_PDF: ".pdf", AssetKind.MANUSCRIPT_MARKDOWN: ".md",
}
# Order files are listed in the UI.
BUILD_ROLES = (AssetKind.INTERIOR_PDF, AssetKind.COVER_PDF, AssetKind.EPUB, AssetKind.KINDLE_COVER_JPG,
               AssetKind.FRONT_COVER_PNG, AssetKind.MANUSCRIPT_DOCX, AssetKind.MANUSCRIPT_MARKDOWN)


class ProductionError(ValueError):
    """A request was refused (shown to the owner as is)."""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PrintOptions(BaseModel):
    """Print settings the owner picks for a build."""

    trim_key: str = "6x9"
    paper: PaperType = PaperType.BW_WHITE
    bleed: bool = False
    font_key: str = "vera"
    font_size: float = Field(default=11.0, ge=9, le=30)
    line_spacing: float = Field(default=1.35, ge=1.0, le=2.0)
    inside_min: float = Field(default=0.5, ge=0.25, le=1.5)
    outside: float = Field(default=0.5, ge=0.25, le=1.5)
    top: float = Field(default=0.6, ge=0.25, le=1.5)
    bottom: float = Field(default=0.6, ge=0.25, le=1.5)
    pad_to_minimum: bool = True
    copyright_holder: str | None = Field(default=None, max_length=120)
    copyright_year: int = Field(default_factory=lambda: _now().year, ge=1900, le=2100)
    copyright_extra: str = Field(default="", max_length=1000)
    layout: str = "classic"  # v0.37: a key of production.layouts; builds made before it are classic

    @field_validator("layout")
    @classmethod
    def _layout(cls, value: str) -> str:
        return layouts.get(value).key

    @field_validator("copyright_holder")
    @classmethod
    def _holder(cls, value: str | None) -> str | None:
        value = " ".join((value or "").split())
        return value or None


# --- KDP spec profile ---------------------------------------------------------------------------

def load_spec(session: Session) -> KdpSpec:
    row = session.scalar(select(UserSetting).where(UserSetting.key == SPEC_KEY))
    if row is None:
        return DEFAULT_SPEC
    try:
        return spec_from_json(row.value)
    except (ValidationError, ValueError):
        return DEFAULT_SPEC


def spec_is_customised(session: Session) -> bool:
    return session.scalar(select(UserSetting).where(UserSetting.key == SPEC_KEY)) is not None


def save_spec(session: Session, spec: KdpSpec, *, actor: str = OWNER) -> KdpSpec:
    raw = spec.model_dump_json()
    row = session.scalar(select(UserSetting).where(UserSetting.key == SPEC_KEY))
    if row is None:
        session.add(UserSetting(key=SPEC_KEY, value=raw))
    else:
        row.value = raw
    record_audit(session, "kdp_spec_saved", actor=actor, entity_type="setting", entity_id=SPEC_KEY,
                 details={"trim_sizes": len(spec.trim_sizes), "bleed_in": spec.bleed_in,
                          "min_image_dpi": spec.min_image_dpi})
    return spec


def reset_spec(session: Session, *, actor: str = OWNER) -> KdpSpec:
    row = session.scalar(select(UserSetting).where(UserSetting.key == SPEC_KEY))
    if row is not None:
        session.delete(row)
        record_audit(session, "kdp_spec_reset", actor=actor, entity_type="setting", entity_id=SPEC_KEY)
    return DEFAULT_SPEC


# --- stored files ------------------------------------------------------------------------------

def _project(session: Session, project_id: str) -> Project:
    project = session.get(Project, project_id)
    if project is None:
        raise ProductionError(f"Project {project_id} does not exist.")
    return project


def asset_path(files_root: Path, asset: Asset) -> Path:
    """Absolute path of a stored file; refuses any path that would leave the production folder."""
    base = (Path(files_root) / FILES_DIR).resolve()
    path = (Path(files_root) / asset.rel_path).resolve()
    if base not in path.parents:
        raise ProductionError(f"Stored file {asset.id} has an unsafe path.")
    return path


def verify_asset(files_root: Path, asset: Asset) -> str | None:
    """None when the stored file is present and unchanged; otherwise what is wrong with it."""
    try:
        path = asset_path(files_root, asset)
    except ProductionError as exc:
        return str(exc)
    if not path.is_file():
        return f"{asset.filename} is missing from the data folder."
    if path.stat().st_size != asset.size_bytes:
        return f"{asset.filename} changed on disk since it was stored (size differs)."
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != asset.sha256:
        return f"{asset.filename} changed on disk since it was stored (hash differs)."
    return None


def read_asset(files_root: Path, asset: Asset) -> bytes:
    problem = verify_asset(files_root, asset)
    if problem:
        raise ProductionError(problem)
    return asset_path(files_root, asset).read_bytes()


def store_file(session: Session, files_root: Path, project_id: str, kind: AssetKind, filename: str, data: bytes, *,
               actor: str = OWNER, width: int | None = None, height: int | None = None,
               details: dict | None = None) -> Asset:
    if not data:
        raise ProductionError(f"{filename} is empty and was not stored.")
    sha = hashlib.sha256(data).hexdigest()
    existing = session.scalar(select(Asset).where(Asset.project_id == project_id, Asset.kind == kind,
                                                  Asset.sha256 == sha).limit(1))
    rel = f"{FILES_DIR}/{project_id}/{sha[:2]}/{sha}{EXTENSIONS[kind]}"
    asset = existing or Asset(project_id=project_id, kind=kind, filename=sanitize_filename(filename),
                              rel_path=rel, sha256=sha, size_bytes=len(data), media_type=MEDIA_TYPES[kind],
                              width_px=width, height_px=height,
                              details_json=json.dumps(details) if details else None, created_by=actor)
    path = asset_path(files_root, asset)
    if verify_asset(files_root, asset) is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, path)
    if existing is None:
        session.add(asset)
        session.flush()
    return asset


def save_background_image(session: Session, files_root: Path, project_id: str, filename: str, data: bytes, *,
                          actor: str = OWNER) -> Asset:
    _project(session, project_id)
    try:
        checked = check_image_upload(filename, data)
    except UploadError as exc:
        raise ProductionError(str(exc)) from None
    asset = store_file(session, files_root, project_id, AssetKind.COVER_IMAGE_UPLOAD, checked.filename, checked.png,
                       actor=actor, width=checked.width, height=checked.height,
                       details={"source_format": checked.source_format})
    record_audit(session, "cover_image_uploaded", actor=actor, entity_type="asset", entity_id=str(asset.id),
                 details={"project": project_id, "sha256": asset.sha256, "pixels": [checked.width, checked.height]})
    return asset


def project_images(session: Session, project_id: str) -> list[Asset]:
    return list(session.scalars(select(Asset).where(Asset.project_id == project_id,
                                                    Asset.kind == AssetKind.COVER_IMAGE_UPLOAD)
                                .order_by(Asset.id.desc())))


# --- cover designs ----------------------------------------------------------------------------

def save_cover_design(session: Session, project_id: str, design: CoverDesign, *, background_asset_id: int | None = None,
                      image_rights_confirmed: bool = False, actor: str = OWNER) -> CoverDesignRow:
    _project(session, project_id)
    if design.font_key not in {f.key for f in available_families()}:
        raise ProductionError("That font is not available on this computer.")
    if is_stand_in(design.author):
        raise ProductionError(f'"{design.author}" would be printed on the cover. Type your own name or a pen name.')
    if background_asset_id is not None:
        asset = session.get(Asset, background_asset_id)
        if asset is None or asset.project_id != project_id or asset.kind != AssetKind.COVER_IMAGE_UPLOAD:
            raise ProductionError("That cover picture does not belong to this project.")
        if not image_rights_confirmed:
            raise ProductionError("Confirm that you have the rights to use the cover picture commercially.")
    newest = latest_cover_design(session, project_id)
    row = CoverDesignRow(project_id=project_id, design_no=(newest.design_no + 1) if newest else 1,
                         design_json=design.model_dump_json(), background_asset_id=background_asset_id,
                         image_rights_confirmed=bool(background_asset_id and image_rights_confirmed),
                         created_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "cover_design_saved", actor=actor, entity_type="cover_design", entity_id=str(row.id),
                 details={"project": project_id, "design_no": row.design_no, "template": design.template.value,
                          "background_asset": background_asset_id})
    return row


def latest_cover_design(session: Session, project_id: str) -> CoverDesignRow | None:
    return session.scalar(select(CoverDesignRow).where(CoverDesignRow.project_id == project_id)
                          .order_by(CoverDesignRow.design_no.desc()).limit(1))


def design_model(row: CoverDesignRow) -> CoverDesign:
    return CoverDesign.model_validate_json(row.design_json)


def design_background(session: Session, files_root: Path, row: CoverDesignRow) -> bytes | None:
    if row.background_asset_id is None:
        return None
    return read_asset(files_root, session.get(Asset, row.background_asset_id))


# --- builds ----------------------------------------------------------------------------------

def book_content(session: Session, version: ManuscriptVersion, design: CoverDesign, options: PrintOptions,
                 identifier: str, pictures: dict[int, bytes] | None = None) -> BookContent:
    chapters, missing = [], []
    for entry, rev in ms.version_chapters(session, version):
        if rev is None or not rev.content.strip():
            missing.append(entry["title"])
        else:
            chapters.append(BookChapter(entry.get("position", len(chapters) + 1), entry["title"], rev.content))
    if missing:
        raise ProductionError("These chapters have no text in this version: " + ", ".join(missing))
    if not chapters:
        raise ProductionError("This manuscript version has no chapters.")
    holder = options.copyright_holder or design.author
    return BookContent(title=version.title, subtitle=version.subtitle, author=design.author,
                       chapters=tuple(chapters),
                       copyright_lines=copyright_lines(holder, options.copyright_year, options.copyright_extra),
                       identifier=identifier, pictures=pictures or {})


def _slug(title: str) -> str:
    return sanitize_filename(title.replace(" ", "-"), default="book")[:60]


def build_production_files(session: Session, files_root: Path, version_id: int, design_id: int,
                           options: PrintOptions, *, actor: str = OWNER) -> ProductionBuild:
    """Write every production file for one manuscript version and cover design, check them, and store them."""
    version = session.get(ManuscriptVersion, version_id)
    if version is None:
        raise ProductionError(f"Manuscript version {version_id} does not exist.")
    project_id = version.manuscript.project_id
    design_row = session.get(CoverDesignRow, design_id)
    if design_row is None or design_row.project_id != project_id:
        raise ProductionError("That cover design does not belong to this project.")
    spec = load_spec(session)
    try:
        trim = spec.trim(options.trim_key)
    except (KeyError, ValueError):
        raise ProductionError(f"Trim size {options.trim_key} is not in the KDP spec profile.") from None
    if options.paper not in spec.paper:
        raise ProductionError("That paper type is not in the KDP spec profile.")
    try:
        family = get_family(options.font_key)
    except (KeyError, ValueError):
        raise ProductionError("That font is not available on this computer.") from None
    if found := find_placeholders(f"{options.copyright_holder or ''}\n{options.copyright_extra}"):
        raise ProductionError("The copyright page lines still have a placeholder: " + ", ".join(found[:3]) +
                              ". Type the real ISBN, year or name, or leave that line out.")
    if is_stand_in(options.copyright_holder):
        raise ProductionError(f'"{options.copyright_holder}" would be printed as the copyright holder. Type the real '
                              "name, or leave the box empty to use the author's name.")
    design = design_model(design_row)
    background = design_background(session, files_root, design_row)
    layout = layouts.get(options.layout)
    pictures: dict[int, bytes] = {}
    picture_shas: dict[int, str] = {}
    if layout.key != "classic":
        from kdp_autopilot.services import book_pictures
        try:
            pictures = book_pictures.for_build(session, files_root, version.manuscript.project)
            shas = book_pictures.pictures(session, project_id)
            picture_shas = {c.position: shas[c.id].sha for c in version.manuscript.chapters if c.id in shas}
        except book_pictures.PictureError as exc:
            raise ProductionError(str(exc)) from None
    content = book_content(session, version, design, options, f"urn:uuid:{uuid.uuid4()}", pictures)
    slug = _slug(version.title)
    files_root = Path(files_root)
    files_root.mkdir(parents=True, exist_ok=True)
    notes: list[str] = []
    if version.locked_at is None:
        notes.append("Built from a draft manuscript version. Approve the version in the Book Factory before "
                     "publishing.")
    notes += design_warnings(design, background_image=background is not None)

    work = Path(tempfile.mkdtemp(prefix="build-", dir=files_root))
    try:
        settings = dict(trim=trim, paper=options.paper, bleed=options.bleed, family=family, font_size=options.font_size,
                        line_spacing=options.line_spacing, inside_min=options.inside_min, outside=options.outside, top=options.top,
                        bottom=options.bottom, pad_to_minimum=options.pad_to_minimum)
        if layout.key == "classic":
            interior = render_interior(work / "interior.pdf", content, spec, **settings)
        else:
            interior = render_pages(work / "interior.pdf", content, spec, layout, **settings)
        notes += interior.notes
        margins = interior.geometry.margins
        if margins.inside > options.inside_min + 1e-9:
            notes.append(f"The inside margin was widened to {margins.inside:.3f} in, the gutter KDP needs for "
                         f"{interior.page_count} pages.")
        docx = render_docx(work / "manuscript.docx", content, trim=trim, margins=margins, family=family,
                           font_size=options.font_size, line_spacing=options.line_spacing, layout=layout,
                           color=options.paper in COLOR_PAPER)
        notes += docx.notes
        lettering = get_family("playful") if design.font_key == "playful" else family  # the cover of a picture book
        front = front_cover_files(design, lettering, spec, trim.width_in, trim.height_in, background)
        (work / "front.png").write_bytes(front.png)
        (work / "kindle.jpg").write_bytes(front.kindle_jpg)
        geometry = cover_geometry(spec, trim, interior.page_count, options.paper)
        cover = render_full_cover(work / "cover.pdf", design, lettering, spec, geometry, background)
        notes += cover.notes
        epub = render_epub(work / "book.epub", content, cover_jpg=front.kindle_jpg, layout=layout, family=family)
        notes += epub.notes
        text = ms.assemble_markdown(session, version.id)
        (work / "manuscript.md").write_text(text, encoding="utf-8")
        # What no font of the app can print (most often an emoji): the file check names it right away.
        lacking = glyphs.unprintable(text, [family.rl_name(x) for x in ("regular", "bold", "italic", "bold_italic", "display")])

        files = BuildFiles(spec=spec, trim=trim, paper=options.paper, bleed=options.bleed, margins=margins,
                           interior_pdf=work / "interior.pdf", cover_pdf=work / "cover.pdf",
                           epub=work / "book.epub", front_png=work / "front.png", kindle_jpg=work / "kindle.jpg",
                           recorded_pages=interior.page_count, numbered_pages=tuple(interior.numbered_pages),
                           chapter_pages=tuple(interior.chapter_pages), expected_chapters=len(content.chapters),
                           unprintable=tuple(lacking))
        checks = validate_build(files)

        outputs = {
            AssetKind.INTERIOR_PDF: (work / "interior.pdf", f"{slug}-interior-{trim.key}.pdf", None),
            AssetKind.COVER_PDF: (work / "cover.pdf", f"{slug}-paperback-cover-{trim.key}.pdf", cover.pixels),
            AssetKind.EPUB: (work / "book.epub", f"{slug}.epub", None),
            AssetKind.KINDLE_COVER_JPG: (work / "kindle.jpg", f"{slug}-kindle-cover.jpg", front.kindle_size),
            AssetKind.FRONT_COVER_PNG: (work / "front.png", f"{slug}-front-cover.png", front.png_size),
            AssetKind.MANUSCRIPT_DOCX: (work / "manuscript.docx", f"{slug}.docx", None),
            AssetKind.MANUSCRIPT_MARKDOWN: (work / "manuscript.md", f"{slug}.md", None),
        }
        stored = {}
        for role, (path, name, pixels) in outputs.items():
            width, height = pixels if pixels else (None, None)
            stored[role] = store_file(session, files_root, project_id, role, name, path.read_bytes(), actor=actor,
                                      width=width, height=height)
    finally:
        shutil.rmtree(work, ignore_errors=True)

    worst = _overall(checks)
    build = ProductionBuild(
        project_id=project_id, manuscript_version_id=version.id, cover_design_id=design_row.id,
        version_hash=version.content_hash, settings_json=options.model_dump_json(),
        spec_json=spec.model_dump_json(), trim_key=trim.key, paper=options.paper, bleed=options.bleed,
        page_count=interior.page_count, spine_width_in=geometry.spine,
        layout_json=json.dumps({
            "margins": {"inside": margins.inside, "outside": margins.outside, "top": margins.top,
                        "bottom": margins.bottom},
            "numbered_pages": interior.numbered_pages, "chapter_pages": interior.chapter_pages,
            "padded_pages": interior.padded_pages, "gutter_required": interior.gutter_required,
            "cover": geometry.as_dict(), "font": family.key, "identifier": content.identifier,
            "pictures": {str(p): s for p, s in picture_shas.items()},
        }),
        formatting_status=worst, formatting_json=json.dumps([c.to_dict() for c in checks]),
        notes_json=json.dumps(notes), created_by=actor,
    )
    session.add(build)
    session.flush()
    for role in BUILD_ROLES:
        session.add(ProductionBuildAsset(build_id=build.id, asset_id=stored[role].id, role=role))
    session.flush()
    record_audit(session, "production_build_created", actor=actor, entity_type="production_build",
                 entity_id=str(build.id),
                 details={"project": project_id, "version": version.id, "cover_design": design_row.id,
                          "pages": build.page_count, "trim": trim.key, "paper": options.paper.value,
                          "formatting": worst.value,
                          "files": {role.value: stored[role].sha256 for role in BUILD_ROLES}})
    from kdp_autopilot.services import page_look, verification  # imported here: they read this module's records

    session.refresh(build)
    page_look.check_written(session, files_root, build)
    verification.check_files(session, files_root, build)
    return build


def _overall(checks: list[QualityCheck]) -> CheckStatus:
    statuses = {c.status for c in checks}
    for status in (CheckStatus.FAIL, CheckStatus.NOT_EVALUABLE, CheckStatus.WARNING):
        if status in statuses:
            return status
    return CheckStatus.PASS


def get_build(session: Session, build_id: int) -> ProductionBuild:
    build = session.get(ProductionBuild, build_id)
    if build is None:
        raise ProductionError(f"Production build {build_id} does not exist.")
    return build


def latest_build(session: Session, version_id: int) -> ProductionBuild | None:
    return session.scalar(select(ProductionBuild).where(ProductionBuild.manuscript_version_id == version_id)
                          .order_by(ProductionBuild.id.desc()).limit(1))


def project_builds(session: Session, project_id: str) -> list[ProductionBuild]:
    return list(session.scalars(select(ProductionBuild).where(ProductionBuild.project_id == project_id)
                                .order_by(ProductionBuild.id.desc())))


def build_files(build: ProductionBuild) -> dict[AssetKind, Asset]:
    return {link.role: link.asset for link in build.files}


def build_checks(build: ProductionBuild) -> list[dict]:
    return json.loads(build.formatting_json)


def build_notes(build: ProductionBuild) -> list[str]:
    return json.loads(build.notes_json)


def build_layout(build: ProductionBuild) -> dict:
    return json.loads(build.layout_json)


def integrity_problems(files_root: Path, build: ProductionBuild) -> list[str]:
    files = build_files(build)
    problems = [f"The build has no {role.value.lower().replace('_', ' ')} file." for role in BUILD_ROLES
                if role not in files]
    problems += [p for p in (verify_asset(files_root, asset) for asset in files.values()) if p]
    return problems


def _from_dict(data: dict) -> QualityCheck:
    return QualityCheck(QualityCategory.FORMATTING, data["key"], data["name"], CheckStatus(data["status"]),
                        data["detail"], tuple(data.get("evidence", ())))


@dataclass(frozen=True)
class FormattingResult:
    build: ProductionBuild | None
    checks: list[QualityCheck] | None  # None = no build for this version


def formatting_for_version(session: Session, version: ManuscriptVersion, files_root: Path | None) -> FormattingResult:
    """Formatting checks for the quality gate, from the newest build of this version.

    The stored results were worked out from the files when they were written.
    They are used only if every file is still present and unchanged; otherwise
    each check fails until the files are built again.
    """
    build = latest_build(session, version.id)
    if build is None:
        return FormattingResult(None, None)
    names = dict(FORMATTING_CHECKS)
    if build.version_hash != version.content_hash:
        problem = "The production build does not match this manuscript version's text. Build again."
        return FormattingResult(build, [QualityCheck(QualityCategory.FORMATTING, k, names[k], CheckStatus.FAIL,
                                                     problem) for k, _ in FORMATTING_CHECKS])
    if files_root is None:
        detail = "The production files could not be re-checked from here. Run the quality checks from the app."
        return FormattingResult(build, [QualityCheck(QualityCategory.FORMATTING, k, names[k],
                                                     CheckStatus.NOT_EVALUABLE, detail)
                                        for k, _ in FORMATTING_CHECKS])
    problems = integrity_problems(files_root, build)
    if problems:
        detail = "Production files changed or are missing since build " f"{build.id}. Build the files again."
        return FormattingResult(build, [QualityCheck(QualityCategory.FORMATTING, k, names[k], CheckStatus.FAIL,
                                                     detail, tuple(problems[:6])) for k, _ in FORMATTING_CHECKS])
    return FormattingResult(build, [_from_dict(c) for c in build_checks(build)])


def margins_of(build: ProductionBuild) -> Margins:
    m = build_layout(build)["margins"]
    return Margins(m["inside"], m["outside"], m["top"], m["bottom"])
