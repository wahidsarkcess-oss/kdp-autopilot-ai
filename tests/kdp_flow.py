"""Shared helpers for Phase 6 tests: drive a synthetic book to READY_FOR_APPROVAL."""

from __future__ import annotations

from kdp_autopilot.db.models import Project
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.domain.enums import AIDisclosure, RightsBasis
from kdp_autopilot.listing.model import RIGHTS_CHECKLIST, ai_checklist
from kdp_autopilot.services import book_factory as bf
from kdp_autopilot.services import listing as lst
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import owner_auth as auth
from kdp_autopilot.services import quality as qc
from tests.book_data import seed_scored_niche
from tests.test_production_services import DESIGN, build, design_id, locked_version

PASSWORD = "correct horse battery staple"


def new_project(factory) -> str:
    niche_id = seed_scored_niche(factory)
    with session_scope(factory) as s:
        return bf.create_project(s, niche_id).id


def declare(factory, pid) -> int:
    with session_scope(factory) as s:
        return qc.record_declaration(s, pid, rights_basis=RightsBasis.OWN_ORIGINAL, ai_text=AIDisclosure.AI_GENERATED,
                                     ai_images=AIDisclosure.NONE, ai_translation=AIDisclosure.NONE).id


def good_listing(factory, root, pid, **changes):
    with session_scope(factory) as s:
        data = lst.draft_for(s, pid, root).listing
        ctx = lst.context_for(s, lst.approved_version(s, pid), root)
        ticks = {k: True for k, _ in ai_checklist(ctx.ai_text, ctx.ai_images, ctx.ai_translation)}
    update = {"author": DESIGN.author, "rights_checklist": {k: True for k, _ in RIGHTS_CHECKLIST},
              "ai_checklist": ticks, "description_confirmed": True, "kindle_price": 4.99, "paperback_price": 12.99,
              "sell_kindle": True, "sell_paperback": True,
              "categories": ["Nonfiction > Gardening > Ponds"], "keywords": ["backyard pond care", "garden pond guide"]}
    update.update(changes)
    return data.model_copy(update=update)


def save_listing(factory, root, pid, data=None) -> int:
    data = data or good_listing(factory, root, pid)
    with session_scope(factory) as s:
        return lst.save_listing(s, root, pid, data).id


def review(factory, root, vid) -> None:
    with session_scope(factory) as s:
        report = og.latest_report(s, vid) or og.run_review(s, vid)
        if report.reviewed_at is None:
            og.mark_reviewed(s, report.id, note="Read every check.")
        quality = qc.run_review(s, vid, files_root=root)
        qc.mark_reviewed(s, quality.id, confirmed=True, note="Checked by me.")


def ready_book(factory, root) -> dict:
    pid = new_project(factory)
    vid = locked_version(factory, pid)
    did = design_id(factory, pid)
    bid = build(factory, root, vid, did, copyright_holder=DESIGN.author)
    decl = declare(factory, pid)
    listing = save_listing(factory, root, pid)
    review(factory, root, vid)
    return {"project": pid, "version": vid, "design": did, "build": bid, "declaration": decl, "listing": listing}


def status(factory, pid):
    with session_scope(factory) as s:
        return s.get(Project, pid).status


def owner_token(factory) -> str:
    with session_scope(factory) as s:
        if not auth.owner_exists(s):
            auth.set_password_locally(s, PASSWORD)
        result = auth.login(s, PASSWORD)
    assert result.ok, result.message
    return result.token


def fresh(factory, token) -> None:
    with session_scope(factory) as s:
        assert auth.confirm_password(s, token, PASSWORD).ok
