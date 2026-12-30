# Creator Studio redesign (v0.18.0): audit and implementation plan

## 1. What the app is today (audit)

| Area | Finding |
|---|---|
| Framework | Python 3.13, Streamlit 1.68 (multipage `st.navigation`), one entry point `app.py` -> `kdp_autopilot.ui.shell.run()` |
| Data | SQLite through SQLAlchemy 2, schema v18 with migrations and append-only triggers. Online copy saved to the owner's private GitHub data repository (`cloud_sync`). |
| Sign-in | Owner password (salted hash), session token in `st.session_state`, optional "keep me signed in" cookie (`device_cookie.py`). Approvals ask for the password again. |
| Styling | Colours, radius and fonts in `.streamlit/config.toml` `[theme]` (light only, indigo); extra CSS in `ui/theme.py`, injected with `st.html`, targeting stable `data-testid` and `st-key-*` classes. No web fonts or CDNs. |
| Navigation | `ui/navigation.py` (pure data, 21 pages in 6 groups) -> `shell.py`. Since v0.32 the menu shows Home, My books and one entry for each of five groups; an entry opens a list of its pages (`ui/hub_page.py`). "Always show every page" in Settings puts them all in the menu (stored in the database, `ui_prefs`). |
| Home | `pages.render_dashboard`: hero, start cards, four counts, book cards with next step, sales, activity, research card, system status. All from real data (`services/home.py`, `dashboard.research_card`, `stats`). |
| Real data available for the new dashboard | Book cards and stages (`home.overview`), 16-stage workflow per written book with problems (`workflow.book_workflow`), publishing gate (`quality.readiness`), latest quality report checks (`quality.latest_report`/`report_checks`), opportunity scores with factors and confidence (`opportunities.latest_score`/`load_result`), recent activity (`home.recent_activity`), AI provider settings (manual Claude always; Ollama local, optional; paid API off by default). |
| Deployment | Streamlit Community Cloud, test app deploys from branch `claude/zen-lovelace-4ztjvj`. Nothing is deployed by this work. |
| Tests | 1,260 tests (pytest + Streamlit AppTest + EPUBCheck), all passing at v0.17.3 before this work. |

## 2. Decisions forced by the framework (no rewrite)

The app stays a Streamlit app: rewriting it in another framework would be a major architectural change and would risk the publishing, quality and sign-in workflows. Within Streamlit:

1. **Light and dark mode.** Both palettes are defined in `.streamlit/config.toml` (`[theme.light]`, `[theme.dark]` and their sidebars), so every Streamlit control, table and chart is drawn in the right colours, not just recoloured by CSS. The app's own CSS has a matching token set for each mode. The choice is stored in the database (like the menu choice) and in the browser. Streamlit can only switch theme when the page loads, so switching reloads the page once. A device that is not "kept signed in" would be signed out by that reload, so there the choice is saved and applies the next time the app is opened (or at once through Streamlit's own ⋮ -> Settings -> theme).
2. **Sidebar.** Streamlit's sidebar is used: it already collapses (the « button), becomes a drawer on phones and has collapsible group headings. Pages get the requested groups. "Settings" and "Help" sit in the last group, at the bottom.
3. **Icons.** Streamlit pages accept only Material Symbols (bundled with Streamlit, offline). They are used throughout in place of Lucide, which would need another icon font.
4. **Hero picture.** An illustration drawn for the app (SVG, books, a tablet, warm orange light) is bundled; no stock photo is downloaded.
5. **Global search** searches the owner's books by title and opens them; there is no app-wide full-text search.
6. **Notifications** list real open items on books (problems found by the 16-stage tracker). There is no push or email notification.
7. **AI assistant.** The app has no chat: writing uses claude.ai by copy and paste (free) or Ollama on the owner's computer. The panel says which is active, unavailable or not set up, and links to where each is used. Nothing pretends to chat.
8. **Quality score** = checks that passed in each book's latest quality report, as a percentage, with the number of books it covers. With no report: "Not checked yet".

## 3. Phases

1. Audit (this file). Baseline: 1,260 tests passing.
2. Design foundation: palettes, CSS tokens for both modes, buttons, cards, pills, theme switch.
3. Navigation: groups, Help page, active-page highlight, theme switch in the sidebar.
4. Dashboard: top bar, hero, four performance cards, continue your work, publishing readiness, research spotlight, quick tools, AI panel. Empty states everywhere.
5. Existing pages: the CSS applies to every page; light-only colours in the CSS are replaced by tokens.
6. Testing: full suite, new tests (theme, navigation, dashboard data and empty states), real-browser checks of both themes on desktop and iPhone size (console errors, horizontal overflow, broken routes).
7. Delivery: summary, screenshots, push to the test branch only. Deployment is the owner's decision.

## 4. Results (v0.18.0)

**Built**

| Brief item | Where | Notes |
|---|---|---|
| Palettes, light and dark | `.streamlit/config.toml`, `ui/theme.py` (`TOKENS`, `stylesheet`) | Every colour in the app CSS is a token defined for both modes (tested). |
| Theme switch, persistence | `ui/appearance.py`, `services/ui_prefs.py` | Sidebar and Settings (it was on Home too until v0.25.1). Saved in the database and the browser. Reloads once, only where that keeps the owner signed in; never more than one reload in a row. |
| Sidebar groups, Help | `ui/navigation.py`, `ui/help_page.py` | Workspace / Publishing / Research / Production / Trust & Quality / Account & help. The sidebar collapses (the « button) and is a drawer on phones (Streamlit's own). |
| A. Top bar | `ui/studio_page.py` | Greeting and date, Search (book titles), Alerts (tracker problems), AI status. The Light/Dark switch was taken off in v0.25.1. Settings and Help are in the menu (Streamlit has no profile menu). |
| B. Hero | same | Exact headline, text and buttons; illustration `assets/hero.svg`, hidden on phones. |
| C. Four cards | `services/studio.py` `kpis` | Books in progress, Ready to publish, Research opportunities (scored niches, and how many are worth pursuing), Quality score (passed checks / all checks in each book's latest report, else "Not checked yet"). |
| D. Continue your work | `active_books`, `cover_thumbnail` | Cover picture (the book's own Kindle cover or coloring front) or initials, stage, progress, last change, Continue. |
| E. Publishing readiness | `readiness` | Seven checks from the 16-stage tracker: green done, amber started, red problem, grey not started. |
| F. Research spotlight | `spotlight` | Stored opportunity scores only; a factor that could not be evaluated says so. |
| G. Quick tools | `TOOLS` | Book Factory, Manuscript Editor, Cover Studio, Originality Guard. |
| H. AI assistant | `ai_status` | Claude copy-paste: Active. Ollama: Unavailable online, Active or Not set up locally. Paid AI: Off unless turned on. Read from settings; nothing is called. |

**Checks run**

- Full suite: 1,279 passed, 0 failed (pytest with Streamlit AppTest and EPUBCheck); ruff clean.

- New tests: `tests/test_creator_studio.py` (19). Changed expectations, on purpose, for the new Home cards: `test_home.py`, `test_ui.py`, `test_login_gate.py`; menu groups: `test_easier_flow.py`, `test_home.py`, `test_ui.py`.
- Sabotage: 8 deliberate breaks (warnings counted as passed, published books in Continue, markup characters in the switch script, a made-up quality value, Ollama shown active online, any-word search, amber shown green, a missing dark token): all caught.
- Real browser (Chromium, Playwright), desktop 1280 px and iPhone 13, both themes: no console errors from the app, no horizontal overflow, all 22 pages open without an error on desktop and phone, the switch changes theme and survives a reload, a new browser picks up the saved choice, search finds a book. Streamlit itself logs two 404s when a page is opened by its address (it probes `<page>/_stcore/health` first); they are harmless and not from the app.

**Not done / limits**

- Lucide icons: Material Symbols are used (Streamlit pages accept only those).
- Tablet was checked by the CSS breakpoint, not on a real iPad; Safari was emulated in Chromium, not run on a real iPhone.
- The sidebar has no icon-only collapsed mode (Streamlit hides it fully).
- The one-reload guard is tested on the script's text, not by forcing a browser to refuse the stored value.
