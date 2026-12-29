# Security audit

This is the security review of KDP AUTOPILOT AI against section 16 of the
build specification. It was first written for version 0.8.0 (Phase 8) and was
checked again for version 0.13.1, which covers the pages added since: Create a
book, the coloring, puzzle and journal makers, Home, the research flow and the
Research Dashboard. It lists what protects the app, how
each point is tested, and what is still the owner's job. It is a review by the
developer, not an independent penetration test.

## What the app is

A single-owner web app that runs on the owner's own computer (Windows, macOS
or Linux) and stores everything in one SQLite database plus files under
`data/`. It never contacts Amazon or KDP, never submits or publishes anything,
and makes no paid AI calls. Network code lives in five modules only, each
optional: the OpenRouter client (openrouter.ai only), the DataForSEO keyword
client (a paid service, off unless its switch and your own account are set, and
asked only when you press its button), the local Ollama client (refuses addresses that are not this
computer or the private network), the online-mode sync (GitHub's API only),
and, since v0.16 (schema v18), the source checker, which contacts a library
source's https address or DOI record only when the owner has switched online
checks on and presses the button for that source. It refuses plain http,
private, loopback and link-local addresses (re-checked on every redirect, at
most five), non-standard ports and Amazon hosts, caps the response size, sends
a generic User-Agent, and never changes a source or a verdict.

## Controls

| Spec requirement | How it is met | Tested in |
| --- | --- | --- |
| Never store Amazon passwords; never request KDP passwords | No field asks for them; every password screen says not to enter them. There is no Amazon or KDP login code at all. | `test_security.py` (no Amazon/KDP network code) |
| Never commit API keys; environment variables for credentials | No paid client is installed; optional settings come from `KDP_*` variables or a git-ignored `.env`. The log masks keys, tokens and passwords. | `test_security.py`, `test_logging.py` |
| Exclude database and private files from Git | `.gitignore` excludes `data/`, `*.db`, `*.sqlite`, `.env`, `*.zip` (backups), `.venv/`. | `test_security.py`, `test_hardening.py` |
| Validate upload types and sizes | Every upload box names its file types; CSV and text are size-capped and decoded strictly; pictures are decoded, size- and pixel-capped and re-encoded; the web server caps uploads at 25 MB. | `test_files.py`, `test_production_engine.py`, `test_hardening.py` |
| Sanitize filenames | `files.sanitize_filename` strips folders, odd characters and over-long names; stored files are named by their SHA-256. | `test_files.py` |
| Protect against malicious documents | CSV text written for spreadsheets is protected against formula injection; uploaded pictures are rebuilt from pixels (hidden data dropped); generated EPUBs are checked for scripts, remote resources and XML entities; backup zips are checked for unsafe names, links and zip bombs before anything is extracted; Excel (.xlsx) sales reports are read by the app's own reader, which refuses encrypted entries, DTDs and XML entities and caps the number of entries, the unpacked size and each part's size; EPUBCheck reports are size-capped JSON, matched file by file (SHA-256) to the build's EPUB before they are read. No `eval`, `exec`, `pickle`, `shell=True`, `extractall` or raw HTML anywhere in the app. | `test_production_engine.py`, `test_backup.py`, `test_hardening.py` |
| Keep an audit trail | Sign-ins, failed sign-ins, lockouts, password changes, approvals, status changes, imports, backups, downloads and restores are written to `audit_logs`. Approval, sales and claim-verdict records cannot be changed or deleted (database triggers). Since v0.16 (schema v17) claim evidence and quotation decisions are append-only too, reference-library sources can't be deleted (only retired), and a correction's original passage can't be changed, nor a decided correction (except accepted to applied). Since schema v18 manual claims and source-check results are append-only, and the v18 upgrade reopens old typed-source clinical verdicts by adding rows, never by changing them. | `test_owner_auth.py`, `test_publishing.py`, `test_backup.py`, `test_qc_workspace.py`, `test_manual_claims.py`, `test_source_check.py`, `test_legacy_reopen.py` |
| Do not expose private manuscript files publicly | Phase 8 puts the owner sign-in in front of **every** page, so no manuscript, report or download is reachable without it. Static file serving is off. The server listens on this computer only unless the owner starts the home Wi-Fi script, which first checks that the owner password exists and sign-in is on. | `test_login_gate.py`, `test_hardening.py` |
| Show pasted and AI text safely | Best-seller lists, CSV files, manuscript passages in the quality workspaces and Claude's answers are shown through `theme.md` (escaped, shown exactly as typed) or `theme.no_images` (chapters and reports keep their formatting, but Markdown pictures are turned off), so pasted text can't make the browser load a picture from the internet. Raw HTML is never rendered from such text; the few `st.html` blocks escape every value. | `test_markdown_safety.py` |
| Owner authentication before approval actions | Approval needs a signed-in owner session **and** the password typed again within five minutes. | `test_owner_auth.py`, `test_kdp_ui.py` |
| Secure session handling appropriate to the deployment | Random 256-bit token kept in the server-side session of the open browser tab (never in the address); the database keeps only its SHA-256. Sessions end after 30 idle minutes, 8 hours, sign-out, or a password change. "Keep me signed in on this device" (off by default) also keeps the token in a cookie on that device (SameSite=Strict, Secure over HTTPS, 7 days); that session ends 7 days after its last use, on sign-out, on "Sign out everywhere" (Settings > Security, which lists the devices) or on a password change, its token is replaced at most once a day, and approvals still need the password re-entered. Five wrong passwords lock sign-in for five minutes, and five wrong setup codes cancel the one-time code (a new one is made at the next start). Passwords are stored as salted scrypt hashes and never logged. Streamlit's XSRF and CORS protection are on and error details are hidden from the browser. | `test_owner_auth.py`, `test_login_gate.py`, `test_hardening.py`, `test_remember_me.py` |

Other points checked in this audit:

* **Cost control**: paid AI is off and the spend cap is $0 by default; a cap
  above $0 is refused unless paid AI is switched on on purpose.
* **Configuration**: in `production` (which the Windows start scripts set)
  sign-in cannot be switched off.
* **Backups**: written with SQLite's online backup API, hashed in a manifest,
  verified before restore, restored only from the command line with the app
  stopped, and the replaced data is kept, never deleted. Backup files are
  readable only by the owner's account on macOS and Linux.
* **Dependencies**: all free and open source; no paid service is required.
  `pip-audit` found no known vulnerabilities in the versions installed from
  `requirements.txt` on 2026-12-18 (Streamlit 1.68, Pillow 13.0, pypdf 7.4,
  ReportLab 5.1, EbookLib 0.21). Run it again before each release.
  EbookLib is AGPL-3.0 (fine for running the app yourself; check before
  distributing it to others).

## Known risks and limits (the owner's part)

1. **Home Wi-Fi access is not encrypted.** `start-home-wifi.bat` serves plain
   HTTP on the home network. Anyone on that network could read traffic,
   including the password as it is typed. Use it only on your own trusted
   Wi-Fi, never on public or shared networks. For access away from home, see
   the options in `docs/DEPLOYMENT.md`; none is set up by this project.
2. **Backups are not encrypted.** They contain your manuscripts and sales
   records. Keep them on your own computer or a private, encrypted location.
3. **Lockout can be triggered by others on the same network.** The five-try
   lockout protects the password but someone on your network could keep you
   locked out by typing wrong passwords. Stop the app and use it locally
   (`start.bat`) if that happens.
4. **The setup code is written to the log** until the owner password is set
   (that is how the owner proves access to the computer). Logs are kept out of
   Git and out of backups.
5. **Refreshing the browser signs you out**, because the session lives only in
   the open tab, unless you tick **Keep me signed in on this device**. That
   box trusts the device: anyone using it unlocked can open the app for up to
   7 days after it was last used (view, edit, delete and download books;
   approving still needs the password). The cookie is written by a page
   script, because Streamlit cannot send cookie headers, so it cannot be
   HttpOnly: a script injected into the page could read it. The app escapes
   book text and blocks images and raw HTML in it, replaces the token at most
   once a day, and can end every sign-in from Settings > Security > **Sign out
   everywhere**. Tick the box only on your own devices.
6. **Security headers** such as Content-Security-Policy cannot be set from
   Streamlit itself. They would need a reverse proxy, which only matters if
   the app is ever put on the internet.
7. **Not a substitute for an expert review.** No external penetration test was
   done. Do not put the app on the public internet without one.
