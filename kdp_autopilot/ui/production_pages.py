"""Phase 5 page: Cover Studio (the Production Studio).

UI only. Every control calls ``kdp_autopilot.services.production``. Nothing on
this page uploads to KDP or publishes anything: it makes files for the owner
to check and download.
"""

from __future__ import annotations

import json

import streamlit as st
from pydantic import ValidationError

from kdp_autopilot.db.models import ManuscriptVersion
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import (
    ASSET_KIND_LABELS,
    AssetKind,
    COVER_TEMPLATE_LABELS,
    PAPER_TYPE_LABELS,
    CheckStatus,
    CoverTemplate,
    PaperType,
)
from kdp_autopilot.makers.covers.colors import SETS
from kdp_autopilot.makers.covers.fronts import layouts_for
from kdp_autopilot.production.cover import CoverDesign, design_warnings, preview_png
from kdp_autopilot.production.fonts import available_families, get_family
from kdp_autopilot.production.kdp_specs import calculate, spec_from_json
from kdp_autopilot.services import epubcheck
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import kept_forms as kf
from kdp_autopilot.services import page_look
from kdp_autopilot.services import production as prod
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.quick_book import cover_seed
from kdp_autopilot.services import rules_age as ra
from kdp_autopilot.services import verification
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui.pages import STATUS_BADGE
from kdp_autopilot.ui.quality_pages import _project_with_versions, _version_picker
from kdp_autopilot.ui.research_pages import _flash, _show_flash, _validation_message
from kdp_autopilot.ui.rules_panel import rules_freshness
from kdp_autopilot.ui import kept_form, theme
from kdp_autopilot.ui.open_items import next_key

NOTICE = ("Cover Studio makes files for you to check and download. It never uploads to KDP or publishes anything. "
          "The KDP numbers it uses are an editable profile: compare them with KDP's current help pages before you "
          "publish.")


def render_cover_studio(ctx: AppContext) -> None:
    st.title("Cover Studio")
    _show_flash()
    st.caption(NOTICE)
    project_id = _project_with_versions(ctx, "cs_project")
    if project_id is None:
        st.info("No book has a saved manuscript version yet. Save a version in the Manuscript Editor first.")
        theme.link("create-book", "Easier: Create a book takes you there step by step", icon=":material/auto_stories:")
        _spec_editor(ctx)
        return
    with session_scope(ctx.session_factory) as session:
        books = [(p.id, bf.book_title(p)) for p in bf.list_projects(session)]
    kept_form.others_waiting(ctx, books, project_id, next_key("cs_project"), kf.COVER)
    version_id = _version_picker(ctx, project_id, "cs_version")
    design_tab, build_tab, files_tab, spec_tab = st.tabs(
        ["Cover design", "Print settings and build", "Files and checks", "KDP spec profile"])
    with design_tab:
        _cover_design(ctx, project_id, version_id)
    with build_tab:
        _build(ctx, project_id, version_id)
    with files_tab:
        _files(ctx, version_id)
    with spec_tab:
        _spec_editor(ctx)


# --- cover design -----------------------------------------------------------------------------

def _cover_design(ctx: AppContext, project_id: str, version_id: int) -> None:
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        version = session.get(ManuscriptVersion, version_id)
        row = prod.latest_cover_design(session, project_id)
        current = prod.design_model(row) if row else None
        current_no = row.design_no if row else None
        current_bg = row.background_asset_id if row else None
        images = [(a.id, f"{a.filename} ({a.width_px} x {a.height_px} px)") for a in prod.project_images(session,
                                                                                                        project_id)]
        spec = prod.load_spec(session)
        background = None
        background_problem = None
        if row and row.background_asset_id:
            try:
                background = prod.design_background(session, root, row)
            except prod.ProductionError as exc:
                background_problem = str(exc)
        title, subtitle = version.title, version.subtitle

    if current is not None:
        st.markdown(f"**Saved design {current_no}**")
        cols = st.columns([1, 2])
        trim = spec.trim_sizes[0]
        for t in spec.trim_sizes:
            if t.key == "6x9":
                trim = t
        try:
            family = get_family(current.font_key)
            cols[0].image(preview_png(current, family, spec, trim.width_in, trim.height_in, background),
                          caption="Front cover preview (shape of a 6 x 9 in book)")
        except ValueError as exc:
            cols[0].warning(str(exc))
        with cols[1]:
            if background_problem:
                st.error(background_problem)
            for note in design_warnings(current, background_image=background is not None):
                st.warning(theme.no_images(note))
            st.caption("The full paperback cover is laid out when you build, because the spine width depends on the "
                       "final page count.")

    with st.expander("Upload a cover picture (optional)"):
        st.caption("PNG or JPEG, up to 25 MB. The picture is checked, re-saved without its metadata, and used on the "
                   "front cover. For print it should be at least 300 dpi at the cover size.")
        upload = st.file_uploader("Picture", type=["png", "jpg", "jpeg"], key="cs_upload", max_upload_size=25)
        if upload is not None and st.button("Store picture", key="cs_store"):
            try:
                with session_scope(ctx.session_factory) as session:
                    asset = prod.save_background_image(session, root, project_id, upload.name, upload.getvalue())
                    size = (asset.width_px, asset.height_px)
            except prod.ProductionError as exc:
                st.error(f"Not stored. {exc}")
            else:
                _flash(f"Picture stored ({size[0]} x {size[1]} px). Choose it in the design below.")

    families = available_families()
    family_keys = [f.key for f in families]
    labels = {f.key: f.label for f in families}
    templates = list(CoverTemplate)
    base = current or CoverDesign(title=title, subtitle=subtitle, author="Author name")
    picture_options = [None] + [i for i, _ in images]
    picture_labels = {None: "No picture (solid colour)", **dict(images)}
    arts = {"": "Plain layout, or my own picture", **layouts_for("written")}
    sets = {**{k: s.label for k, s in SETS.items()}, "": "The three colours below"}
    form = kept_form.open_form(
        ctx, kf.COVER + project_id, prefix="cs_d", save_label="Save cover design",
        saved={"title": base.title if current else title, "subtitle": (base.subtitle if current else subtitle) or "",
               "author": base.author if current else "", "back": base.back_text,
               "art": base.art if current else "horizon", "color_set": base.color_set if current else "ocean",
               "template": base.template, "background": base.background_color, "text": base.text_color,
               "accent": base.accent_color, "font": base.font_key,
               "picture": current_bg if current_bg in picture_options else None},
        choices={"art": list(arts), "color_set": list(sets), "template": templates, "font": family_keys,
                 "picture": picture_options})
    form.notice()
    with st.container(border=True):  # not a Streamlit form: a form sends nothing before its button is pressed
        new_title = st.text_input("Title", form["title"], max_chars=200, **form.box("title"))
        new_subtitle = st.text_input("Subtitle", form["subtitle"], max_chars=300, **form.box("subtitle"))
        author = st.text_input("Author name as it appears on the cover", form["author"], max_chars=120,
                               **form.box("author"))
        back_text = st.text_area("Back cover text (paperback)", form["back"], max_chars=2000, **form.box("back"))
        art = st.selectbox("Cover design", list(arts), format_func=arts.get,
                           help="The drawn designs don't use an uploaded picture or the layout below.",
                           **form.pick("art", list(arts)))
        color_set = st.selectbox("Colours of a drawn design", list(sets), format_func=sets.get,
                                 **form.pick("color_set", list(sets)))
        template = st.selectbox("Layout (plain covers)", templates, format_func=COVER_TEMPLATE_LABELS.get,
                                **form.pick("template", templates))
        cols = st.columns(3)
        bg_color = cols[0].color_picker("Background", form["background"], **form.box("background"))
        text_color = cols[1].color_picker("Text", form["text"], **form.box("text"))
        accent = cols[2].color_picker("Band and accent", form["accent"], **form.box("accent"))
        font_key = st.selectbox("Font", family_keys, format_func=labels.get, **form.pick("font", family_keys))
        picture = st.selectbox("Cover picture", picture_options, format_func=picture_labels.get,
                               **form.pick("picture", picture_options))
        rights = st.checkbox("I own this picture or have a licence to use it on a book cover sold commercially.",
                             key="cs_rights")
        if st.button("Save cover design", type="primary", key="cs_save_design"):
            try:
                design = CoverDesign(title=new_title, subtitle=new_subtitle or None, author=author,
                                     back_text=back_text, template=template, background_color=bg_color,
                                     text_color=text_color, accent_color=accent, font_key=font_key,
                                     art="" if picture else art, color_set=color_set if art and not picture else "",
                                     art_seed=current.art_seed if current else cover_seed(new_title))
                with session_scope(ctx.session_factory) as session:
                    saved = prod.save_cover_design(session, project_id, design, background_asset_id=picture,
                                                   image_rights_confirmed=rights)
                    number = saved.design_no
                    form.saved(session)
            except ValidationError as exc:
                st.error(f"Not saved. {_validation_message(exc)}")
            except prod.ProductionError as exc:
                st.error(f"Not saved. {exc}")
            else:
                _flash(f"Cover design {number} saved.")
        form.status()


# --- print settings and build -------------------------------------------------------------------

def _build(ctx: AppContext, project_id: str, version_id: int) -> None:
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        spec = prod.load_spec(session)
        design = prod.latest_cover_design(session, project_id)
        design_id = design.id if design else None
        design_font = prod.design_model(design).font_key if design else "vera"
        last = prod.latest_build(session, version_id)
        previous = prod.PrintOptions.model_validate_json(last.settings_json) if last else None
        last_pages = last.page_count if last else None
        version = session.get(ManuscriptVersion, version_id)
        draft = version.locked_at is None
    if design_id is None:
        st.info("Save a cover design first (Cover design tab). The build needs the author name and cover.")
    opts = previous or prod.PrintOptions(font_key=design_font)
    trims = [t.key for t in spec.trim_sizes]
    trim_labels = {t.key: t.label for t in spec.trim_sizes}
    papers = [p for p in PaperType if p in spec.paper]
    families = available_families()
    family_keys = [f.key for f in families]
    if draft:
        st.warning("This manuscript version is a draft. You can build files from it, but approve it in the Book "
                   "Factory before publishing.")
    with st.form("cs_build"):
        cols = st.columns(3)
        trim_key = cols[0].selectbox("Trim size", trims, format_func=trim_labels.get, key="cs_trim",
                                     index=trims.index(opts.trim_key) if opts.trim_key in trims else 0)
        paper = cols[1].selectbox("Ink and paper", papers, format_func=PAPER_TYPE_LABELS.get, key="cs_paper",
                                  index=papers.index(opts.paper) if opts.paper in papers else 0)
        bleed = cols[2].checkbox("Interior bleed (only for pages with pictures to the edge)", value=opts.bleed,
                                 key="cs_bleed")
        cols = st.columns(3)
        font_key = cols[0].selectbox("Interior font", family_keys, key="cs_ifont",
                                     format_func={f.key: f.label for f in families}.get,
                                     index=family_keys.index(opts.font_key) if opts.font_key in family_keys else 0)
        font_size = cols[1].number_input("Font size (pt)", 9.0, 30.0, float(opts.font_size), 0.5, key="cs_size")
        spacing = cols[2].number_input("Line spacing", 1.0, 2.0, float(opts.line_spacing), 0.05, key="cs_spacing")
        st.caption("Margins in inches. The inside margin is raised automatically to the gutter KDP needs for the "
                   "final page count, and no margin goes below KDP's minimum.")
        cols = st.columns(4)
        inside = cols[0].number_input("Inside", 0.25, 1.5, float(opts.inside_min), 0.05, key="cs_inside")
        outside = cols[1].number_input("Outside", 0.25, 1.5, float(opts.outside), 0.05, key="cs_outside")
        top = cols[2].number_input("Top", 0.25, 1.5, float(opts.top), 0.05, key="cs_top")
        bottom = cols[3].number_input("Bottom", 0.25, 1.5, float(opts.bottom), 0.05, key="cs_bottom")
        pad = st.checkbox("Add blank pages at the end if the book is shorter than KDP's minimum page count",
                          value=opts.pad_to_minimum, key="cs_pad")
        cols = st.columns([2, 1])
        holder = cols[0].text_input("Copyright holder (blank = the cover's author name)",
                                    value=opts.copyright_holder or "", max_chars=120, key="cs_holder")
        year = cols[1].number_input("Copyright year", 1900, 2100, int(opts.copyright_year), 1, key="cs_year")
        extra = st.text_area("Extra copyright page lines (optional, e.g. ISBN, edition, disclaimers)",
                             value=opts.copyright_extra, max_chars=1000, key="cs_extra")
        submitted = st.form_submit_button("Build production files", type="primary", disabled=design_id is None)
    if submitted and design_id is not None:
        try:
            options = prod.PrintOptions(trim_key=trim_key, paper=paper, bleed=bleed, font_key=font_key,
                                        font_size=font_size, line_spacing=spacing, inside_min=inside,
                                        outside=outside, top=top, bottom=bottom, pad_to_minimum=pad,
                                        copyright_holder=holder or None, copyright_year=int(year),
                                        copyright_extra=extra, layout=opts.layout)
            with st.spinner("Laying out the interior, covers and eBook…"):
                with session_scope(ctx.session_factory) as session:
                    build = prod.build_production_files(session, root, version_id, design_id, options)
                    result = (build.id, build.page_count, build.formatting_status)
                    found = page_look.written_problems(session, build)
        except ValidationError as exc:
            st.error(f"Not built. {_validation_message(exc)}")
        except prod.ProductionError as exc:
            st.error(f"Not built. {exc}")
        else:
            _flash(f"Build {result[0]} finished: {result[1]} pages, formatting {result[2].value}. See Files and "
                   f"checks, then run Quality Control again."
                   + (" The page check found something to correct first: " + " ".join(found) if found else ""))

    st.markdown("##### Cover calculator")
    st.caption("Spine width and cover size for any page count, from the KDP spec profile.")
    cols = st.columns(4)
    calc_trim = cols[0].selectbox("Trim", trims, format_func=trim_labels.get, key="cs_calc_trim",
                                  index=trims.index(opts.trim_key) if opts.trim_key in trims else 0)
    calc_paper = cols[1].selectbox("Paper", papers, format_func=PAPER_TYPE_LABELS.get, key="cs_calc_paper",
                                   index=papers.index(opts.paper) if opts.paper in papers else 0)
    limits = spec.paper[calc_paper]
    pages = cols[2].number_input("Pages", 1, 2000, int(last_pages or limits.min_pages), 1, key="cs_calc_pages")
    calc_bleed = cols[3].checkbox("Interior bleed", value=False, key="cs_calc_bleed")
    c = calculate(spec, spec.trim(calc_trim), int(pages), calc_paper, calc_bleed)
    if not c.pages_ok:
        st.warning(f"{pages} pages is outside the {limits.min_pages} to {limits.max_pages} pages allowed for this "
                   f"paper type.")
    m = st.columns(4)
    m[0].metric("Spine width", f"{c.spine:.3f} in")
    m[1].metric("Full cover", f"{c.cover.width:.3f} x {c.cover.height:.3f} in")
    m[2].metric("Inside margin (gutter)", f"{c.gutter:.3f} in")
    m[3].metric("Outside margins", f"{c.min_outside:.3f} in min")
    st.caption(f"Interior page size {c.interior_width:.3f} x {c.interior_height:.3f} in. Cover artwork at "
               f"{spec.min_image_dpi} dpi needs {c.cover_pixels[0]} x {c.cover_pixels[1]} px (front panel with "
               f"bleed {c.front_pixels_with_bleed[0]} x {c.front_pixels_with_bleed[1]} px). Kindle cover "
               f"{c.kindle_pixels[0]} x {c.kindle_pixels[1]} px. Spine text "
               f"{'is allowed' if c.cover.spine_text else f'needs at least {spec.spine_text_min_pages} pages'}.")


# --- files and checks ------------------------------------------------------------------------

def _files(ctx: AppContext, version_id: int) -> None:
    root = ctx.settings.resolved_data_dir
    with session_scope(ctx.session_factory) as session:
        build = prod.latest_build(session, version_id)
        if build is None:
            st.info("No production files for this version yet. Build them in Print settings and build.")
            return
        info = (build.id, build.created_at, build.page_count, build.trim_key, build.paper, build.spine_width_in,
                build.formatting_status, build.bleed)
        checks, notes = prod.build_checks(build), prod.build_notes(build)
        problems = prod.integrity_problems(root, build)
        downloads = []
        for role in prod.BUILD_ROLES:
            asset = prod.build_files(build).get(role)
            if asset is None:
                continue
            try:
                data = prod.read_asset(root, asset)
            except prod.ProductionError:
                data = None
            downloads.append((role, asset.filename, asset.media_type, asset.size_bytes, asset.sha256, data))
    build_id, created, pages, trim, paper, spine, status, bleed = info
    st.markdown(f"#### Build {build_id} {STATUS_BADGE[status]}")
    st.caption(f"Made {created:%Y-%m-%d %H:%M} UTC · {pages} pages · trim {trim} · {PAPER_TYPE_LABELS[paper]} · "
               f"spine {spine:.3f} in · {'with' if bleed else 'no'} interior bleed")
    for problem in problems:
        st.error(problem)
    for note in notes:
        st.info(note)
    st.markdown("##### Files")
    for role, filename, mime, size, sha, data in downloads:
        cols = st.columns([3, 1])
        cols[0].markdown(f"**{ASSET_KIND_LABELS[role]}**  \n`{filename}` · {size / 1024:,.0f} KB · SHA-256 "
                         f"`{sha[:12]}…`")
        if data is None:
            cols[1].error("Missing or changed")
        else:
            cols[1].download_button("Download", data, file_name=filename, mime=mime, key=f"cs_dl_{role.value}")
    st.markdown("##### Formatting checks")
    st.caption("Worked out from the files above. Quality Control uses them after you run its checks again.")
    for check in checks:
        badge = STATUS_BADGE[CheckStatus(check['status'])]
        st.markdown(f"{badge} **{check['name']}**: {theme.no_images(check['detail'])}")
        if check["evidence"]:
            with st.expander("Details"):
                for item in check["evidence"]:
                    st.markdown(f"- {theme.no_images(item)}")
    epub = next(((name, data) for role, name, _, _, _, data in downloads if role == AssetKind.EPUB), None)
    _epubcheck(ctx, build_id, epub)


def _epubcheck(ctx: AppContext, build_id: int, epub: tuple[str, bytes | None] | None) -> None:
    """The official EPUBCheck: the owner runs it on their computer and uploads its report (optional)."""
    st.markdown("##### Official EPUBCheck (optional)")
    if epub is None or epub[1] is None:
        st.caption("The build's EPUB is missing or changed, so an EPUBCheck report can't be matched to it.")
        return
    filename, data = epub
    st.caption("The check above is the app's own. For the official W3C validator, download the EPUB, install "
               f"EPUBCheck (free, needs Java: {epubcheck.DOWNLOAD_URL}) and run this in the folder with the EPUB, "
               "then upload the report it makes. The app checks that the report is for this exact file and keeps its result "
               "for the publication check.")
    st.code(epubcheck.command_for(filename), language=None, wrap_lines=True)
    key = f"cs_epubcheck_{build_id}"
    upload = st.file_uploader("EPUBCheck report (.json)", type=["json"], key=f"{key}_upload", max_upload_size=25)
    if upload is not None and st.button("Read the EPUBCheck report", key=f"{key}_read", icon=":material/fact_check:"):
        result = epubcheck.read_report(upload.getvalue(), data, filename)
        with session_scope(ctx.session_factory) as session:
            record_audit(session, "epubcheck_report_read", actor="owner", entity_type="production_build",
                         entity_id=str(build_id), details={"status": result.status.value, "version": result.version})
            verification.keep_epubcheck(session, prod.get_build(session, build_id), result)
        st.session_state[key] = result
    result = st.session_state.get(key)
    if result is None:
        st.caption(f"{STATUS_BADGE[CheckStatus.NOT_EVALUABLE]} No EPUBCheck report for this build yet.")
        return
    st.markdown(f"{STATUS_BADGE[result.status]} **EPUBCheck**: {theme.no_images(result.detail)}")
    if result.messages:
        with st.expander(f"EPUBCheck messages ({len(result.messages)})"):
            for line in result.messages:
                st.markdown(f"- {theme.no_images(line)}")


# --- KDP spec profile ------------------------------------------------------------------------

def _spec_editor(ctx: AppContext) -> None:
    with session_scope(ctx.session_factory) as session:
        spec = prod.load_spec(session)
        customised = prod.spec_is_customised(session)
    st.markdown("##### KDP spec profile")
    st.caption(("You edited this profile. " if customised else "These are the starting values. ") + spec.profile_note)
    rules_freshness(ctx, ra.SPEC, "cs_spec_checked")
    rows = [{"Paper": PAPER_TYPE_LABELS[p], "Min pages": lim.min_pages, "Max pages": lim.max_pages,
             "Inches per page": lim.page_thickness_in} for p, lim in spec.paper.items()]
    st.dataframe(rows, hide_index=True, width="stretch")
    st.caption("Trim sizes: " + ", ".join(t.label for t in spec.trim_sizes))
    with st.form("cs_spec"):
        raw = st.text_area("Profile (JSON). Every number can be changed.", value=json.dumps(
            json.loads(spec.model_dump_json()), indent=2), height=360, key="cs_spec_json")
        cols = st.columns(2)
        save = cols[0].form_submit_button("Save profile", type="primary")
        reset = cols[1].form_submit_button("Reset to starting values")
    if save:
        try:
            new = spec_from_json(raw)
        except (ValidationError, ValueError) as exc:
            message = _validation_message(exc) if isinstance(exc, ValidationError) else str(exc)
            st.error(f"Not saved. {message}")
        else:
            with session_scope(ctx.session_factory) as session:
                prod.save_spec(session, new)
            _flash("KDP spec profile saved. New builds use it; earlier builds keep the profile they used.")
    if reset:
        with session_scope(ctx.session_factory) as session:
            prod.reset_spec(session)
        _flash("KDP spec profile reset to the starting values.")
