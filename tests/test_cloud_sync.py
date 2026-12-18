"""Cloud mode: saving the data to a private GitHub repository and loading it back (fake GitHub, no network)."""

from __future__ import annotations

import json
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
