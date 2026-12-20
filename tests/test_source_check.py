"""The optional source checker (schema v18): off by default, three separate outcomes, public https only, never
Amazon, never changes a source or a verdict. Every test uses a fake network; nothing is contacted."""

from __future__ import annotations

import json

import pytest
import sqlalchemy.exc
from sqlalchemy import func, select, text

from kdp_autopilot.db.models import ClaimReview, EvidenceSource, SourceCheck
from kdp_autopilot.db.session import session_scope
from kdp_autopilot.quality import claims as qc
from kdp_autopilot.services import claims as svc
from kdp_autopilot.services import evidence as ev
from kdp_autopilot.services import originality as og
from kdp_autopilot.services import source_check as sc
from tests.test_claims import MEDICAL, _version_with

PUBLIC = lambda host: ["93.184.216.34"]  # noqa: E731


class FakeNet:
    """Answers by URL prefix; records every request."""

    def __init__(self, answers: dict[str, object]):
        self.answers, self.calls = answers, []

    def __call__(self, method: str, url: str) -> sc.Response:
        self.calls.append((method, url))
        for prefix, answer in self.answers.items():
            if url.startswith(prefix):
                if isinstance(answer, Exception):
                    raise answer
                return answer(method) if callable(answer) else answer
        raise AssertionError(f"unexpected request {url}")


def handle(code: int) -> sc.Response:
    return sc.Response(200, json.dumps({"responseCode": code}).encode())


def crossref(title: str, year: int) -> sc.Response:
    return sc.Response(200, json.dumps({"message": {"title": [title], "issued": {"date-parts": [[year, 3]]}}}).encode())


@pytest.mark.parametrize("answer, outcome", [
    (sc.Response(200), sc.REACHABLE),
    (sc.Response(301), sc.REACHABLE),
    (sc.Response(404), sc.UNREACHABLE),
    (sc.Response(410), sc.UNREACHABLE),
    (sc.UnreachableHost("x"), sc.UNREACHABLE),
    (sc.Response(403), sc.UNVERIFIED),
    (sc.Response(429), sc.UNVERIFIED),
    (sc.Response(503), sc.UNVERIFIED),
    (TimeoutError("timed out"), sc.UNVERIFIED),
    (OSError("proxy refused"), sc.UNVERIFIED),
])
def test_url_outcomes_are_kept_separate(answer, outcome):
    result = sc.check_url("https://www.example.org/guide", FakeNet({"https://": answer}), PUBLIC)
    assert result.outcome == outcome
    if outcome == sc.REACHABLE:
        assert sc.NOT_PROOF in result.detail  # reachable never means the content supports a claim


def test_head_refused_falls_back_to_get():
    net = FakeNet({"https://": lambda m: sc.Response(405 if m == "HEAD" else 200)})
    assert sc.check_url("https://www.example.org/guide", net, PUBLIC).outcome == sc.REACHABLE
    assert [m for m, _ in net.calls] == ["HEAD", "GET"]


@pytest.mark.parametrize("url, resolved, reason", [
    ("http://www.example.org/guide", ["93.184.216.34"], "Only https"),
    ("https://www.amazon.com/dp/B000000000", ["93.184.216.34"], "Amazon"),
    ("https://kdp.amazon.com/en_US/help", ["93.184.216.34"], "Amazon"),
    ("https://amzn.to/abc", ["93.184.216.34"], "Amazon"),
    ("https://intranet.example.org/", ["10.0.0.5"], "private or local"),
    ("https://localhost/", ["127.0.0.1"], "private or local"),
    ("https://metadata.example/", ["169.254.169.254"], "private or local"),
    ("https://v6.example/", ["::1"], "private or local"),
    ("https://mapped.example/", ["::ffff:192.168.1.1"], "private or local"),
    ("https://mixed.example/", ["93.184.216.34", "10.1.1.1"], "private or local"),
    ("https://www.example.org:8443/", ["93.184.216.34"], "standard https port"),
])
def test_unsafe_addresses_are_never_contacted(url, resolved, reason):
    net = FakeNet({})
    result = sc.check_url(url, net, lambda host: resolved)
    assert result.outcome == sc.UNVERIFIED and reason in result.detail and net.calls == []


def test_a_registered_doi_shows_the_registry_title_for_comparison_only():
    net = FakeNet({"https://doi.org/api/handles/": handle(1),
                   "https://api.crossref.org/works/": crossref("Pressure ulcer prevention in adults", 2019)})
    result = sc.check_doi("10.1000/xyz123", net, "Hand hygiene in hospitals", PUBLIC)
    assert result.outcome == sc.REACHABLE and result.registry_title == "Pressure ulcer prevention in adults"
    assert result.registry_year == "2019" and "differs from the title you entered" in result.detail
    assert sc.NOT_PROOF in result.detail
    same = sc.check_doi("10.1000/xyz123", net, "Pressure ulcer prevention in adults", PUBLIC)
    assert "differs" not in same.detail


def test_doi_outcomes():
    missing = sc.check_doi("10.1000/none", FakeNet({"https://doi.org/": sc.Response(404)}), None, PUBLIC)
    assert missing.outcome == sc.UNREACHABLE
    unknown = sc.check_doi("10.1000/none", FakeNet({"https://doi.org/": handle(100)}), None, PUBLIC)
    assert unknown.outcome == sc.UNREACHABLE
    down = sc.check_doi("10.1000/x", FakeNet({"https://doi.org/": sc.Response(503)}), None, PUBLIC)
    assert down.outcome == sc.UNVERIFIED
    no_crossref = sc.check_doi("10.1000/x", FakeNet({"https://doi.org/": handle(1),
                                                     "https://api.crossref.org/": sc.Response(404)}), None, PUBLIC)
    assert no_crossref.outcome == sc.REACHABLE and no_crossref.registry_title is None


def _source(session, locator="https://www.example.org/guide", title="Clinical skills handbook"):
    return ev.add_source(session, author_org="Royal College of Nursing", title=title, published="2024",
                         locator=locator, source_type="PROFESSIONAL_BODY")


def test_checks_are_off_by_default_and_recorded_when_run(session_factory):
    with session_scope(session_factory) as s:
        source = _source(s)
        with pytest.raises(sc.SourceCheckError, match="off"):
            sc.run_check(s, source.id, fetch=FakeNet({}), resolve=PUBLIC)
        sc.set_enabled(s, True)
        sc.run_check(s, source.id, fetch=FakeNet({"https://": sc.Response(404)}), resolve=PUBLIC)
        row = sc.run_check(s, source.id, fetch=FakeNet({"https://": sc.Response(200)}), resolve=PUBLIC)
        assert sc.latest_checks(s)[source.id].id == row.id and row.outcome == sc.REACHABLE
        assert sc.summary(s) == {sc.REACHABLE: 1, sc.UNREACHABLE: 0, sc.UNVERIFIED: 0, "NOT_CHECKED": 0}
        assert s.scalar(select(func.count()).select_from(SourceCheck)) == 2
        nolink = ev.add_source(s, author_org="Someone", title="A book", published="2020", source_type="BOOK")
        with pytest.raises(sc.SourceCheckError, match="no URL or DOI"):
            sc.run_check(s, nolink.id, fetch=FakeNet({}), resolve=PUBLIC)


def test_a_check_never_changes_a_source_or_verifies_a_claim(session_factory):
    pid, vid = _version_with(session_factory, MEDICAL)
    with session_scope(session_factory) as s:
        sc.set_enabled(s, True)
        source = _source(s, locator="10.1000/xyz123")
        before = (source.author_org, source.title, source.published, source.locator, source.last_checked_on)
        ev.attach(s, vid, qc.claim_key(MEDICAL), source.id, checked=False)
        net = FakeNet({"https://doi.org/": handle(1),
                       "https://api.crossref.org/": crossref("Something else entirely", 1999)})
        sc.run_check(s, source.id, fetch=net, resolve=PUBLIC)
        s.expire_all()
        source = s.get(EvidenceSource, source.id)
        assert (source.author_org, source.title, source.published, source.locator, source.last_checked_on) == before
        assert s.scalar(select(func.count()).select_from(ClaimReview)) == 0
        status = next(st for st in svc.claims_for_version(s, og.get_version(s, vid)) if st.claim.text == MEDICAL)
        assert status.verdict is None


def test_source_check_rows_are_append_only(session_factory):
    with session_scope(session_factory) as s:
        sc.set_enabled(s, True)
        sc.run_check(s, _source(s).id, fetch=FakeNet({"https://": sc.Response(200)}), resolve=PUBLIC)
    for sql in ("UPDATE source_checks SET outcome = 'UNREACHABLE'", "DELETE FROM source_checks"):
        with pytest.raises(sqlalchemy.exc.DatabaseError):
            with session_scope(session_factory) as s:
                s.execute(text(sql))


@pytest.mark.parametrize("target, refused", [
    ("https://10.0.0.5/admin", True),
    ("http://www.example.org/", True),
    ("https://www.amazon.com/", True),
    ("https://www.example.org/moved", False),
])
def test_every_redirect_is_checked_again(target, refused):
    import urllib.error
    import urllib.request
    handler = sc.SafeRedirects(lambda host: ["10.0.0.5"] if host[0].isdigit() else ["93.184.216.34"])
    request = urllib.request.Request("https://www.example.org/")
    if refused:
        with pytest.raises(urllib.error.HTTPError) as exc:
            handler.redirect_request(request, None, 302, "Found", {}, target)
        assert exc.value.code == 599
    else:
        assert handler.redirect_request(request, None, 302, "Found", {}, target).full_url == target
    assert sc.SafeRedirects.max_redirections == sc.MAX_REDIRECTS
    # A refused redirect is reported as not verified, never as reachable.
    assert sc.check_url("https://www.example.org/", FakeNet({"https://": sc.Response(599)}), PUBLIC).outcome \
        == sc.UNVERIFIED
