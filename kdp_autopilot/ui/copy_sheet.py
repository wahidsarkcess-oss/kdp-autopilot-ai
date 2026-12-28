"""A list of values with one-tap copy buttons, made for a phone (v0.25).

Streamlit's own code box shows its copy button only after a first tap on a phone, so this small component draws a
real button on every line. It runs in the page itself, not in a frame, because iPhone browsers refuse the clipboard
to frames more often. Every value is set as text, never as HTML, so nothing in a listing can run as code.

What was copied or done is marked on the phone itself (the browser's local storage, line names only, no values), so
the marks are still there after going to KDP and back.
"""

from __future__ import annotations

import streamlit as st

from kdp_autopilot.listing.kdp_sheet import COPY, FILE, YOURS, Page

HTML = '<div class="sheet"></div>'

CSS = """
.sheet { font-family: var(--st-font, inherit); color: var(--kdp-ink, var(--st-text-color)); font-size: 1rem; }
.row { background: var(--kdp-surface, transparent); border: 1px solid var(--kdp-line, rgba(128,128,128,.3));
  border-radius: 0.85rem; padding: 0.75rem 0.85rem; margin: 0 0 0.6rem; }
.top { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; }
.label { font-size: 0.86rem; font-weight: 650; color: var(--kdp-muted, inherit); }
.value { margin-top: 0.3rem; font-size: 1rem; line-height: 1.45; white-space: pre-wrap; overflow-wrap: anywhere;
  -webkit-user-select: text; user-select: text; }
.choose .value { font-weight: 650; }
.long .value { max-height: 8.7em; overflow-y: auto; -webkit-overflow-scrolling: touch;
  border-left: 3px solid var(--kdp-line, rgba(128,128,128,.3)); padding-left: 0.6rem; }
.hint { margin-top: 0.35rem; font-size: 0.86rem; line-height: 1.45; color: var(--kdp-muted, inherit); }
.yours { border-style: dashed; }
.tag { display: inline-block; margin-left: 0.4rem; padding: 0.05rem 0.45rem; border-radius: 1rem;
  font-size: 0.74rem; font-weight: 650; color: var(--kdp-ink, inherit);
  background: var(--kdp-accent-soft, rgba(255,159,10,.18)); }
button { font: inherit; font-weight: 700; cursor: pointer; flex: 0 0 auto; min-width: 5.6rem; min-height: 2.75rem;
  border-radius: 0.65rem; padding: 0 0.9rem; touch-action: manipulation; -webkit-tap-highlight-color: transparent; }
button.copy { border: 0; color: var(--kdp-accent-ink, #201400); background: var(--kdp-accent, #FF9F0A); }
button.done { color: inherit; background: transparent; border: 1px solid var(--kdp-line-strong, rgba(128,128,128,.55)); }
.marked button { color: inherit; background: transparent; border: 1px solid var(--kdp-line-strong, rgba(128,128,128,.55)); }
button:focus-visible { outline: 3px solid var(--kdp-accent, #FF9F0A); outline-offset: 2px; }
.foot { display: flex; align-items: center; justify-content: space-between; gap: 0.75rem; font-size: 0.86rem;
  color: var(--kdp-muted, inherit); }
"""

JS = r"""
export default function (component) {
  const { data, parentElement } = component;
  const root = parentElement.querySelector(".sheet");
  const store = "kdp-sheet:" + data.id;
  const read = () => { try { return new Set(JSON.parse(localStorage.getItem(store) || "[]")); }
                       catch (e) { return new Set(); } };
  const write = (marks) => { try { localStorage.setItem(store, JSON.stringify([...marks])); } catch (e) {} };
  let marks = read();
  const make = (tag, name, text) => {
    const node = document.createElement(tag);
    if (name) node.className = name;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  function oldCopy(text) {
    const box = document.createElement("textarea");
    box.value = text; box.readOnly = true;
    box.style.cssText = "position:fixed;top:0;left:0;opacity:0;font-size:16px";
    document.body.appendChild(box);
    box.focus({ preventScroll: true }); box.select(); box.setSelectionRange(0, text.length);
    let ok = false;
    try { ok = document.execCommand("copy"); } catch (e) {}
    box.remove();
    return ok;
  }

  async function copy(line) {
    const clip = navigator.clipboard;
    if (line.rich && clip && clip.write && window.ClipboardItem) {
      try {
        await clip.write([new ClipboardItem({
          "text/plain": new Blob([line.value], { type: "text/plain" }),
          "text/html": new Blob([line.rich], { type: "text/html" }) })]);
        return true;
      } catch (e) {}
    }
    if (clip && clip.writeText) { try { await clip.writeText(line.value); return true; } catch (e) {} }
    return oldCopy(line.value);
  }

  function select(node) {
    const range = document.createRange(); range.selectNodeContents(node);
    const picked = window.getSelection(); picked.removeAllRanges(); picked.addRange(range);
  }

  const count = make("span", "", "");
  const showCount = () => { count.textContent = [...marks].filter((k) => data.lines.some((n) => n.key === k)).length
                                                + " of " + data.lines.length + " done"; };
  const rows = data.lines.map((line) => {
    const row = make("div", "row " + line.kind + (line.kind === "copy" && line.value.length > 260 ? " long" : ""));
    const top = make("div", "top"), label = make("div", "label", line.label);
    if (line.kind === "yours") label.append(make("span", "tag", "Your answer"));
    const isCopy = line.kind === "copy";
    const button = make("button", isCopy ? "copy" : "done");
    button.type = "button";
    const value = make("div", "value", line.value);
    const note = make("div", "hint", line.hint || ""); note.hidden = !line.hint;
    const live = make("div", "hint"); live.setAttribute("role", "status"); live.hidden = true;
    const show = () => {
      const marked = marks.has(line.key);
      row.classList.toggle("marked", marked);
      button.textContent = isCopy ? (marked ? "✓ Copied" : "Copy") : (marked ? "✓ Done" : "Mark done");
      button.setAttribute("aria-label", button.textContent.replace("✓ ", "") + ": " + line.label);
      if (!isCopy) button.setAttribute("aria-pressed", String(marked));
    };
    button.onclick = async () => {
      if (isCopy) {
        const ok = await copy(line);
        live.hidden = ok;
        live.textContent = ok ? "" : "Your browser didn't allow the copy. The words are selected: hold them, then tap Copy.";
        if (!ok) { select(value); return; }
        marks.add(line.key);
      } else if (marks.has(line.key)) { marks.delete(line.key); } else { marks.add(line.key); }
      write(marks); show(); showCount();
    };
    show();
    top.append(label, button);
    row.append(top, value, note, live);
    row.refresh = show;
    return row;
  });
  const foot = make("div", "foot"), clear = make("button", "done", "Clear the marks");
  clear.type = "button";
  clear.onclick = () => { marks = new Set(); write(marks); rows.forEach((r) => r.refresh()); showCount(); };
  foot.append(count, clear);
  showCount();
  root.replaceChildren(...rows, foot);
}
"""


def render(page: Page, sheet_id: str) -> None:
    """One KDP page of the sheet. ``sheet_id`` names the approval, so a new approval starts without marks."""
    lines = [{"key": n.key, "label": n.label, "value": n.value, "hint": n.hint, "rich": n.rich if n.kind == COPY else "",
              "kind": n.kind if n.kind in (COPY, FILE, YOURS) else "choose"} for n in page.lines]
    # Registered on every run: the same name with the same code is one component to Streamlit.
    component = st.components.v2.component("kdp_copy_sheet", html=HTML, css=CSS, js=JS)
    component(data={"id": f"{sheet_id}:{page.title.lower()}", "lines": lines},
              key=f"kdp_sheet_{sheet_id}_{page.title.lower()}")
