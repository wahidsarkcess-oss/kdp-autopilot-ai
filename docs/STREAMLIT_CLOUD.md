# Use KDP Autopilot AI online (Streamlit Community Cloud, free)

This puts the app on Streamlit Community Cloud so you can open it from your
iPhone without your computer. It costs nothing: Streamlit Community Cloud and
GitHub's private repositories are free.

## How it works

* The **app** runs from your private repository `kdp-autopilot-ai`.
* Streamlit Community Cloud wipes the app's files whenever the app restarts
  or wakes from sleep. So in **cloud mode** the app keeps your data (the
  database and every book, cover and listing file) in a second **private**
  repository, `kdp-autopilot-data`:
  * it **loads** the saved copy when it starts;
  * it **saves** a new copy about 15 seconds after you change something
    (at most every 30 seconds, every 90 seconds when only drafts changed,
    and again when the app stops); after an approval or a sign-out it saves
    within seconds;
  * if a save fails it tries again after 1, 2, 4 ... minutes (at most an
    hour). If GitHub says the app is saving too often (its rate limit), the
    app waits as long as GitHub asks and the sidebar says so; your changes
    stay on the server meanwhile;
  * the first save of each day is also kept as a **restore point** (seven
    days, on branches named `restore-monday` ... `restore-sunday`). A restart
    of the app does not replace the restore point it kept earlier that day.
* It refuses to save to a repository that is public, and it never saves over
  the online copy if loading it failed or another copy of the app saved since.
* The owner password comes from a secret (`KDP_OWNER_PASSWORD`). If you
  change the password later in the app, that change is kept. To reset a
  forgotten password, put a new value in the secret and reboot the app.
* Sign-in is required on every page, as on your PC.

## Steps (all can be done on an iPhone in Safari)

### 1. Make a token for the data repository

1. On github.com open your picture, then **Settings > Developer settings >
   Personal access tokens > Fine-grained tokens > Generate new token**.
2. Name it `KDP Autopilot data`. Pick the longest expiry offered and note the
   date: the app stops saving when the token expires (make a new one then).
3. **Repository access:** *Only select repositories* > `kdp-autopilot-data`.
4. **Permissions > Repository permissions > Contents:** *Read and write*.
   Nothing else is needed.
5. Generate it and copy it. GitHub shows it only once.

### 2. Deploy the app

1. Open <https://share.streamlit.io> and sign in with GitHub. Allow it to
   see your private repositories if it asks.
2. **Create app** and choose to deploy from a GitHub repository:
   * Repository: `wahidsarkcess-oss/kdp-autopilot-ai`
   * Branch: `main`
   * Main file path: `app.py`
3. Open **Advanced settings**. Pick Python **3.12** and paste this into
   **Secrets**, with your token and a password of 12 characters or more:

   ```toml
   KDP_CLOUD_MODE = "true"
   KDP_SYNC_REPO = "wahidsarkcess-oss/kdp-autopilot-data"
   KDP_SYNC_TOKEN = "paste-the-token-here"
   KDP_OWNER_PASSWORD = "your-owner-password"
   ```

4. **Deploy.** The first start takes a few minutes while it installs.

### 3. Keep it private

* An app made from a private repository is private: only people you invite
  can open it. In the app's **Settings > Sharing**, invite only your own
  email address. Viewers sign in with Google or an emailed link.
* Free accounts get **one** private app at a time.
* Keep both repositories private. The app stops saving if
  `kdp-autopilot-data` is ever made public.

### 4. Use it

Open the app's address in Safari and sign in with your owner password. Tap
the Share button and **Add to Home Screen** to get an icon. Check
**Settings > Backups > Online copy of your data**: it shows the last save,
has a **Save now** button and lists the restore points.

## Moving your PC data online (optional)

1. On the PC: **Settings > Backups > Create a full backup now**, then
   **Prepare download** and save the zip (or send it to your phone).
2. Online: **Settings > Backups > Restore from a backup file**, pick the zip,
   type your owner password and `RESTORE`.
3. Sign in again with your owner password. The restored data is saved to the
   online copy within a minute.

The PC copy never reads or writes the online copy: the two are separate.

## Limits to know

* The app **sleeps after 12 hours** without visits. Opening it wakes it in
  about a minute and it loads your saved copy again.
* Memory is limited (about 0.7 to 2.7 GB). Very large coloring or puzzle books
  may be too heavy; make them in smaller batches if the app restarts during a
  build.
* GitHub refuses single files over 95 MB; the app warns you if one is that big.
* Changes made in the last 30 seconds or so before a crash may not be saved
  online. The sidebar of every page says when the online copy was last saved;
  use **Save now** after important work.
* Text you paste from Claude, and edits in the chapter editor, are kept as a
  **draft** each time you tap outside the box. If Safari reloads the page or
  you sign in again, the text is put back (with a **Discard the draft**
  button). Tap outside the box before you switch apps, so the text is sent.
  The best-seller paste box is not kept: the app promises not to store pasted
  Amazon text. Drafts are kept only while you are signed in; after a sign-out
  the box says the text was not kept, and you sign in again to keep it.

## If something goes wrong

* **"KDP Autopilot AI could not start"** with a GitHub message: check the
  secrets (repository name and token), and that the token has *Contents:
  Read and write* on `kdp-autopilot-data` and has not expired. Fix the secret
  in the app's settings and reboot it. The saved copy is not changed.
* **"changed by another copy of the app"**: only one copy should save to the
  data repository. Reboot the app (**Manage app > Reboot app**) to load the
  newest copy.
* **Wrong data after a mistake:** load a restore point under **Settings >
  Backups > Online copy of your data > Restore points**.

## Settings used online

| Secret | Needed | Meaning |
| --- | --- | --- |
| `KDP_CLOUD_MODE` | yes | `"true"` turns on cloud mode: production settings, sign-in on every page, saving to the data repository, local automatic backups off. |
| `KDP_SYNC_REPO` | yes | The private data repository, `owner/name`. |
| `KDP_SYNC_TOKEN` | yes | Fine-grained token with Contents: Read and write on that repository only. Never shown or logged. |
| `KDP_OWNER_PASSWORD` | yes | Owner password (12 characters or more). Applied when new or changed. |
| `KDP_SYNC_BRANCH` | no | Branch for the saved copy (default `main`). |
