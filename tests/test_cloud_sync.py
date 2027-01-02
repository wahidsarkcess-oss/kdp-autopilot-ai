"""Cloud mode: saving the data to a private GitHub repository and loading it back (fake GitHub, no network)."""

from __future__ import annotations

import json
from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import select

from kdp_autopilot import cloud_sync
from kdp_autopilot.cloud_sync import CloudSync, CloudSyncError, git_blob_sha
from kdp_autopilot.config import ConfigError, Settings, load_settings
from kdp_autopilot.db.models import Niche, UserSetting
from kdp_autopilot.db.session import create_db_engine, make_session_factory, session_scope
from kdp_autopilot.services import owner_auth
from kdp_autopilot.services.bootstrap import bootstrap
from tests.fake_github import REPO, FakeGitHub

PASSWORD = "harbour-lantern-42"
TOKEN = "github_pat_test_value_never_shown"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture(autouse=True)
def _reset_sync():
    cloud_sync.reset_sync()
    yield
    cloud_sync.reset_sync()


def cloud_settings(folder: Path, **extra) -> Settings:
    values = dict(environment="production", data_dir=folder, cloud_mode=True, sync_repo=REPO, sync_token=TOKEN,
                  owner_password=PASSWORD, auto_backup=False)
    values.update(extra)
    return Settings(**values)


def start(folder: Path, fake: FakeGitHub, **extra):
    """Start the app like Streamlit does, with the fake GitHub behind the sync."""
    cloud_sync.reset_sync()
    settings = cloud_settings(folder, **extra)
    cloud_sync.get_sync(settings, transport=fake)
    ctx = bootstrap(settings)
    ctx.sync.stop_background()
    return ctx


def niches(ctx) -> list[str]:
    with session_scope(ctx.session_factory) as s:
        return sorted(s.scalars(select(Niche.name)))


def add_niche(ctx, name: str) -> None:
    with session_scope(ctx.session_factory) as s:
        s.add(Niche(name=name))


# --- settings ----------------------------------------------------------------------------------

def test_cloud_mode_needs_its_secrets_and_never_shows_them():
    with pytest.raises(ConfigError) as err:
        load_settings(env={"KDP_CLOUD_MODE": "true", "KDP_SYNC_TOKEN": TOKEN})
    assert "KDP_SYNC_REPO" in str(err.value) and "KDP_OWNER_PASSWORD" in str(err.value)
    assert TOKEN not in str(err.value)

    settings = load_settings(env={"KDP_CLOUD_MODE": "true", "KDP_SYNC_REPO": f"https://github.com/{REPO}.git",
                                  "KDP_SYNC_TOKEN": TOKEN, "KDP_OWNER_PASSWORD": PASSWORD})
    assert settings.environment == "production" and settings.require_login
    assert settings.auto_backup is False and settings.backup_keep == 3
    assert settings.sync_repo == REPO and settings.sync_branch == "main" and settings.sync_enabled
    shown = json.dumps(settings.public_summary()) + repr(settings) + str(settings)
    assert TOKEN not in shown and PASSWORD not in shown


def test_cloud_mode_refuses_other_environments_and_bad_names():
    with pytest.raises(ConfigError, match="production"):
        load_settings(env={"KDP_CLOUD_MODE": "true", "KDP_ENVIRONMENT": "development", "KDP_SYNC_REPO": REPO,
                           "KDP_SYNC_TOKEN": TOKEN, "KDP_OWNER_PASSWORD": PASSWORD})
    with pytest.raises(ConfigError, match="sync_repo"):
        load_settings(env={"KDP_SYNC_REPO": "not a repo"})
    with pytest.raises(ConfigError, match="sync_branch"):
        load_settings(env={"KDP_SYNC_BRANCH": "../main"})


def test_pc_settings_never_sync(tmp_path):
    settings = Settings(environment="test", data_dir=tmp_path, sync_repo=REPO, sync_token=TOKEN)
    assert not settings.sync_enabled
    assert cloud_sync.get_sync(settings) is None


# --- first start, saving and loading -------------------------------------------------------------

def test_first_start_saves_a_copy_and_a_fresh_start_loads_it(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "a", fake)
    assert ctx.sync.status().start_result == "empty"
    add_niche(ctx, "Backyard ponds")
    (ctx.settings.resolved_data_dir / "production").mkdir()
    (ctx.settings.resolved_data_dir / "production" / "interior.pdf").write_bytes(b"%PDF synthetic interior")
    assert ctx.sync.pending
    assert ctx.sync.save() is True
    assert not ctx.sync.pending

    files = fake.files()
    assert "README.md" in files  # the repository's own files are kept
    assert "manifest.json" in files and "database/kdp_autopilot.db" in files
    assert files["files/production/interior.pdf"] == b"%PDF synthetic interior"
    assert not any(p.startswith(("files/logs", "files/backups", "files/app.heartbeat", "files/.cloud-sync"))
                   for p in files)
    assert fake.commits[fake.refs["main"]]["parents"] == []  # one snapshot, no growing history
    ctx.engine.dispose()

    # A new server with an empty disk (what a restart on Streamlit Cloud looks like).
    ctx2 = start(tmp_path / "b", fake)
    assert ctx2.sync.status().start_result == "loaded"
    assert niches(ctx2) == ["Backyard ponds"]
    assert (ctx2.settings.resolved_data_dir / "production" / "interior.pdf").read_bytes() == b"%PDF synthetic interior"
    ctx2.engine.dispose()


def test_unchanged_data_is_not_sent_again_and_changes_send_only_new_files(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    add_niche(ctx, "Sourdough")
    big = ctx.settings.resolved_data_dir / "covers"
    big.mkdir()
    (big / "cover.png").write_bytes(b"\x89PNG" + bytes(range(256)) * 400)
    ctx.sync.save()
    head = fake.refs["main"]
    calls = len(fake.calls)
    assert ctx.sync.save() is False  # nothing changed: nothing is sent
    assert fake.refs["main"] == head and len(fake.calls) == calls

    uploads = fake.uploads
    add_niche(ctx, "Beekeeping")
    assert ctx.sync.save() is True
    assert fake.uploads - uploads == 2  # the database and the manifest; the cover was already there
    ctx.engine.dispose()


def test_restart_on_the_same_disk_uses_the_local_copy(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    add_niche(ctx, "Origami")
    ctx.sync.save()
    ctx.engine.dispose()
    blob_reads = sum(1 for m, p in fake.calls if m == "GET" and "/git/blobs/" in p)
    ctx2 = start(tmp_path, fake)
    assert ctx2.sync.status().start_result == "current"
    assert sum(1 for m, p in fake.calls if m == "GET" and "/git/blobs/" in p) == blob_reads
    assert niches(ctx2) == ["Origami"]
    ctx2.engine.dispose()


def test_newer_online_copy_replaces_an_older_local_one(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "a", fake)
    add_niche(ctx, "First")
    ctx.sync.save()
    ctx.engine.dispose()
    other = start(tmp_path / "b", fake)
    add_niche(other, "Second")
    other.sync.save()
    other.engine.dispose()
    again = start(tmp_path / "a", fake)  # disk "a" still has the older copy
    assert again.sync.status().start_result == "loaded"
    assert niches(again) == ["First", "Second"]
    again.engine.dispose()


# --- safety ------------------------------------------------------------------------------------

def test_public_repository_is_refused_before_anything_is_read_or_written(tmp_path):
    fake = FakeGitHub(private=False)
    settings = cloud_settings(tmp_path)
    cloud_sync.get_sync(settings, transport=fake)
    with pytest.raises(CloudSyncError, match="public"):
        bootstrap(settings)
    assert not any(m in ("POST", "PATCH") for m, _ in fake.calls)
    assert not settings.resolved_db_path.exists()


def test_repository_made_public_later_stops_saving(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    ctx.sync.save()
    fake.private = False
    ctx.sync._private_checked = -1e12  # the hourly check is due
    add_niche(ctx, "Secret plans")
    with pytest.raises(CloudSyncError, match="public"):
        ctx.sync.save()
    assert ctx.sync.pending and "public" in ctx.sync.status().last_error
    ctx.engine.dispose()


def test_damaged_online_copy_stops_start_and_is_never_overwritten(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "a", fake)
    add_niche(ctx, "Kept safe")
    ctx.sync.save()
    ctx.engine.dispose()
    files = fake.files()
    db = bytearray(files["database/kdp_autopilot.db"])
    db[2000:2100] = b"\xff" * 100
    files["database/kdp_autopilot.db"] = bytes(db)
    head = fake.commit_files(files)

    settings = cloud_settings(tmp_path / "b")
    sync = cloud_sync.get_sync(settings, transport=fake)
    with pytest.raises(CloudSyncError, match="failed its checks"):
        bootstrap(settings)
    with pytest.raises(CloudSyncError, match="not loaded"):
        sync.save()
    assert fake.refs["main"] == head


def test_wrong_blob_download_is_refused(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "a", fake)
    ctx.sync.save()
    ctx.engine.dispose()
    db_sha = fake.trees[fake.commits[fake.refs["main"]]["tree"]]["database/kdp_autopilot.db"]
    fake.blobs[db_sha] = b"something else"
    settings = cloud_settings(tmp_path / "b")
    cloud_sync.get_sync(settings, transport=fake)
    with pytest.raises(CloudSyncError, match="did not download correctly"):
        bootstrap(settings)


def test_save_stops_when_another_copy_saved_first(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    ctx.sync.save()
    other = fake.commit_files({"README.md": b"changed elsewhere"})
    add_niche(ctx, "Late change")
    with pytest.raises(CloudSyncError, match="another copy"):
        ctx.sync.save()
    assert fake.refs["main"] == other
    ctx.engine.dispose()


def test_bad_token_message_is_plain_and_has_no_token(tmp_path):
    fake = FakeGitHub()
    fake.fail_next["GET"] = 401
    settings = cloud_settings(tmp_path)
    cloud_sync.get_sync(settings, transport=fake)
    with pytest.raises(CloudSyncError) as err:
        bootstrap(settings)
    assert "KDP_SYNC_TOKEN" in str(err.value) and TOKEN not in str(err.value)


def test_bad_token_message_includes_githubs_reason_but_never_the_token(tmp_path):
    fake = FakeGitHub()
    fake.answer_next["GET"] = (401, {}, "Bad credentials")
    settings = cloud_settings(tmp_path)
    cloud_sync.get_sync(settings, transport=fake)
    with pytest.raises(CloudSyncError) as err:
        bootstrap(settings)
    message = str(err.value)
    assert "KDP_SYNC_TOKEN" in message
    assert "(GitHub said: Bad credentials)" in message
    assert TOKEN not in message


def test_bad_token_message_without_a_reason_from_github_stays_plain():
    message = cloud_sync._github_problem(401, b"not json", "someone/kdp-autopilot-data")
    assert "KDP_SYNC_TOKEN" in message and "GitHub said" not in message


def test_bad_token_reason_is_cut_short_and_kept_printable():
    payload = json.dumps({"message": "Bad\ncredentials\x1b[31m" + "x" * 500}).encode()
    message = cloud_sync._github_problem(401, payload, "someone/kdp-autopilot-data")
    assert "\n" not in message and "\x1b" not in message
    assert "GitHub said: Badcredentials[31m" in message
    assert len(message) < 400


def test_passing_server_errors_are_retried(tmp_path):
    fake = FakeGitHub()
    sync = CloudSync(cloud_settings(tmp_path), transport=fake)
    sync.github._pause = 0
    fake.fail_next["GET"] = 502
    assert sync.github.is_private() is True


# --- background saving -------------------------------------------------------------------------

def test_saves_wait_for_changes_to_settle(tmp_path):
    fake = FakeGitHub()
    clock = Clock()
    settings = cloud_settings(tmp_path)
    sync = CloudSync(settings, transport=fake, clock=clock)
    cloud_sync._instance = sync
    ctx = bootstrap(settings)
    sync.stop_background()
    sync.save()
    add_niche(ctx, "One")
    assert sync.pending and not sync.due()  # just changed
    clock.now += cloud_sync.SETTLE_SECONDS + 1
    assert not sync.due()  # saved less than MIN_GAP ago
    clock.now += cloud_sync.MIN_GAP_SECONDS
    assert sync.due() and sync.save_if_due() and not sync.pending
    ctx.engine.dispose()


def test_only_writes_mark_the_data_as_changed(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    ctx.sync.save()
    assert not ctx.sync.pending
    niches(ctx)  # a read-only page view
    with session_scope(ctx.session_factory) as s:
        s.scalar(select(UserSetting).limit(1))
    assert not ctx.sync.pending
    add_niche(ctx, "Write")
    assert ctx.sync.pending
    ctx.engine.dispose()


def test_background_thread_saves_by_itself(tmp_path):
    fake = FakeGitHub()
    clock = Clock()
    settings = cloud_settings(tmp_path)
    sync = CloudSync(settings, transport=fake, clock=clock)
    cloud_sync._instance = sync
    ctx = bootstrap(settings)
    sync.stop_background()
    clock.now += 10_000
    sync.start_background(interval=0.05)
    import time
    for _ in range(100):
        if not sync.pending:
            break
        time.sleep(0.05)
    sync.stop_background()
    assert not sync.pending and "manifest.json" in fake.files()
    ctx.engine.dispose()


# --- restore points ----------------------------------------------------------------------------

def test_daily_restore_point_and_loading_it(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    add_niche(ctx, "Monday idea")
    ctx.sync.save()
    points = ctx.sync.restore_points()
    assert len(points) == 1 and points[0].branch.startswith("restore-")
    assert fake.refs[points[0].branch] == fake.refs["main"]
    add_niche(ctx, "Mistake")
    ctx.sync.save()
    assert fake.refs[points[0].branch] != fake.refs["main"]  # one restore point a day, from the day's first save

    ctx.engine.dispose()
    with ctx.sync.paused():
        ctx.sync.load_restore_point(points[0].branch)
    assert ctx.sync.pending
    engine = create_db_engine(ctx.settings.resolved_db_path)
    with session_scope(make_session_factory(engine)) as s:
        assert sorted(s.scalars(select(Niche.name))) == ["Monday idea"]
    engine.dispose()
    with pytest.raises(CloudSyncError):
        ctx.sync.load_restore_point("main")


def test_a_restart_keeps_the_restore_point_of_the_day(tmp_path):
    """Streamlit wipes the app's files when it restarts. The first save after a restart used to take the place of the
    restore point kept earlier that day, so the day's restore point no longer held the start of the day."""
    fake = FakeGitHub()
    ctx = start(tmp_path / "morning", fake)
    add_niche(ctx, "Morning idea")
    ctx.sync.save()
    branch = ctx.sync.restore_points()[0].branch
    morning = fake.refs[branch]
    ctx.engine.dispose()

    ctx = start(tmp_path / "after-restart", fake)  # a fresh container: the data comes from GitHub, the note is gone
    add_niche(ctx, "Evening change")
    assert ctx.sync.save()
    assert fake.refs["main"] != morning and fake.refs[branch] == morning  # the day's restore point is the morning's
    ctx.engine.dispose()

    fake.commits[morning]["date"] -= timedelta(days=7)  # the same restore point, kept a week ago
    ctx = start(tmp_path / "a-week-later", fake)
    add_niche(ctx, "Next week")
    assert ctx.sync.save()
    assert fake.refs[branch] == fake.refs["main"] != morning  # a week later, the day's first save keeps it again
    ctx.engine.dispose()


def test_git_blob_ids_match_git():
    assert git_blob_sha(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"
    assert git_blob_sha(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


# --- owner password from a secret -----------------------------------------------------------------

def test_password_secret_sets_the_owner_and_changing_it_resets(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    with session_scope(ctx.session_factory) as s:
        assert owner_auth.login(s, PASSWORD).ok
        assert owner_auth.issue_setup_code(s) is None  # no setup code is needed online
        owner_auth.set_password_locally(s, "changed-in-the-app-9")
    ctx.sync.save()
    ctx.engine.dispose()

    # Restart with the same secret: the password changed in the app is kept.
    ctx = start(tmp_path / "fresh", fake)
    with session_scope(ctx.session_factory) as s:
        assert owner_auth.login(s, "changed-in-the-app-9").ok
    ctx.sync.save()
    ctx.engine.dispose()

    # A new secret resets a forgotten password.
    ctx = start(tmp_path / "fresh2", fake, owner_password="brand-new-secret-77")
    with session_scope(ctx.session_factory) as s:
        assert owner_auth.login(s, "brand-new-secret-77").ok
        assert not owner_auth.login(s, "changed-in-the-app-9").ok
    ctx.engine.dispose()


def test_weak_password_secret_stops_start_with_a_plain_message(tmp_path):
    settings = Settings(environment="production", data_dir=tmp_path, owner_password="short")
    with pytest.raises(ConfigError, match="KDP_OWNER_PASSWORD") as err:
        bootstrap(settings)
    assert "short" not in str(err.value).replace("KDP_", "")


def test_password_secret_works_on_a_pc_too(tmp_path):
    settings = Settings(environment="test", data_dir=tmp_path, owner_password=PASSWORD)
    ctx = bootstrap(settings)
    assert ctx.sync is None
    with session_scope(ctx.session_factory) as s:
        assert owner_auth.login(s, PASSWORD).ok
    ctx.engine.dispose()


def test_saves_come_quickly_enough_for_a_phone():
    assert cloud_sync.SETTLE_SECONDS <= 15 and cloud_sync.MIN_GAP_SECONDS <= 30


def test_save_soon_skips_the_waits_but_not_after_an_error(tmp_path):
    fake = FakeGitHub()
    clock = Clock()
    settings = cloud_settings(tmp_path)
    sync = CloudSync(settings, transport=fake, clock=clock)
    cloud_sync._instance = sync
    ctx = bootstrap(settings)
    sync.stop_background()
    sync.save()
    add_niche(ctx, "Approved book")
    assert not sync.due()  # normally it waits for the changes to settle
    cloud_sync.save_soon()  # what an approval or a sign-out does
    clock.now += cloud_sync.URGENT_SECONDS
    assert sync.due() and sync.save_if_due() and not sync.pending

    add_niche(ctx, "Another")
    fake.fail_next["POST"] = 401  # a broken token: the retry wait still applies
    sync.save_soon()
    clock.now += cloud_sync.URGENT_SECONDS
    assert sync.due() and not sync.save_if_due()
    sync.save_soon()
    clock.now += cloud_sync.URGENT_SECONDS
    assert not sync.due()
    clock.now += cloud_sync.RETRY_SECONDS
    assert sync.due() and sync.save_if_due() and not sync.pending
    ctx.engine.dispose()


def test_save_soon_does_nothing_on_a_pc():
    cloud_sync.reset_sync()
    cloud_sync.save_soon()  # no online copy: no error, nothing to do


def test_sidebar_line_says_when_the_online_copy_was_saved(tmp_path):
    from datetime import timedelta

    from kdp_autopilot.ui.login import online_status_line

    cloud_sync.reset_sync()
    assert online_status_line() is None  # on a PC
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    ctx.sync.save()
    saved = ctx.sync.status().last_saved_at
    assert "saved just now" in online_status_line(now=saved)
    assert "saved 5 min ago" in online_status_line(now=saved + timedelta(minutes=5))
    add_niche(ctx, "Pending")
    assert "being saved online" in online_status_line()
    ctx.engine.dispose()


# --- GitHub rate limits, backoff and overlapping saves (v0.14.1) ---------------------------------

SECONDARY = "You have exceeded a secondary rate limit. Please wait a few minutes before you try again."


def synced(tmp_path, fake):
    """A loaded sync with a controllable clock, saved once so later saves start from a clean state."""
    clock = Clock()
    settings = cloud_settings(tmp_path)
    sync = CloudSync(settings, transport=fake, clock=clock)
    sync.github._pause = 0
    cloud_sync._instance = sync
    ctx = bootstrap(settings)
    sync.stop_background()
    sync.save()
    return ctx, sync, clock


def test_rate_limit_answers_are_recognised():
    wait = cloud_sync._rate_limit_wait
    assert wait(429, b"{}", {"retry-after": "120"}) == 120.0
    assert wait(429, b"{}", {}) == -1.0  # a rate limit without a time
    assert wait(403, json.dumps({"message": SECONDARY}).encode(), {}) == -1.0
    assert wait(403, b'{"message": "API rate limit exceeded"}', {"x-ratelimit-remaining": "0",
                                                                    "x-ratelimit-reset": "1300"}, now=1000) == 300.0
    assert wait(403, b'{"message": "Resource not accessible by personal access token"}', {}) is None
    assert wait(404, b"{}", {"retry-after": "5"}) is None
    assert wait(500, b"{}", {}) is None


def test_rate_limit_is_not_retried_at_once_and_honours_retry_after(tmp_path):
    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    add_niche(ctx, "Busy day")
    fake.answer_next["POST"] = (429, {"retry-after": "600"}, "Too many requests")
    before = len(fake.calls)
    clock.now += 1000
    assert sync.due() and not sync.save_if_due()
    assert [c for c in fake.calls[before:] if c[0] == "POST"] == [("POST", f"/repos/{REPO}/git/blobs")]  # one try
    status = sync.status()
    assert status.rate_limited and status.failures == 1 and status.next_try_at is not None
    assert "slow down" in status.last_error and "600 seconds" in status.last_error
    assert "token" not in status.last_error  # not mistaken for a missing permission
    sync.save_soon()  # an approval: still waits for GitHub
    clock.now += cloud_sync.RETRY_SECONDS  # the normal first wait (60 s) is not enough: GitHub asked 600
    assert not sync.due()
    clock.now += 600
    assert sync.due() and sync.save_if_due() and not sync.pending
    status = sync.status()
    assert not status.rate_limited and status.failures == 0 and status.last_error is None
    ctx.engine.dispose()


def test_failures_back_off_exponentially_up_to_an_hour(tmp_path):
    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    add_niche(ctx, "Waiting")
    clock.now += 1000
    waits = []
    for _ in range(8):
        fake.answer_next["POST"] = (403, {}, SECONDARY)
        start = clock.now
        assert sync.due() and not sync.save_if_due()
        while not sync.due():
            clock.now += 1
        waits.append(clock.now - start)
    assert waits == [60, 120, 240, 480, 960, 1920, 3600, 3600]
    assert sync.status().rate_limited
    assert sync.save_if_due() and sync.status().failures == 0
    ctx.engine.dispose()


def test_other_failures_back_off_too_and_report_plainly(tmp_path):
    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    add_niche(ctx, "Token expired")
    clock.now += 1000
    fake.fail_next["POST"] = 401
    assert not sync.save_if_due()
    status = sync.status()
    assert not status.rate_limited and "token" in status.last_error
    clock.now += cloud_sync.RETRY_SECONDS - 1
    assert not sync.due()
    clock.now += 1
    assert sync.save_if_due()
    ctx.engine.dispose()


def test_draft_only_changes_use_the_longer_gap(tmp_path):
    from kdp_autopilot.services import drafts

    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    with session_scope(ctx.session_factory) as s:
        drafts.save_draft(s, "chapter-edit:1", "Typing on a phone")
    assert sync.pending and not sync.pending_real
    clock.now += cloud_sync.MIN_GAP_SECONDS + cloud_sync.SETTLE_SECONDS
    assert not sync.due()  # a real change would be saved by now; a draft waits longer
    clock.now += cloud_sync.DRAFT_GAP_SECONDS - cloud_sync.MIN_GAP_SECONDS
    assert sync.due() and sync.save_if_due()

    # Typing for an hour (a draft change every 10 s) makes at most one save every DRAFT_GAP seconds.
    saves = 0
    for i in range(360):
        with session_scope(ctx.session_factory) as s:
            drafts.save_draft(s, "chapter-edit:1", f"Typing on a phone {i}")
        clock.now += 10
        saves += sync.save_if_due()
    assert saves <= 3600 / cloud_sync.DRAFT_GAP_SECONDS
    assert 60 <= cloud_sync.DRAFT_GAP_SECONDS <= 120

    # A real change (a niche) is saved on the short gap even while drafts are pending.
    clock.now += cloud_sync.DRAFT_GAP_SECONDS
    sync.save_if_due()
    with session_scope(ctx.session_factory) as s:
        drafts.save_draft(s, "chapter-edit:1", "More typing")
        s.add(Niche(name="Real work"))
    assert sync.pending_real
    clock.now += cloud_sync.MIN_GAP_SECONDS + cloud_sync.SETTLE_SECONDS
    assert sync.due()
    ctx.engine.dispose()


def test_discarding_a_draft_is_draft_only_too(tmp_path):
    from kdp_autopilot.services import drafts

    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    with session_scope(ctx.session_factory) as s:
        drafts.save_draft(s, "cb-plan:1", "Half a plan")
    clock.now += 1000
    assert sync.save_if_due()
    with session_scope(ctx.session_factory) as s:
        drafts.clear_draft(s, "cb-plan:1")
    assert sync.pending and not sync.pending_real
    ctx.engine.dispose()


def test_overlapping_saves_never_run_together_and_keep_later_changes(tmp_path):
    import threading

    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    add_niche(ctx, "Before the save")
    clock.now += 1000
    entered, release = threading.Event(), threading.Event()
    real_transport = sync.github._transport

    def slow(method, path, body, raw):
        if method == "POST" and path.endswith("/git/commits"):
            entered.set()
            release.wait(10)
        return real_transport(method, path, body, raw)

    sync.github._transport = slow
    worker = threading.Thread(target=sync.save_if_due)
    worker.start()
    assert entered.wait(10)
    commits_before = len([c for c in fake.calls if c[1].endswith("/git/commits")])
    assert not sync.save_if_due()  # a save is running: no second one queued behind it
    add_niche(ctx, "During the save")  # changed while the first save runs
    release.set()
    worker.join(10)
    # Only the running save made a commit (it is recorded once it is let through); none was added beside it.
    assert len([c for c in fake.calls if c[1].endswith("/git/commits")]) == commits_before + 1
    assert sync.pending  # the change made during the save is not marked saved
    clock.now += 1000
    assert sync.save_if_due() and not sync.pending
    ctx.engine.dispose()


def test_sidebar_explains_rate_limits_and_failures(tmp_path):
    from kdp_autopilot.ui.login import online_status_line

    fake = FakeGitHub()
    ctx, sync, clock = synced(tmp_path, fake)
    add_niche(ctx, "Pending")
    clock.now += 1000
    fake.answer_next["POST"] = (429, {"retry-after": "300"}, "slow down")
    sync.save_if_due()
    line = online_status_line()
    assert "slow down" in line and "Next try at" in line and "token" not in line
    clock.now += 300
    fake.fail_next["POST"] = 401
    sync.save_if_due()
    line = online_status_line()
    assert "not saved (2 tries)" in line and "Next try at" in line
    ctx.engine.dispose()


# --- restart and startup recovery (v0.14.1) -------------------------------------------------------

def niche_names(ctx) -> list[str]:
    with session_scope(ctx.session_factory) as s:
        return sorted(s.scalars(select(Niche.name)).all())


def test_restart_with_unsaved_change_uploads_it(tmp_path):
    """The app changed data, then stopped before saving (crash, out of memory) and restarts on the same disk."""
    fake = FakeGitHub()
    ctx = start(tmp_path / "disk", fake)
    ctx.sync.save()
    add_niche(ctx, "Unsaved before the crash")
    assert ctx.sync.pending
    ctx.engine.dispose()
    cloud_sync.reset_sync()  # the process dies: no save at exit

    ctx = start(tmp_path / "disk", fake)
    assert ctx.sync.status().start_result == "current"
    assert ctx.sync.pending  # without the fix this was False and the change waited for an unrelated one
    assert ctx.sync.save() is True
    ctx.engine.dispose()

    # A fresh server (the disk was wiped) loads the change from the online copy.
    ctx = start(tmp_path / "fresh", fake)
    assert ctx.sync.status().start_result == "loaded"
    assert niche_names(ctx) == ["Unsaved before the crash"]
    ctx.engine.dispose()


def test_restart_without_changes_sends_nothing(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path, fake)
    add_niche(ctx, "Saved")
    ctx.sync.save()
    ctx.engine.dispose()
    cloud_sync.reset_sync()

    ctx = start(tmp_path, fake)
    assert ctx.sync.status().start_result == "current" and ctx.sync.pending
    before = len(fake.calls)
    assert ctx.sync.save() is False  # the snapshot matches the online copy
    assert fake.calls[before:] == []  # not one request: compared locally before talking to GitHub
    assert not ctx.sync.pending
    ctx.engine.dispose()


def test_startup_rate_limit_stops_safely_and_a_reload_recovers(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "first", fake)
    add_niche(ctx, "Saved online")
    ctx.sync.save()
    head = fake.refs["main"]
    ctx.engine.dispose()

    cloud_sync.reset_sync()
    settings = cloud_settings(tmp_path / "second")
    sync = cloud_sync.get_sync(settings, transport=fake)
    sync.github._pause = 0
    fake.answer_next["GET"] = (429, {"retry-after": "60"}, "slow down")
    with pytest.raises(cloud_sync.GitHubRateLimited, match="slow down"):
        bootstrap(settings)
    assert not settings.resolved_db_path.exists()  # nothing opened, so nothing can be saved over the copy
    with pytest.raises(CloudSyncError, match="not loaded"):
        sync.save()
    assert fake.refs["main"] == head  # the online copy is unchanged

    ctx = bootstrap(settings)  # the reload: Streamlit does not keep a failed start, so it runs again
    assert ctx.sync is sync and ctx.sync.status().start_result == "loaded"
    assert niche_names(ctx) == ["Saved online"]
    ctx.engine.dispose()


def test_rate_limit_halfway_through_the_download_leaves_nothing_half_restored(tmp_path):
    fake = FakeGitHub()
    ctx = start(tmp_path / "first", fake)
    add_niche(ctx, "Saved online")
    (ctx.settings.resolved_data_dir / "files").mkdir(exist_ok=True)
    (ctx.settings.resolved_data_dir / "files" / "cover.png").write_bytes(b"\x89PNG generated cover")
    ctx.sync.save()
    head = fake.refs["main"]
    ctx.engine.dispose()

    cloud_sync.reset_sync()
    settings = cloud_settings(tmp_path / "second")
    sync = cloud_sync.get_sync(settings, transport=fake)
    real = sync.github._transport
    downloads = {"n": 0}

    def limited(method, path, body, raw):
        if method == "GET" and "/git/blobs/" in path:
            downloads["n"] += 1
            if downloads["n"] == 2:
                return 403, b'{"message": "You have exceeded a secondary rate limit."}', {}
        return real(method, path, body, raw)

    sync.github._transport = limited
    with pytest.raises(cloud_sync.GitHubRateLimited):
        bootstrap(settings)
    assert not settings.resolved_db_path.exists()
    assert not (settings.resolved_data_dir / "files").exists()
    assert fake.refs["main"] == head

    ctx = bootstrap(settings)
    assert niche_names(ctx) == ["Saved online"]
    assert (settings.resolved_data_dir / "files" / "cover.png").read_bytes() == b"\x89PNG generated cover"
    ctx.engine.dispose()
