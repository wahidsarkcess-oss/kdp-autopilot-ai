"""Listing metadata validation (spec sections 11 and 17).

Every check returns PASS, WARNING, FAIL or NOT_EVALUABLE; a check that cannot
run is NOT_EVALUABLE, never PASS. Checks belong to one of two groups that feed
the quality gate: METADATA (title, author, keywords, categories, reading age,
formats, prices and the two checklists) and DESCRIPTION. These are rule-based
screens. They do not replace KDP's own review and do not predict sales.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, dataclass
from html.parser import HTMLParser

from kdp_autopilot.domain.enums import (
    BookType,
    CheckStatus,
    KindleRoyaltyPlan,
    ListingCheckGroup,
    RightsBasis,
)
from kdp_autopilot.factory.guards import find_boilerplate, find_placeholders, normalize_title
from kdp_autopilot.listing.model import RIGHTS_CHECKLIST, ListingContext, ListingData, ai_checklist
from kdp_autopilot.listing.rules import (
    ListingRules,
    isbn13_valid,
    kindle_royalty,
    minimum_paperback_price,
    paperback_royalty,
)
from kdp_autopilot.quality.originality import worst
from kdp_autopilot.quality.reference_lists import check_first_note
from kdp_autopilot.quality.text import normalize, word_tokens

CHILDRENS_TYPES = {BookType.CHILDRENS_STORY, BookType.ACTIVITY_BOOK}
STOPWORDS = frozenset(
    "a an and are as at be by for from has have how in into is it its of on or that the this to with your you "
    "what when where which who why will can all any each more most our their them they these those than then "
    "about after before over under up out so if not no do does did was were been being also just very".split())

PROMO = re.compile(r"\b(best[- ]?sell(?:er|ers|ing)|#\s?1|number one|top[- ]rated|free|on sale|sale|discount|bonus|"
                   r"new release|kindle unlimited|limited time|cheap|bargain|award[- ]winning)\b", re.I)
GUARANTEE = re.compile(r"\b(guarantee[ds]?|guaranteed results?|will (?:rank|sell|make you)|risk[- ]free|"
                       r"money[- ]back|instant(?:ly)? results?|100% (?:proven|effective|success)|cures?|"
                       r"miracle|get rich|overnight success)\b", re.I)
REVIEW_REQUEST = re.compile(r"\b(leave a (?:\d[- ])?(?:star )?review|(?:5|five)[- ]star|rate (?:this|the) book|"
                            r"buy now|click here|order now|scroll up|add to cart|grab your copy)\b", re.I)
CONTACT = re.compile(r"https?://|www\.|\b[\w.+-]+@[\w-]+\.[\w.]+\b|\+?\d[\d\s().-]{8,}\d")
STORE_TERMS = re.compile(r"\b(amazon|kindle|kdp|audible|ebook|e-book|paperback|hardcover)\b", re.I)
CLAIMED_COUNT = re.compile(r"\b(\d{1,4})\s+(chapters?|pages?)\b", re.I)


@dataclass(frozen=True)
class ListingCheck:
    group: ListingCheckGroup
    key: str
    name: str
    status: CheckStatus
    detail: str
    evidence: tuple[str, ...] = ()

    @property
    def blocks_approval(self) -> bool:
        return self.status in (CheckStatus.FAIL, CheckStatus.NOT_EVALUABLE)

    def to_dict(self) -> dict:
        data = asdict(self)
        data.update(group=self.group.value, status=self.status.value, evidence=list(self.evidence),
                    blocks_approval=self.blocks_approval)
        return data


def check_from_dict(data: dict) -> ListingCheck:
    return ListingCheck(ListingCheckGroup(data["group"]), data["key"], data["name"], CheckStatus(data["status"]),
                        data["detail"], tuple(data.get("evidence", ())))


def _m(key, name, status, detail, evidence=()):
    return ListingCheck(ListingCheckGroup.METADATA, key, name, status, detail, tuple(evidence))


def _d(key, name, status, detail, evidence=()):
    return ListingCheck(ListingCheckGroup.DESCRIPTION, key, name, status, detail, tuple(evidence))


def _result(maker, key, name, fails, warns, pass_detail, fail_detail="Fix before approval.",
            warn_detail="Needs your look."):
    if fails:
        return maker(key, name, CheckStatus.FAIL, fail_detail, fails + warns)
    if warns:
        return maker(key, name, CheckStatus.WARNING, warn_detail, warns)
    return maker(key, name, CheckStatus.PASS, pass_detail)


def content_words(text: str) -> list[str]:
    return [w for w in word_tokens(text) if len(w) > 2 and w not in STOPWORDS and not w.isdigit()]


def _stem(word: str) -> str:
    for suffix in ("ies", "es", "s", "ing", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            return word[: -len(suffix)]
    return word


def names_in(text: str, names) -> list[str]:
    """Names (of two or more words, or one word of 5+ letters) that appear in the text as whole words."""
    low = normalize(text)
    out = []
    for name in names:
        n = normalize(name or "").strip()
        if not n or (len(n.split()) < 2 and len(n) < 5):
            continue
        if re.search(r"(?<![\w])" + re.escape(n) + r"(?![\w])", low):
            out.append(name)
    return out


def _competitor_titles_in(text: str, titles) -> list[str]:
    low = normalize_title(text)
    out = []
    for title in titles:
        t = normalize_title(title or "")
        if len(t.split()) >= 2 and len(t) >= 8 and t in low:
            out.append(title)
    return out


# --- HTML -------------------------------------------------------------------------------------

class _Tags(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags: list[str] = []
        self.attrs: list[str] = []
        self.text: list[str] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag.lower())
        if attrs:
            self.attrs.append(tag.lower())

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_data(self, data):
        self.text.append(data)


def description_text(description: str) -> str:
    """The description with HTML tags removed (what readers see)."""
    parser = _Tags()
    parser.feed(description or "")
    parser.close()
    return " ".join(" ".join(parser.text).split())


def description_tags(description: str) -> tuple[list[str], list[str]]:
    parser = _Tags()
    parser.feed(description or "")
    parser.close()
    return parser.tags, parser.attrs


# --- metadata checks ----------------------------------------------------------------------------

def check_title_match(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Title and subtitle match the approved manuscript"
    fails = []
    if data.title != " ".join((ctx.version_title or "").split()):
        fails.append(f"Listing title '{data.title}' differs from the manuscript title '{ctx.version_title}'")
    if (data.subtitle or None) != (" ".join((ctx.version_subtitle or "").split()) or None):
        fails.append(f"Listing subtitle '{data.subtitle or ''}' differs from the manuscript subtitle "
                     f"'{ctx.version_subtitle or ''}'")
    length = len(data.title) + len(data.subtitle or "")
    if length > rules.title_subtitle_max_chars:
        fails.append(f"Title and subtitle are {length} characters (limit in your rules: "
                     f"{rules.title_subtitle_max_chars})")
    note = check_first_note(data.title, data.subtitle)
    return _result(_m, "title_match", name, fails, [note] if note else [],
                   "Same title and subtitle as the approved manuscript.",
                   "The title on KDP must match the book and its cover.")


def check_author(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Author or pen name"
    if not data.author:
        return _m("author", name, CheckStatus.FAIL, "Enter the author or pen name exactly as it appears on the cover.")
    fails, warns = [], []
    for other in ctx.competitor_authors:
        if normalize(other) == normalize(data.author):
            fails.append(f"'{data.author}' is the name of a competitor author in your research")
    if PROMO.search(data.author) or CONTACT.search(data.author) or STORE_TERMS.search(data.author):
        fails.append("The author name contains promotional words, a web address or a store name")
    if ctx.cover_author is None:
        warns.append("No cover design yet, so the author name could not be compared with the cover")
    elif normalize(ctx.cover_author).strip() != normalize(data.author).strip():
        fails.append(f"The cover shows '{ctx.cover_author}', but the listing says '{data.author}'")
    return _result(_m, "author", name, fails, warns, f"'{data.author}', the same as on the cover.")


def check_keywords(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Keywords"
    kws = data.keywords
    if not kws:
        return _m("keywords", name, CheckStatus.WARNING,
                  f"No keywords. KDP allows up to {rules.keyword_slots}; relevant ones help readers find the book.")
    fails, warns = [], []
    if len(kws) > rules.keyword_slots:
        fails.append(f"{len(kws)} keywords; KDP allows {rules.keyword_slots} (your rules)")
    seen = Counter(normalize(k) for k in kws)
    dupes = [k for k, n in seen.items() if n > 1]
    if dupes:
        warns.append("Repeated keywords: " + ", ".join(dupes))
    book_stems = {_stem(w) for w in content_words(" ".join([ctx.book_text, data.title, data.subtitle or "",
                                                           ctx.niche_name or "", " ".join(ctx.chapter_titles)]))}
    for kw in kws:
        if len(kw) > rules.keyword_max_chars:
            fails.append(f"'{kw[:60]}' is {len(kw)} characters (limit {rules.keyword_max_chars})")
        if m := PROMO.search(kw):
            fails.append(f"'{kw}' uses promotional wording ('{m.group(0)}')")
        if m := STORE_TERMS.search(kw):
            fails.append(f"'{kw}' names a store or format ('{m.group(0)}'), which KDP does not allow in keywords")
        if GUARANTEE.search(kw):
            fails.append(f"'{kw}' makes a claim")
        for author in names_in(kw, ctx.competitor_authors):
            fails.append(f"'{kw}' names the competitor author '{author}'")
        for title in _competitor_titles_in(kw, ctx.competitor_titles):
            fails.append(f"'{kw}' contains the competitor title '{title}'")
        for mark in names_in(kw, ctx.trademarks) + [t for t in ctx.trademarks
                                                     if len(t) < 5 and normalize(t) in word_tokens(kw)]:
            fails.append(f"'{kw}' contains the trademark '{mark}'")
        words_ = content_words(kw)
        if words_ and not any(_stem(w) in book_stems for w in words_):
            warns.append(f"'{kw}' does not appear in the book, its title or its niche; check that it is relevant")
    return _result(_m, "keywords", name, fails, warns, f"{len(kws)} keyword(s), all relevant and within KDP's rules.")


def check_categories(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Categories"
    cats = data.categories
    if not cats:
        return _m("categories", name, CheckStatus.FAIL, "Pick at least one category (you choose them on KDP's "
                                                        "category picker; record your choices here).")
    fails = []
    if len(cats) > rules.max_categories:
        fails.append(f"{len(cats)} categories; KDP allows {rules.max_categories} (your rules)")
    counts = Counter(normalize(c) for c in cats)
    if any(n > 1 for n in counts.values()):
        fails.append("A category is listed twice")
    for c in cats:
        if PROMO.search(c) or CONTACT.search(c):
            fails.append(f"'{c}' is not a category name")
    return _result(_m, "categories", name, fails, [],
                   f"{len(cats)} categor{'y' if len(cats) == 1 else 'ies'}. This app cannot see KDP's category list; "
                   "check each one exists on KDP's picker.")


def check_reading_age(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Reading age"
    lo, hi = data.reading_age_min, data.reading_age_max
    childrens = ctx.book_type in CHILDRENS_TYPES
    if lo is None and hi is None:
        if childrens:
            return _m("reading_age", name, CheckStatus.FAIL, "Children's and activity books need a reading age.")
        return _m("reading_age", name, CheckStatus.PASS, "Not set (optional for this type of book).")
    fails, warns = [], []
    if lo is None or hi is None:
        fails.append("Enter both the youngest and the oldest reading age")
    else:
        if lo > hi:
            fails.append(f"The reading age {lo}-{hi} is reversed")
        if lo < rules.reading_age_min or hi > rules.reading_age_max:
            fails.append(f"KDP's reading age runs from {rules.reading_age_min} to {rules.reading_age_max} "
                         "(your rules)")
        nums = [int(n) for n in re.findall(r"\d+", ctx.age_range or "")]
        if nums and (lo != min(nums) or hi != max(nums)):
            warns.append(f"The manuscript says ages {ctx.age_range}, the listing says {lo}-{hi}")
    return _result(_m, "reading_age", name, fails, warns, f"Ages {lo}-{hi}.")


def check_market(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Marketplace and language"
    fails = []
    if data.marketplace.lower() != rules.marketplace.lower():
        fails.append(f"Marketplace '{data.marketplace}': this build only works out prices and checks for "
                     f"{rules.marketplace}")
    if data.language.lower() != rules.language.lower():
        fails.append(f"Language '{data.language}': this build's text checks only work for {rules.language}")
    return _result(_m, "market", name, fails, [], f"{rules.marketplace}, {rules.language}.")


def check_formats(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Paperback and Kindle specifications"
    if not (data.sell_kindle or data.sell_paperback):
        return _m("formats", name, CheckStatus.FAIL, "Choose at least one format: Kindle eBook or paperback.")
    b = ctx.build
    if b is None:
        return _m("formats", name, CheckStatus.NOT_EVALUABLE,
                  "No production build for this manuscript version. Build the files in Cover Studio first.")
    fails = []
    if not b.matches_version:
        fails.append("The production build does not match this manuscript version")
    if not b.files_ok:
        fails.append("Production files are missing or changed since they were built; build them again")
    if data.sell_paperback and not (b.has_interior and b.has_cover_pdf):
        fails.append("The build has no paperback interior PDF or cover PDF")
    if data.sell_kindle and not (b.has_epub and b.has_kindle_cover):
        fails.append("The build has no EPUB or Kindle cover")
    specs = []
    if data.sell_paperback:
        specs.append(f"Paperback: {b.trim_key} in, {b.paper.value.replace('_', ' ').lower()}, "
                     f"{'bleed' if b.bleed else 'no bleed'}, {b.page_count} pages, spine {b.spine_width_in:.3f} in")
    if data.sell_kindle:
        specs.append(f"Kindle: EPUB of {b.epub_size_bytes / 1024 / 1024:.2f} MB")
    return _result(_m, "formats", name, fails, [], " ".join(s + "." for s in specs))


def check_prices(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "List prices"
    fails, warns, notes = [], [], []
    b = ctx.build
    if data.sell_kindle:
        p = data.kindle_price
        if p is None:
            fails.append("Enter the Kindle eBook price")
        else:
            if not rules.kindle_min_price <= p <= rules.kindle_max_price:
                fails.append(f"Kindle price ${p:.2f} is outside ${rules.kindle_min_price:.2f}-"
                             f"${rules.kindle_max_price:.2f} (your rules)")
            plan_70 = data.kindle_royalty_plan == KindleRoyaltyPlan.SEVENTY
            if plan_70 and not rules.kindle_70_min_price <= p <= rules.kindle_70_max_price:
                fails.append(f"The 70% royalty plan needs a price from ${rules.kindle_70_min_price:.2f} to "
                             f"${rules.kindle_70_max_price:.2f}; choose 35% or change the price")
            if b is not None:
                notes.append(f"Kindle royalty about ${kindle_royalty(rules, p, plan_70, b.epub_size_bytes):.2f} "
                             "per sale (estimate)")
    if data.sell_paperback:
        p = data.paperback_price
        if p is None:
            fails.append("Enter the paperback price")
        elif b is None:
            warns.append("No production build, so the printing cost and minimum price are unknown")
        else:
            minimum = minimum_paperback_price(rules, b.paper, b.page_count, b.trim_key)
            if p < minimum:
                fails.append(f"Paperback price ${p:.2f} is below the minimum ${minimum:.2f} for "
                             f"{b.page_count} pages (printing cost would exceed the royalty)")
            if p > rules.paperback_max_price:
                fails.append(f"Paperback price ${p:.2f} is above ${rules.paperback_max_price:.2f} (your rules)")
            notes.append(f"Paperback royalty about "
                         f"${paperback_royalty(rules, p, b.paper, b.page_count, b.trim_key):.2f} per sale (estimate)")
        if data.paperback_isbn and not isbn13_valid(data.paperback_isbn):
            fails.append(f"'{data.paperback_isbn}' is not a valid ISBN-13 (leave it empty to use KDP's free ISBN)")
    if data.sell_kindle and data.sell_paperback and data.kindle_price and data.paperback_price \
            and data.kindle_price >= data.paperback_price:
        warns.append("The eBook costs as much as the paperback or more")
    detail = ("; ".join(notes) + ". " if notes else "") + "Estimates only; no sales are predicted."
    return _result(_m, "prices", name, fails, warns, detail, warn_detail=detail)


def check_rights_checklist(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Rights declaration checklist"
    if not ctx.has_declaration or ctx.rights_basis == RightsBasis.NOT_CONFIRMED:
        return _m("rights_checklist", name, CheckStatus.NOT_EVALUABLE,
                  "Record your rights and AI declaration in Quality Control first.")
    missing = [label for key, label in RIGHTS_CHECKLIST if not data.rights_checklist.get(key)]
    if missing:
        return _m("rights_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("rights_checklist", name, CheckStatus.PASS, "You ticked every rights item.")


def check_ai_checklist(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "AI disclosure checklist"
    if not ctx.has_declaration:
        return _m("ai_checklist", name, CheckStatus.NOT_EVALUABLE,
                  "Record your rights and AI declaration in Quality Control first.")
    items = ai_checklist(ctx.ai_text, ctx.ai_images, ctx.ai_translation)
    missing = [label for key, label in items if not data.ai_checklist.get(key)]
    if missing:
        return _m("ai_checklist", name, CheckStatus.NOT_EVALUABLE,
                  f"Tick every item yourself ({len(missing)} left).", missing)
    return _m("ai_checklist", name, CheckStatus.PASS,
              "You confirmed the AI answers you will give on KDP: " + " ".join(label for _, label in items))


# --- description checks -------------------------------------------------------------------------

def check_description_rules(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Description: KDP rules"
    if not data.description.strip():
        return _d("description_rules", name, CheckStatus.FAIL, "Write a book description.")
    fails, warns = [], []
    text = description_text(data.description)
    if len(data.description) > rules.description_max_chars:
        fails.append(f"{len(data.description):,} characters including tags (limit "
                     f"{rules.description_max_chars:,}, your rules)")
    if len(text) < rules.description_min_chars:
        warns.append(f"Only {len(text)} characters; a short description tells readers little")
    tags, with_attrs = description_tags(data.description)
    bad = sorted({t for t in tags if t not in rules.allowed_html_tags})
    if bad:
        fails.append("HTML tags KDP does not accept: " + ", ".join(f"<{t}>" for t in bad))
    if with_attrs:
        fails.append("HTML attributes (style, links) are not accepted")
    for found in find_placeholders(data.description)[:3]:
        fails.append(f"Placeholder text: {found}")
    for found in find_boilerplate(data.description)[:3]:
        fails.append(f"AI assistant remark: {found}")
    if m := PROMO.search(text):
        fails.append(f"Promotional or time-limited wording: '{m.group(0)}'")
    if m := GUARANTEE.search(text):
        fails.append(f"A guarantee or claim of results, ranking or sales: '{m.group(0)}'")
    if m := REVIEW_REQUEST.search(text):
        fails.append(f"A review request or sales call: '{m.group(0)}'")
    if CONTACT.search(text):
        fails.append("A web address, email address or phone number")
    for author in names_in(text, ctx.competitor_authors):
        if normalize(author) != normalize(data.author):
            fails.append(f"Names the competitor author '{author}'")
    for title in _competitor_titles_in(text, ctx.competitor_titles):
        fails.append(f"Names the competitor title '{title}'")
    for mark in names_in(text, ctx.trademarks):
        warns.append(f"Mentions the trademark '{mark}'; make sure that is allowed")
    return _result(_d, "description_rules", name, fails, warns, f"{len(text):,} characters, within KDP's rules.")


def check_description_accuracy(data: ListingData, ctx: ListingContext, rules: ListingRules) -> ListingCheck:
    name = "Description: matches the book"
    text = description_text(data.description)
    if not text:
        return _d("description_accuracy", name, CheckStatus.FAIL, "Write a book description.")
    fails, warns = [], []
    chapters = len(ctx.chapter_titles)
    for number, unit in CLAIMED_COUNT.findall(text):
        n = int(number)
        if unit.lower().startswith("chapter") and n != chapters:
            fails.append(f"Says {n} chapters; the book has {chapters}")
        if unit.lower().startswith("page"):
            if ctx.build is None:
                warns.append(f"Says {n} pages; no production build to compare with")
            elif n > ctx.build.page_count:
                fails.append(f"Says {n} pages; the paperback has {ctx.build.page_count}")
    desc_words = {_stem(w) for w in content_words(text) if len(w) > 4}
    book_words = {_stem(w) for w in content_words(" ".join([ctx.book_text, " ".join(ctx.chapter_titles),
                                                            data.title, data.subtitle or ""]))}
    if desc_words:
        share = len(desc_words & book_words) / len(desc_words)
        if share < 0.5:
            missing = sorted(desc_words - book_words)[:8]
            warns.append(f"Only {share:.0%} of the description's main words appear in the book; check it describes "
                         "this book (not found: " + ", ".join(missing) + ")")
    if fails:
        return _d("description_accuracy", name, CheckStatus.FAIL, "The description says something the book does "
                                                                  "not match.", fails + warns)
    if not data.description_confirmed:
        return _d("description_accuracy", name, CheckStatus.NOT_EVALUABLE,
                  "Confirm that you read the description and it describes this book accurately.", warns)
    if warns:
        return _d("description_accuracy", name, CheckStatus.WARNING, "You confirmed it; one point to look at.",
                  warns)
    return _d("description_accuracy", name, CheckStatus.PASS,
              "You confirmed it is accurate, and its claims match the book.")


METADATA_CHECKS = (check_title_match, check_author, check_keywords, check_categories, check_reading_age,
                   check_market, check_formats, check_prices, check_rights_checklist, check_ai_checklist)
DESCRIPTION_CHECKS = (check_description_rules, check_description_accuracy)


def validate_listing(data: ListingData, ctx: ListingContext, rules: ListingRules) -> list[ListingCheck]:
    return [check(data, ctx, rules) for check in METADATA_CHECKS + DESCRIPTION_CHECKS]


def group_status(checks, group: ListingCheckGroup) -> CheckStatus:
    return worst(c.status for c in checks if c.group == group)


def overall_status(checks) -> CheckStatus:
    return worst(c.status for c in checks)
