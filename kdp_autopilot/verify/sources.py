"""Reading a source that was really opened: what the page is, whether it speaks about the statement, and what it is worth.

Nothing here touches the network (``services.source_check`` fetches) and nothing here decides that a page proves a statement.
The app can see that a page exists, whose it is, how old it is and which of its passages share words and figures with the
statement. Whether those passages support it or say the opposite takes a reader: Claude for a first look, the owner for the
word that counts. Text of a page is data from a stranger: it is only searched and quoted, never followed or shown as markup.
"""

from __future__ import annotations

import io
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urlsplit

from rapidfuzz import fuzz

from kdp_autopilot.bookcraft.checks.structure import key_stems
from kdp_autopilot.verify import risk as rk

YES, NO, UNSURE, READER = "YES", "NO", "UNSURE", "READER"  # READER: only somebody who reads it can say
STRONG, FAIR, UNKNOWN, WEAK = "STRONG", "FAIR", "UNKNOWN", "WEAK"
AUTHORITY_LABELS = {STRONG: "Strong", FAIR: "Fair", UNKNOWN: "Judge it yourself", WEAK: "Weak"}
MAX_TEXT = 400_000
MAX_PDF_PAGES = 60
KEEP_PASSAGES, PASSAGE_CHARS = 3, 700


@dataclass(frozen=True)
class Page:
    """The words of one web page or PDF."""

    title: str = ""
    site: str = ""
    published: str = ""  # YYYY-MM-DD or YYYY, as the page says
    updated: str = ""
    text: str = ""
    kind: str = "html"  # html / pdf / text

    @property
    def date(self) -> str:
        return self.updated or self.published


_SKIP = {"script", "style", "noscript", "template", "svg", "nav", "form", "button", "select", "iframe", "object"}
_BLOCK = {"p", "div", "li", "tr", "br", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "table", "ul", "ol", "dd", "dt", "blockquote", "td", "th", "main", "header", "footer"}
_DATE_META = {"article:published_time": "published", "datepublished": "published", "date": "published", "dc.date": "published", "dc.date.issued": "published", "dcterms.issued": "published",
              "citation_publication_date": "published", "citation_date": "published", "article:modified_time": "updated", "datemodified": "updated", "dcterms.modified": "updated",
              "last-modified": "updated", "dc.date.modified": "updated", "og:updated_time": "updated", "cdc:last_updated": "updated"}


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.size = 0
        self.skip: list[str] = []
        self.in_title = self.in_h1 = self.in_ld = False
        self.title, self.h1, self.meta, self.ld = "", "", {}, ""

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "script" and "ld+json" in a.get("type", ""):
            self.in_ld = True
        if tag in _SKIP:
            self.skip.append(tag)
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.in_h1 = True
        elif tag == "meta" and (name := (a.get("property") or a.get("name") or a.get("itemprop") or a.get("http-equiv") or "").lower()):
            self.meta.setdefault(name, a.get("content", "")[:500])
        elif tag == "time" and a.get("datetime"):
            self.meta.setdefault("time", a["datetime"][:40])
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_startendtag(self, tag, attrs):
        if tag not in _SKIP:
            self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        if tag in _SKIP and tag in self.skip:
            while self.skip and self.skip.pop() != tag:
                pass
            self.in_ld = False
        elif tag == "title":
            self.in_title = False
        elif tag == "h1":
            self.in_h1 = False
        if tag in _BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self.in_ld:
            self.ld += data[:20_000]
        if self.skip:
            return
        if self.in_title:
            self.title += data
            return
        if self.in_h1:
            self.h1 += data
        if self.size < MAX_TEXT:
            self.out.append(data)
            self.size += len(data)


_MONTHS = "january|february|march|april|may|june|july|august|september|october|november|december|jan|feb|mar|apr|jun|jul|aug|sept?|oct|nov|dec"
_SAID_UPDATED = re.compile(rf"\b(?:last (?:updated|reviewed|modified|revised)|(?:page )?(?:updated|reviewed|revised)|review date)\b(?: on)?\s*:?\s*((?:\d{{1,2}} )?(?:{_MONTHS})\.? (?:\d{{1,2}},? )?(?:19|20)\d\d|(?:19|20)\d\d-\d\d-\d\d)", re.I)


def _day(text: str) -> str:
    """A date a page gives, as YYYY-MM-DD, YYYY-MM or YYYY; "" when there is none."""
    text = " ".join((text or "").split())
    if m := re.match(r"((?:19|20)\d\d)[-/](\d{1,2})(?:[-/](\d{1,2}))?", text):
        return "-".join(x.zfill(2) for x in m.groups() if x)
    if m := re.search(rf"\b(?:(\d{{1,2}}) )?({_MONTHS})\.? (?:(\d{{1,2}}),? )?((?:19|20)\d\d)\b", text, re.I):
        month = [x[:3] for x in _MONTHS.split("|")[:12]].index(m.group(2).lower()[:3]) + 1
        day = m.group(1) or m.group(3)
        return f"{m.group(4)}-{month:02d}" + (f"-{int(day):02d}" if day else "")
    m = re.search(r"\b(?:19|20)\d\d\b", text)
    return m.group(0) if m else ""


def _from_ld(raw: str) -> dict[str, str]:
    found: dict[str, str] = {}

    def walk(node, depth=0):
        if depth > 6:
            return
        if isinstance(node, dict):
            for key, name in (("datePublished", "published"), ("dateModified", "updated")):
                if isinstance(node.get(key), str):
                    found.setdefault(name, _day(node[key]))
            for v in node.values():
                walk(v, depth + 1)
        elif isinstance(node, list):
            for v in node[:50]:
                walk(v, depth + 1)
    try:
        walk(json.loads(raw))
    except (ValueError, RecursionError):
        pass
    return found


def _tidy(text: str) -> str:
    lines = (" ".join(x.split()) for x in text.replace("\x00", "").split("\n"))
    return "\n".join(x for x in lines if x)[:MAX_TEXT]


def read(body: bytes, content_type: str = "") -> Page | None:
    """The words of a page, or None when it is not something the app can read (a picture, a program, a broken file)."""
    kind = (content_type or "").lower()
    if body[:5] == b"%PDF-" or "pdf" in kind:
        return _read_pdf(body)
    if kind and not re.search(r"html|xml|text/|json", kind):
        return None
    if b"\x00" in body[:2000]:
        return None
    m = re.search(rb"charset=[\"']?([\w-]+)", body[:3000]) or re.search(rb"charset=([\w-]+)", kind.encode())
    try:
        text = body.decode(m.group(1).decode() if m else "utf-8", "replace")
    except LookupError:
        text = body.decode("utf-8", "replace")
    if "<" not in text[:2000] and "html" not in kind:
        return Page(text=_tidy(text), kind="text")
    reader = _Reader()
    try:
        reader.feed(text)
        reader.close()
    except (AssertionError, ValueError):
        pass
    words = _tidy("".join(reader.out))
    dates = _from_ld(reader.ld)
    for name, what in _DATE_META.items():
        if reader.meta.get(name):
            dates.setdefault(what, _day(reader.meta[name]))
    if m := _SAID_UPDATED.search(words):
        dates.setdefault("updated", _day(m.group(1)))
    if not dates and reader.meta.get("time"):
        dates["published"] = _day(reader.meta["time"])
    title = " ".join((reader.meta.get("og:title") or reader.title or reader.h1).split())[:300]
    site = " ".join((reader.meta.get("og:site_name") or reader.meta.get("application-name") or reader.meta.get("author") or "").split())[:200]
    return Page(title, site, dates.get("published", ""), dates.get("updated", ""), words)


def _read_pdf(body: bytes) -> Page | None:
    from pypdf import PdfReader

    try:
        reader = PdfReader(io.BytesIO(body))
        if reader.is_encrypted and not reader.decrypt(""):
            return None
        parts, size = [], 0
        for page in reader.pages[:MAX_PDF_PAGES]:
            parts.append(page.extract_text() or "")
            size += len(parts[-1])
            if size > MAX_TEXT:
                break
        meta = reader.metadata or {}
        made = str(meta.get("/CreationDate") or "")
        when = f"{made[2:6]}-{made[6:8]}" if re.match(r"D:(?:19|20)\d{4}", made) else ""
        return Page(" ".join(str(meta.get("/Title") or "").split())[:300], " ".join(str(meta.get("/Author") or "").split())[:200], when, "", _tidy("\n".join(parts)), "pdf")
    except Exception:  # noqa: BLE001 - a stranger's file: whatever is wrong with it, it can't be read
        return None


# --- what the page says about the statement ------------------------------------------------------------------------------

@dataclass(frozen=True)
class Passage:
    text: str
    shared: int  # key words it shares with the statement
    figures: int  # figures of the statement that it holds


_NUM = re.compile(r"(?<![\w.])\d+(?:[.,]\d+)*")
_WORDS = {x: str(i) for i, x in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}


def figures(text: str) -> set[str]:
    low = text.lower()
    return {m.group(0).replace(",", "").rstrip(".") for m in _NUM.finditer(low)} | {n for word, n in _WORDS.items() if int(n) > 1 and re.search(rf"\b{word}\b", low)}


def passages(text: str, statement: str, most: int = KEEP_PASSAGES) -> list[Passage]:
    """The places of the page that share most with the statement, best first."""
    want, numbers = key_stems(statement), figures(statement)
    if not want:
        return []
    lines = [x for line in text.split("\n") for x in re.split(r"(?<=[.!?])\s+(?=[A-Z\"“(])", line) if x.strip()]
    marks = []
    for i, line in enumerate(lines):
        shared = len(want & key_stems(line))
        if shared:
            marks.append((shared, len(numbers & figures(line)), i))
    out, used = [], set()
    for shared, _, i in sorted(marks, key=lambda x: (-(x[0] + 1.5 * x[1]), x[2])):
        if i in used:
            continue
        around = range(max(0, i - 1), min(len(lines), i + 2))
        used |= set(around)
        words = " ".join(lines[n] for n in around)
        if len(words) > PASSAGE_CHARS:
            words = lines[i][:PASSAGE_CHARS]
        out.append(Passage(words, len(want & key_stems(words)), len(numbers & figures(words))))
        if len(out) == most:
            break
    return out


def relevant(statement: str, found: list[Passage]) -> bool:
    """Whether the page speaks about this at all: several of the statement's key words close together."""
    want = len(key_stems(statement))
    return bool(found) and max(p.shared for p in found) >= max(2, min(4, round(0.35 * want)))


def holds_quote(text: str, quote: str) -> bool:
    """Whether these words really stand on the page. A quotation that isn't there was made up, or belongs elsewhere."""
    def fold(x: str) -> str:
        return "".join(ch for ch in x.casefold() if ch.isalnum())
    parts = [fold(p) for p in re.split(r"\s*(?:\.\.\.|…|\[[^\]]*\])\s*", quote or "") if fold(p)]
    return bool(parts) and sum(map(len, parts)) >= 12 and all(p in fold(text) for p in parts)


# --- whose page it is, and what it is worth ----------------------------------------------------------------------------------

_PUBLIC = re.compile(r"(?:^|\.)(?:gov|mil|edu|int|museum)$|(?:^|\.)(?:gov|gob|gouv|govt|mil|edu|ac|nhs|police)\.[a-z]{2}$|(?:^|\.)(?:nhs\.uk|europa\.eu|gc\.ca|canada\.ca|admin\.ch|bund\.de|ghs\.gov\.gh)$")
_INSTITUTES = re.compile(r"(?:^|\.)(?:who\.int|un\.org|oecd\.org|worldbank\.org|iso\.org|ieee\.org|acm\.org|w3\.org|ietf\.org|doi\.org|cochrane(?:library)?\.(?:org|com)|nice\.org\.uk|bmj\.com|nejm\.org|"
                         r"thelancet\.com|jamanetwork\.com|nature\.com|science\.org|sciencedirect\.com|springer\.com|wiley\.com|tandfonline\.com|oup\.com|cambridge\.org|plos\.org|frontiersin\.org|jstor\.org|"
                         r"rhs\.org\.uk|kew\.org|bto\.org|redcross\.org|ifrc\.org|heart\.org|cancer\.org|diabetes\.org(?:\.uk)?|aap\.org|acog\.org|rcn\.org\.uk|icn\.ch|asha\.org|apa\.org|eatright\.org|"
                         r"mayoclinic\.org|clevelandclinic\.org|hopkinsmedicine\.org|msdmanuals\.com|merckmanuals\.com|medlineplus\.gov|nfpa\.org|iec\.ch|cfainstitute\.org|metmuseum\.org|britishmuseum\.org)$")
_REFERENCE = re.compile(r"(?:^|\.)(?:britannica\.com|wikipedia\.org|merriam-webster\.com|oed\.com|dictionary\.cambridge\.org|nationalgeographic\.com|smithsonianmag\.com|bbc\.(?:co\.uk|com)|reuters\.com|apnews\.com|"
                        r"nytimes\.com|theguardian\.com|scientificamerican\.com|investopedia\.com|khanacademy\.org)$")
_ANYBODY = re.compile(r"(?:^|\.)(?:reddit\.com|quora\.com|pinterest\.[a-z.]+|facebook\.com|instagram\.com|tiktok\.com|youtube\.com|youtu\.be|x\.com|twitter\.com|medium\.com|substack\.com|blogspot\.[a-z.]+|"
                      r"wordpress\.com|tumblr\.com|wikihow\.com|answers\.com|ehow\.com|scribd\.com|slideshare\.net|chatgpt\.com|openai\.com|claude\.ai|gemini\.google\.com|perplexity\.ai|character\.ai)$")
_MAKER = re.compile(r"(?:^|\.)(?:docs?|support|help|developer|manuals?)\.|/(?:docs?|manuals?|support|user-guide)(?:/|$)", re.I)


def host_of(url: str) -> str:
    if re.match(r"10\.\d{4,9}/", url or ""):
        return "doi.org"
    try:
        return (urlsplit(url or "").hostname or "").lower().removeprefix("www.")
    except ValueError:
        return ""


def authority(url: str, subject: str = rk.GENERAL, *, kind: str = "") -> tuple[str, str]:
    """(how much weight the source has for this subject, why). A site the app doesn't know is not rejected: the owner judges."""
    host = host_of(url)
    if not host:
        if kind in ("GUIDELINE", "JOURNAL_ARTICLE", "GOVERNMENT", "PROFESSIONAL_BODY"):
            return FAIR, "By what you entered it is an official or scholarly source. The app can't look at it."
        return UNKNOWN, "There is no web address, so the app can't tell whose it is."
    if _ANYBODY.search(host):
        return WEAK, f"Anybody can write on {host}. Look for the source behind it."
    if _PUBLIC.search(host) or _INSTITUTES.search(host):
        return STRONG, f"{host} belongs to a public body, a university, a scholarly publisher or a professional institution."
    if _REFERENCE.search(host):
        return FAIR, f"{host} is a known reference work or news organization." + (" Follow the sources it names." if "wikipedia" in host else "") + (
            " For a statement that can harm somebody, use an official or scholarly source." if subject != rk.GENERAL else "")
    if _MAKER.search(url):
        return FAIR, "It looks like a maker's own documentation: good for how its product works."
    return UNKNOWN, f"The app doesn't know {host}. Look at who runs it and whether they know this subject."


_ALIKE = re.compile(r"[^a-z0-9]+")
_FILLER = {"the", "of", "and", "for", "in", "on", "a", "an", "website", "web", "site", "page", "department", "ministry", "university", "organization", "organisation", "institute", "association", "society"}


def same_organisation(name: str, page: Page, url: str) -> str:
    """Whether the page belongs to the organization that was named: YES, NO or UNSURE."""
    name = " ".join((name or "").split())
    if not name:
        return UNSURE
    seen = f"{page.title} {page.site} {page.text[:3000]} {page.text[-2500:]}".lower()
    host = host_of(url)
    words = [w for w in _ALIKE.split(name.lower()) if w]
    initials = "".join(w[0] for w in words if w not in {"the", "of", "and", "for", "in", "on"})
    strong = [w for w in words if w not in _FILLER and len(w) > 2]
    if name.lower() in seen or (len(initials) >= 3 and re.search(rf"(?:^|[.-]){re.escape(initials)}(?:[.-]|$)", host)) or any(len(w) >= 3 and w in host.split(".") for w in words):
        return YES
    if strong and sum(w in seen or w in host for w in strong) >= max(1, round(0.6 * len(strong))):
        return YES
    return NO


def same_title(name: str, page: Page) -> str:
    """Whether the page has the title that was named."""
    name = " ".join((name or "").split())
    if not name:
        return UNSURE
    heads = [page.title, *(x for x in page.text.split("\n")[:40] if len(x) < 200)]
    best = max((max(fuzz.token_set_ratio(name.lower(), h.lower()), fuzz.partial_ratio(name.lower(), h.lower()) if len(h) >= len(name) else 0) for h in heads if h), default=0)
    return YES if best >= 78 else NO


_REPLACED = re.compile(r"\b(?:this|the) (?:page|guidance|guideline|document|publication|advice|version|article|standard|information)(?: \w+){0,3} (?:has been|is|was) (?:now )?(?:withdrawn|archived|superseded|replaced|retracted|"
                       r"out of date|outdated|no longer (?:current|valid|maintained|updated))\b|\bRETRACTED\b|\barchived (?:page|content)\b[^.]{0,40}\bno longer (?:updated|current)\b", re.I)
_YEARS = {rk.MEDICINE: 5, rk.HEALTH: 5, rk.NUTRITION: 5, rk.FOOD_SAFETY: 8, rk.CHILD_SAFETY: 5, rk.CHEMICALS: 10, rk.TECHNICAL: 8, rk.FINANCE: 2, rk.LEGAL: 2, rk.SAFETY: 8}
CURRENT, OLD, NO_DATE, REPLACED = "CURRENT", "OLD", "NO_DATE", "REPLACED"


def freshness(page_text: str, when: str, subject: str, today: date | None = None) -> tuple[str, str]:
    """(state, what it means). Only subjects that change have an age limit: the year a bridge was built doesn't go off."""
    if m := _REPLACED.search(page_text[:6000]):
        return REPLACED, f"The page itself says so: \u201c{' '.join(m.group(0).split())[:120]}\u201d. Look for the newer one."
    limit = _YEARS.get(subject)
    if not when:
        return NO_DATE, "The page gives no date." + (" Advice on this subject changes, so look for one that does." if limit else "")
    year = int(when[:4])
    age = (today or date.today()).year - year
    if limit and age > limit:
        return OLD, f"It is from {when}. Advice on {rk.SUBJECT_LABELS[subject].lower()} can change, so look for something newer than {limit} years."
    return CURRENT, f"It is from {when}."


# --- the seven questions ----------------------------------------------------------------------------------------------------------

@dataclass(frozen=True)
class Look:
    """One question about a source and its answer."""

    key: str
    question: str
    answer: str  # YES / NO / UNSURE / READER
    detail: str


@dataclass(frozen=True)
class Inspection:
    """What the app found when it opened a source for one statement."""

    looks: tuple[Look, ...]
    title: str = ""
    site: str = ""
    date: str = ""
    kind: str = "html"
    authority: str = UNKNOWN
    fresh: str = NO_DATE
    relevant: bool = False
    passages: tuple[str, ...] = field(default_factory=tuple)

    def answer(self, key: str) -> str:
        return next((x.answer for x in self.looks if x.key == key), UNSURE)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(data: dict) -> Inspection:
        return Inspection(tuple(Look(**x) for x in data.get("looks", ())), data.get("title", ""), data.get("site", ""), data.get("date", ""), data.get("kind", "html"), data.get("authority", UNKNOWN),
                          data.get("fresh", NO_DATE), bool(data.get("relevant")), tuple(data.get("passages", ())))


_GONE = re.compile(r"\b(?:page (?:not|can(?:no|')t be) found|404(?: error)?|page (?:does not|doesn't) exist|no longer available|we (?:can't|couldn't|could not) find)\b", re.I)


def looks_gone(page: Page) -> bool:
    """A page that answers and says that there is no such page."""
    return bool(_GONE.search(page.title)) or len(page.text) < 1500 and bool(_GONE.search(page.text[:600]))


def inspect(page: Page, statement: str, *, url: str, organisation: str = "", title: str = "", subject: str = rk.GENERAL, today: date | None = None) -> Inspection:
    """The seven questions about a source, as far as a program can answer them."""
    found = passages(page.text, statement)
    speaks = relevant(statement, found)
    numbers = figures(statement)
    there = numbers & set().union(*(figures(p.text) for p in found)) if found else set()
    level, why = authority(url, subject)
    fresh, age = freshness(page.text, page.date, subject, today)
    org, name = same_organisation(organisation, page, url), same_title(title, page)
    belongs = NO if NO in (org, name) else YES if YES in (org, name) else UNSURE
    said = [f"The page is titled \u201c{page.title[:140]}\u201d." if page.title else "The page has no title."]
    if organisation:
        said.append(f"It {'belongs to' if org == YES else 'does not name'} {organisation[:120]}.")
    if title and name == NO:
        said.append(f"The title that was named, \u201c{title[:140]}\u201d, is not on it.")
    figure = "" if not numbers else f" It holds the figure{'s' if len(there) > 1 else ''} {', '.join(sorted(there))} of the statement." if there else " None of the statement's figures is in these passages."
    return Inspection((
        Look("accessible", "Could the address be opened?", YES, f"The app opened it and read {len(page.text.split()):,} words."),
        Look("exists", "Is there such a page?", NO if looks_gone(page) else YES, "The site says that there is no such page." if looks_gone(page) else "Yes."),
        Look("organisation", "Is it the source that was named?", belongs, " ".join(said)),
        Look("relevant", "Does it speak about this?", YES if speaks else NO, ("It has a passage with the same key words." + figure) if speaks else "The app found no passage about it. It may use other words, or say it in a picture."),
        Look("supports", "Does it say the same?", READER, "The app can't tell. Read the passage, or let Claude compare it first."),
        Look("authority", "Is it a good source for this?", {STRONG: YES, FAIR: YES if subject == rk.GENERAL else UNSURE, UNKNOWN: UNSURE, WEAK: NO}[level], why),
        Look("current", "Is it up to date?", {CURRENT: YES, OLD: NO, REPLACED: NO, NO_DATE: UNSURE}[fresh], age)),
        page.title, page.site, page.date, page.kind, level, fresh, speaks, tuple(p.text for p in found) if speaks else ())
