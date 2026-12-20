# Deploying KDP AUTOPILOT AI

The app is built to run on **your own Windows computer** and to be opened from
that computer's browser or from **your iPhone's browser**. Nothing here needs
a paid service, a hosting account or a subscription.

## 1. Install on Windows (once)

1. Install Python 3.11 or later from python.org. During setup, tick
   **"Add python.exe to PATH"**.
2. Download the project (GitHub: Code > Download ZIP, or `git clone`) and
   unzip it, for example to `C:\KDP-Autopilot`.
3. Double-click `scripts\windows\install.bat`. It makes a private Python
   environment in `.venv` and installs the free packages in
   `requirements.txt`. It also copies `.env.example` to `.env`.

## 2. Use it on the computer

1. Double-click `scripts\windows\start.bat` and keep the black window open.
2. Your browser opens `http://localhost:8501`. If it does not, open that
   address yourself. If port 8501 is already used (for example the app is
   already open in another black window), the window says so and the app
   uses the next free port, such as `http://localhost:8502`.
3. **First time only:** the window shows a line like
   `One-time owner setup code: 3C31DD-3ED727-DD44BE`. Enter that code and
   choose an owner password (12 characters or more). This password is for
   this app only. Never use or enter your Amazon or KDP password here.
4. Sign in. Every page needs the owner password. Refreshing the browser
   signs you out, and you are signed out after 30 idle minutes, unless you
   tick **Keep me signed in on this device for 7 days** (only on your own
   devices). Approving a book always asks for the password.
5. To stop the app, close the black window.

`start.bat` listens on this computer only. Nothing else can reach it.

Forgot the password? Run `scripts\windows\set-owner-password.bat`.

## 3. Open it on your iPhone at home (same Wi-Fi)

Free, no account needed. Use only on your own trusted home Wi-Fi: the
connection between iPhone and computer is not encrypted.

1. Start the app with `start.bat` once and set the owner password (step 2).
   Close it.
2. Double-click `scripts\windows\start-home-wifi.bat`. It first runs the
   readiness checks (owner password set, sign-in on, safe server settings)
   and refuses to start if any fails.
3. It prints a line like `On your iPhone (same Wi-Fi), open:
   http://192.168.1.20:8501`. If it cannot find the address, run `ipconfig`
   and use the "IPv4 Address" of your Wi-Fi adapter.
4. The first time, Windows may ask whether Python may use the network. Allow
   **Private networks** only. Do not allow public networks.
5. On the iPhone, open Safari, type that address and sign in.
6. Optional: in Safari tap Share > **Add to Home Screen** to get an app icon.

The layout adapts to the phone: the menu folds into the button at the top
left, columns stack, and wide tables scroll sideways.

## 4. Readiness checks

`python -m kdp_autopilot.deploy_check` (or Settings > Security in the app)
reports:

| Check | Needed for home Wi-Fi |
| --- | --- |
| Owner password set | FAIL blocks start |
| Sign-in on every page | FAIL blocks start |
| Environment is production | warning only (the scripts set it) |
| Recent full backup (7 days) | warning only |
| Paid AI off, cap $0 | warning only |
| Web server settings (local-only default, XSRF and CORS on, error details hidden, no static files) | FAIL blocks start |

`scripts\windows\check.bat` runs the checks and the automated tests.

## 5. Backups

* An automatic full backup is made when the app starts, at most once a day,
  and the newest 14 are kept (`KDP_AUTO_BACKUP`, `KDP_BACKUP_KEEP`).
* Make one any time on Settings > Backups or with `scripts\windows\backup.bat`.
* Backups are zip files in `data\backups\full\`. They hold your private work
  and are not encrypted. Copy them regularly to a private place (an
  external drive, or a private cloud folder you already use).
* **Restore**: close the app, wait two minutes, run
  `scripts\windows\restore.bat`, drag the backup file into the window and
  type `RESTORE`. Your current data is backed up and moved to
  `data\restore-previous-<time>\` first. Start the app again and sign in with
  the owner password stored in that backup.

## 6. macOS or Linux

`scripts/run.sh` installs on first run and starts the app on this computer.
`scripts/run.sh --home-wifi` runs the readiness checks, prints the home
network address and listens on the network.

## 7. Away from home

* **Online, free (built in since v0.14.0).** Run the app on Streamlit
  Community Cloud from a private repository, with your data saved to a second
  private repository after each change. No computer needed. Steps:
  [STREAMLIT_CLOUD.md](STREAMLIT_CLOUD.md).

Other options exist but are **not** configured by this project. Each needs a
decision from you, and some need an account.

* **Private network app (recommended if you need it).** A free tool such as
  Tailscale (personal plan, needs an account) links your iPhone and computer
  privately and can give an HTTPS address that only your own devices can
  open. The app keeps listening on this computer only. Not tested here.
* **Public internet hosting (not recommended).** Putting the app on a cloud
  server or opening a router port exposes it to everyone. It would need HTTPS
  in front, security headers, an expert review and usually a paid server. Do
  not do this without deciding it on purpose.

## Settings reference

| Variable | Default | Meaning |
| --- | --- | --- |
| `KDP_ENVIRONMENT` | development (scripts set production) | In production, sign-in cannot be switched off. |
| `KDP_REQUIRE_LOGIN` | true | Owner sign-in on every page. Can be false only outside production. |
| `KDP_DATA_DIR` | ./data | Database, files, logs and backups. |
| `KDP_AUTO_BACKUP` | true | One automatic full backup a day at start. |
| `KDP_BACKUP_KEEP` | 14 | Automatic and manual backups kept (safety backups from a restore are kept too). |
| `KDP_EXTERNAL_AI_ENABLED` / `KDP_MAX_EXTERNAL_API_SPEND_USD` | false / 0 | Paid AI stays off and at $0. |
| `KDP_OWNER_PASSWORD` | not set | Optional. Sets the owner password at start when new or changed (no setup code needed). |
| `KDP_CLOUD_MODE` | false | Online hosting: see [STREAMLIT_CLOUD.md](STREAMLIT_CLOUD.md). Needs `KDP_SYNC_REPO`, `KDP_SYNC_TOKEN`, `KDP_OWNER_PASSWORD`. |
| `KDP_SYNC_REPO` / `KDP_SYNC_TOKEN` / `KDP_SYNC_BRANCH` | not set / not set / main | Private data repository used only in cloud mode. |
