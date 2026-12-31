"""Pictures for a picture story (or any written book): ask Claude to draw them, or add your own."""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.ai.manual import format_prompt_for_copy
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import book_pictures as bp
from kdp_autopilot.services import craft as cr
from kdp_autopilot.services.bootstrap import AppContext
from kdp_autopilot.ui import theme
from kdp_autopilot.ui.drafts import draft_text_area, forget


@st.cache_data(max_entries=80, show_spinner=False)
def _thumb(root: str, project_id: str, row: bp.PagePicture) -> bytes:
    return bp.read(root, project_id, row, 360)


def render_pictures(ctx: AppContext, project_id: str, *, prefix: str) -> None:
    root = ctx.settings.resolved_data_dir
    for kind, text in st.session_state.pop(f"{prefix}_says", []):
        getattr(st, kind)(theme.no_images(text))
    with session_scope(ctx.session_factory) as session:
        project = bf.get_project(session, project_id)
        chapters = [(c.id, c.position, c.title) for c in project.manuscript.chapters]
        rows = bp.pictures(session, project_id)
        waiting = bp.waiting(session, project)
        craft = cr.craft_for(session, project)
        shows = {cid: craft.chapter(cid).picture for cid, _, _ in chapters}
    st.markdown(f"**Pictures: {len(chapters) - len(waiting)} of {len(chapters)} pages have one**")
    if rows:
        with st.container(key=f"kdp_grid_{prefix}"):
            shown = [c for c in chapters if c[0] in rows]
            for start in range(0, len(shown), 4):
                for column, (cid, position, _) in zip(st.columns(4), shown[start:start + 4]):
                    try:
                        column.image(_thumb(str(root), project_id, rows[cid]), caption=f"{position}", width="stretch")
                    except bp.PictureError as exc:
                        column.error(str(exc))
    ids = waiting[:bp.PER_ANSWER]
    again = None
    if rows:
        with st.expander("Draw a page again, or take a picture off"):
            again = st.selectbox("Page", [None] + [c[0] for c in chapters if c[0] in rows], key=f"{prefix}_again",
                                 format_func=lambda c: "Choose a page" if c is None else next(f"{p}. {t}" for i, p, t in chapters if i == c))
            if again and st.button("Take this picture off", key=f"{prefix}_off"):
                with session_scope(ctx.session_factory) as session:
                    bp.remove(session, project_id, again)
                st.rerun()
    if again:
        ids = [again]
    if not ids:
        st.success("Every page has its picture.")
        return
    wish = st.text_input("Anything about the pictures? (optional)", key=f"{prefix}_wish", max_chars=300, placeholder="for example: soft evening colors")
    with session_scope(ctx.session_factory) as session:
        request = bp.drawing_request(session, bf.get_project(session, project_id), ids, wish=wish)
    numbers = ", ".join(str(p) for i, p, _ in chapters if i in ids)
    st.markdown(f"**Ask Claude to draw page {numbers}** (free: Claude writes the drawing as code and the app turns it into a print picture)")
    st.caption("Use one chat for all pictures of a book, so the characters stay the same. Copy the prompt, then paste Claude's whole answer below.")
    st.code(format_prompt_for_copy(request), language=None, wrap_lines=True, height=180)
    answer = draft_text_area(ctx, "Paste Claude's drawings here", key=f"{prefix}_answer", scope=f"drawings:{project_id}", height=140)
    if st.button("Save the drawings", type="primary", key=f"{prefix}_save"):
        try:
            with st.spinner("Drawing the pictures…"), session_scope(ctx.session_factory) as session:
                done = bp.apply_drawings(session, root, bf.get_project(session, project_id), ids, answer)
        except bp.PictureError as exc:
            st.error(str(exc))
            return
        forget(ctx, f"{prefix}_answer", f"drawings:{project_id}")
        says = [("success", f"{theme.plural(len(done.saved), 'picture')} saved.")] if done.saved else []
        st.session_state[f"{prefix}_says"] = says + [("warning", p) for p in done.problems]
        st.rerun()
    with st.expander("Use my own picture instead"):
        labels = {i: f"{p}. {t}" for i, p, t in chapters}
        cid = st.selectbox("For page", list(labels), format_func=labels.get, index=list(labels).index(ids[0]), key=f"{prefix}_own_page")
        if shows.get(cid):
            st.caption(f"Planned: {theme.no_images(shows[cid])}")
        file = st.file_uploader("PNG or JPEG, at least 2,600 pixels wide for a full page", type=["png", "jpg", "jpeg"], key=f"{prefix}_own_file",
                                max_upload_size=25)
        rights = st.checkbox("I may use this picture in a book I sell", key=f"{prefix}_own_rights")
        if st.button("Use this picture", key=f"{prefix}_own_go", disabled=file is None):
            try:
                with session_scope(ctx.session_factory) as session:
                    row = bp.save_upload(session, root, bf.get_project(session, project_id), cid, file.name, file.getvalue(), rights=rights)
            except bp.PictureError as exc:
                st.error(str(exc))
                return
            says = [("success", "Picture saved.")]
            if min(row.width, row.height) < 2550:
                says.append(("warning", f"It has {row.width} x {row.height} pixels. A full page needs about 2,600, so it may print soft."))
            st.session_state[f"{prefix}_says"] = says
            st.rerun()
