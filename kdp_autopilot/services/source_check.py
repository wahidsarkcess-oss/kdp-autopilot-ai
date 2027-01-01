"""Optional, transparent checks of a library source's https address or DOI record (schema v18).

Off by default: the owner switches online checks on in the Reference library, and each check runs only when they
press the button for one source. Outcomes are reported separately and never combined:

* **REACHABLE**: the https address answered, or the DOI is registered. It does **not** show that the page or paper
  says what the manuscript says, and it never verifies a claim or changes a source.
* **UNREACHABLE**: the address does not exist (unknown host, 404, 410) or the DOI is not registered.
* **UNVERIFIED**: the check could not tell (refused by the site, timed out, server error, blocked by the network,
  not an https address, or a private address the app will not contact).

For a registered DOI the app also asks Crossref for the record's title and year and shows them beside what the
owner entered, so a DOI that points to a different work stands out. They are never copied into the source.

Safety: https only; every host (and every redirect) must resolve to a public address; Amazon hosts are refused
(the app never scrapes Amazon); at most five redirects; responses are size-capped; a generic User-Agent carries
nothing about the owner.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass

from rapidfuzz import fuzz
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from kdp_autopilot.db.models import EvidenceSource, SourceCheck, UserSetting
from kdp_autopilot.services.audit import record_audit
from kdp_autopilot.services.evidence import _DOI, get_source

OWNER = "owner"
REACHABLE, UNREACHABLE, UNVERIFIED = "REACHABLE", "UNREACHABLE", "UNVERIFIED"
OUTCOME_LABELS = {REACHABLE: "Reachable", UNREACHABLE: "Unreachable", UNVERIFIED: "Not verified"}
SETTING_KEY = "sources.online_checks"
USER_AGENT = "KDP-Autopilot-source-check/0.39 (link check)"
TIMEOUT = 10.0
MAX_BYTES = 1_000_000
MAX_PAGE_BYTES = 4_000_000  # of a page that is opened to be read (v0.39)
MAX_REDIRECTS = 5
NOT_PROOF = "This does not show that the source supports any claim: open it and check."
_BLOCKED_HOSTS = ("amazon.", "amzn.")


class SourceCheckError(ValueError):
    """Shown to the owner as is."""


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes = b""
    content_type: str = ""
    url: str = ""  # where it ended after redirects


class UnreachableHost(Exception):
    """The host name does not resolve."""


Fetcher = Callable[[str, str], Response]  # (method, url) -> response; raises UnreachableHost or OSError
Resolver = Callable[[str], list[str]]  # host -> IP addresses


def _resolve(host: str) -> list[str]:
    try:
        return sorted({info[4][0] for info in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)})
    except socket.gaierror as exc:
        raise UnreachableHost(host) from exc


def unsafe_reason(url: str, resolve: Resolver | None = None) -> str | None:
    """Why the app will not contact this address (None when it may). Raises UnreachableHost for an unknown host."""
    resolve = resolve or _resolve
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        return "Only https addresses are checked."
    if parts.username or parts.password or "@" in parts.netloc:
        return "Addresses with a user name in them are not opened."
    host = parts.hostname.lower()
    if any(b in host for b in _BLOCKED_HOSTS):
        return "Amazon addresses are never contacted."
    if parts.port not in (None, 443):
        return "Only the standard https port is checked."
    for address in resolve(host):
        if not _public(address):
            return "The address is private or local; the app does not contact it."
    return None


def _public(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_global and not ip.is_multicast


class CheckedConnection(http.client.HTTPSConnection):
    """Looks at the address it really reached before it sends anything: a host name that pointed to a public address when it
    was checked can point to a private one a moment later."""

    def connect(self) -> None:
        super().connect()
        if self._tunnel_host is None and not _public(self.sock.getpeername()[0]):
            self.close()
            raise OSError("the address is private")


class CheckedHTTPS(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(CheckedConnection, req, context=self._context)


class SafeRedirects(urllib.request.HTTPRedirectHandler):
    """Follows at most MAX_REDIRECTS redirects, re-checking every new address (https, public, not Amazon)."""

    max_redirections = MAX_REDIRECTS

    def __init__(self, resolve: Resolver | None = None):
        super().__init__()
        self.resolve = resolve

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802 (urllib API)
        try:
            reason = unsafe_reason(newurl, self.resolve)
        except UnreachableHost:
            reason = "the new host does not exist"
        if reason:
            raise urllib.error.HTTPError(newurl, 599, f"Redirect refused: {reason}", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urllib_fetcher(resolve: Resolver | None = None, *, max_bytes: int = MAX_BYTES) -> Fetcher:
    opener = urllib.request.build_opener(CheckedHTTPS(), SafeRedirects(resolve))

    def fetch(method: str, url: str) -> Response:
        request = urllib.request.Request(url, method=method, headers={"User-Agent": USER_AGENT,
                                                                       "Accept": "*/*"})
        try:
            with opener.open(request, timeout=TIMEOUT) as response:  # noqa: S310 (https checked above)
                body = response.read(max_bytes) if method == "GET" else b""
                return Response(response.status, body, response.headers.get("Content-Type", ""), response.geturl())
        except urllib.error.HTTPError as exc:
            return Response(exc.code)
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, socket.gaierror):
                raise UnreachableHost(url) from exc
            raise OSError(str(exc.reason)) from exc

    return fetch


@dataclass(frozen=True)
class Outcome:
    target_kind: str
    target: str
    outcome: str
    http_status: int | None
    detail: str
    registry_title: str | None = None
    registry_year: str | None = None


def check_url(url: str, fetch: Fetcher, resolve: Resolver | None = None) -> Outcome:
    try:
        reason = unsafe_reason(url, resolve)
    except UnreachableHost:
        return Outcome("URL", url, UNREACHABLE, None, "The host name does not exist.")
    if reason:
        return Outcome("URL", url, UNVERIFIED, None, reason)
    try:
        response = fetch("HEAD", url)
        if response.status in (400, 403, 405, 501):  # some servers refuse HEAD but answer GET
            response = fetch("GET", url)
    except UnreachableHost:
        return Outcome("URL", url, UNREACHABLE, None, "The host name does not exist.")
    except (OSError, TimeoutError) as exc:
        return Outcome("URL", url, UNVERIFIED, None, f"No answer ({str(exc)[:120] or 'connection failed'}).")
    status = response.status
    if 200 <= status < 400:
        return Outcome("URL", url, REACHABLE, status, f"The address answered (HTTP {status}). {NOT_PROOF}")
    if status in (404, 410):
        return Outcome("URL", url, UNREACHABLE, status, f"The page does not exist (HTTP {status}).")
    if status == 599:
        return Outcome("URL", url, UNVERIFIED, None, "A redirect went to an address the app will not contact.")
    if status in (401, 403, 429):
        return Outcome("URL", url, UNVERIFIED, status, f"The site refused an automated check (HTTP {status}). Open "
                                                       "it yourself.")
    return Outcome("URL", url, UNVERIFIED, status, f"The site answered with an error (HTTP {status}).")


def open_page(url: str, fetch: Fetcher, resolve: Resolver | None = None) -> tuple[Outcome, Response | None]:
    """Open an address to read it: (what happened, the page). The page is None unless the site really gave one."""
    target = f"https://doi.org/{urllib.parse.quote(url, safe='/().;:-_')}" if _DOI.match(url) else url
    try:
        reason = unsafe_reason(target, resolve)
    except (UnreachableHost, ValueError):
        return Outcome("URL", url, UNREACHABLE, None, "There is no such web address."), None
    if reason:
        return Outcome("URL", url, UNVERIFIED, None, reason), None
    try:
        response = fetch("GET", target)
    except UnreachableHost:
        return Outcome("URL", url, UNREACHABLE, None, "There is no such web address."), None
    except (OSError, TimeoutError, http.client.HTTPException) as exc:
        return Outcome("URL", url, UNVERIFIED, None, f"No answer ({str(exc)[:120] or 'connection failed'})."), None
    status = response.status
    if 200 <= status < 300 and response.body:
        return Outcome("URL", url, REACHABLE, status, "The app opened it."), response
    if status in (404, 410):
        return Outcome("URL", url, UNREACHABLE, status, f"The page does not exist (HTTP {status})."), None
    if status == 599:
        return Outcome("URL", url, UNVERIFIED, None, "It sends visitors on to an address the app will not contact."), None
    if status in (401, 403, 429):
        return Outcome("URL", url, UNVERIFIED, status, f"The site doesn't let the app in (HTTP {status}). Open it yourself."), None
    return Outcome("URL", url, UNVERIFIED, status, f"The site gave no page (HTTP {status})."), None


def check_doi(doi: str, fetch: Fetcher, entered_title: str | None = None, resolve: Resolver | None = None) -> Outcome:
    quoted = urllib.parse.quote(doi, safe="/")
    handle = check_url(f"https://doi.org/api/handles/{quoted}", fetch, resolve)
    if handle.outcome == UNREACHABLE and handle.http_status == 404:
        return Outcome("DOI", doi, UNREACHABLE, 404, "The DOI is not registered (doi.org has no record of it).")
    if handle.outcome != REACHABLE:
        return Outcome("DOI", doi, UNVERIFIED, handle.http_status, "doi.org could not be checked: " + handle.detail)
    try:
        record = fetch("GET", f"https://doi.org/api/handles/{quoted}")
        code = json.loads(record.body.decode("utf-8") or "{}").get("responseCode")
    except (OSError, ValueError, UnreachableHost):
        code = None
    if code == 100:
        return Outcome("DOI", doi, UNREACHABLE, record.status, "The DOI is not registered (doi.org has no record).")
    if code != 1:
        return Outcome("DOI", doi, UNVERIFIED, None, "doi.org gave an answer the app could not read.")
    title = year = None
    note = "No Crossref record (the DOI may belong to another registry), so there is no title to compare."
    try:
        meta = fetch("GET", f"https://api.crossref.org/works/{quoted}")
        if meta.status == 200:
            message = json.loads(meta.body.decode("utf-8")).get("message", {})
            title = " ".join((message.get("title") or [""])[0].split())[:500] or None
            parts = (message.get("issued") or {}).get("date-parts") or [[None]]
            year = str(parts[0][0]) if parts and parts[0] and parts[0][0] else None
            note = f"Crossref lists it as: {title or 'no title'} ({year or 'no year'})."
            if title and entered_title and fuzz.token_set_ratio(title.lower(), entered_title.lower()) < 80:
                note += " That differs from the title you entered: check that the DOI is the right one."
    except (OSError, ValueError, UnreachableHost):
        note = "Crossref could not be checked, so there is no title to compare."
    return Outcome("DOI", doi, REACHABLE, 200, f"The DOI is registered. {note} {NOT_PROOF}", title, year)


def enabled(session: Session) -> bool:
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETTING_KEY))
    return row is not None and row.value == "1"


def set_enabled(session: Session, on: bool, *, actor: str = OWNER) -> None:
    row = session.scalar(select(UserSetting).where(UserSetting.key == SETTING_KEY))
    if row is None:
        session.add(UserSetting(key=SETTING_KEY, value="1" if on else "0"))
    else:
        row.value = "1" if on else "0"
    session.flush()
    record_audit(session, "source_checks_enabled" if on else "source_checks_disabled", actor=actor,
                 entity_type="setting", entity_id=SETTING_KEY)


def run_check(session: Session, source_id: int, *, fetch: Fetcher | None = None, resolve: Resolver | None = None,
              actor: str = OWNER) -> SourceCheck:
    """Check one source's DOI (or https address) now, at the owner's request, and record the outcome."""
    if not enabled(session):
        raise SourceCheckError("Online source checks are off. Switch them on in the Reference library first.")
    source = get_source(session, source_id)
    if not source.locator:
        raise SourceCheckError("This source has no URL or DOI to check.")
    resolve = resolve or _resolve
    fetch = fetch or urllib_fetcher(resolve)
    if _DOI.match(source.locator):
        result = check_doi(source.locator, fetch, source.title, resolve)
    else:
        result = check_url(source.locator, fetch, resolve)
    row = SourceCheck(source_id=source.id, target_kind=result.target_kind, target=result.target[:1000],
                      outcome=result.outcome, http_status=result.http_status, detail=result.detail[:2000],
                      registry_title=result.registry_title, registry_year=result.registry_year, checked_by=actor)
    session.add(row)
    session.flush()
    record_audit(session, "source_checked", actor=actor, entity_type="evidence_source", entity_id=str(source.id),
                 details={"kind": result.target_kind, "outcome": result.outcome, "status": result.http_status})
    return row


def latest_checks(session: Session) -> dict[int, SourceCheck]:
    newest = select(func.max(SourceCheck.id)).group_by(SourceCheck.source_id)
    return {r.source_id: r for r in session.scalars(select(SourceCheck).where(SourceCheck.id.in_(newest)))}


def summary(session: Session) -> dict[str, int]:
    """Counts of the newest outcome per library source; never-checked sources count as not verified."""
    checks = latest_checks(session)
    counts = {REACHABLE: 0, UNREACHABLE: 0, UNVERIFIED: 0, "NOT_CHECKED": 0}
    for source in session.scalars(select(EvidenceSource).where(EvidenceSource.retired.is_(False))):
        row = checks.get(source.id)
        counts[row.outcome if row else "NOT_CHECKED"] += 1
    return counts
