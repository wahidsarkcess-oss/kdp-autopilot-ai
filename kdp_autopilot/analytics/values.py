"""Reading numbers, money, dates, marketplaces and identifiers from report cells.

Every reader returns ``None`` for a blank cell (or a placeholder such as "-" or
"N/A") and raises ``ValueError`` for text it cannot read with certainty, so a
mistake is shown to the owner instead of silently becoming zero.
"""

from __future__ import annotations

import calendar
import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

MICROS = 1_000_000
_BLANKS = {"", "-", "--", "—", "n/a", "na", "null", "none", "nan"}
_SYMBOLS = re.compile(r"[$€£¥₹]|R\$|A\$|C\$|US\$|USD|EUR|GBP|CAD|AUD|JPY|INR|BRL|MXN|PLN|SEK", re.I)
_THOUSANDS = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")
_PLAIN = re.compile(r"^\d+(\.\d+)?$|^\.\d+$")

# Marketplaces KDP reports, with the currency each pays in.
MARKETPLACE_CURRENCY: dict[str, str] = {
    "amazon.com": "USD",
    "amazon.co.uk": "GBP",
    "amazon.de": "EUR",
    "amazon.fr": "EUR",
    "amazon.es": "EUR",
    "amazon.it": "EUR",
    "amazon.nl": "EUR",
    "amazon.com.be": "EUR",
    "amazon.ie": "EUR",
    "amazon.ca": "CAD",
    "amazon.com.au": "AUD",
    "amazon.co.jp": "JPY",
    "amazon.in": "INR",
    "amazon.com.br": "BRL",
    "amazon.com.mx": "MXN",
    "amazon.pl": "PLN",
    "amazon.se": "SEK",
}
CURRENCIES = frozenset(MARKETPLACE_CURRENCY.values())
PRIMARY_MARKETPLACE = "amazon.com"
PRIMARY_CURRENCY = "USD"


def is_blank(value: object) -> bool:
    return value is None or str(value).strip().lower() in _BLANKS


def parse_decimal(value: object) -> Decimal | None:
    """A number written the way a US report writes it: '1,234.50', '$3.99', '(1.20)', '-1.20'."""
    if is_blank(value):
        return None
    if isinstance(value, (int, Decimal)):
        return Decimal(value)
    if isinstance(value, float):
        return Decimal(repr(value))
    text = str(value).strip().replace(" ", "").replace(" ", "")
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.startswith("-"):
        negative, text = (not negative), text[1:]
    elif text.startswith("+"):
        text = text[1:]
    text = _SYMBOLS.sub("", text)
    if text.startswith("-"):  # "$-1.20"
        negative, text = (not negative), text[1:]
    if _THOUSANDS.match(text):
        text = text.replace(",", "")
    elif not _PLAIN.match(text):
        raise ValueError(f"'{value}' is not a number this app can read (use digits with a dot for decimals)")
    try:
        number = Decimal(text)
    except InvalidOperation:
        raise ValueError(f"'{value}' is not a number") from None
    return -number if negative else number


def parse_int(value: object, *, allow_negative: bool = False) -> int | None:
    number = parse_decimal(value)
    if number is None:
        return None
    if number != number.to_integral_value():
        raise ValueError(f"'{value}' should be a whole number")
    if number < 0 and not allow_negative:
        raise ValueError(f"'{value}' cannot be negative")
    return int(number)


def to_micros(amount: Decimal | None) -> int | None:
    if amount is None:
        return None
    return int((amount * MICROS).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def parse_money_micros(value: object, *, allow_negative: bool = True) -> int | None:
    amount = parse_decimal(value)
    if amount is not None and amount < 0 and not allow_negative:
        raise ValueError(f"'{value}' cannot be negative")
    return to_micros(amount)


def micros_to_decimal(micros: int | None) -> Decimal | None:
    if micros is None:
        return None
    return Decimal(micros) / MICROS


def format_money(micros: int | None, currency: str | None = PRIMARY_CURRENCY, *, unknown: str = "unknown") -> str:
    if micros is None:
        return unknown
    amount = (Decimal(micros) / MICROS).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
    sign = "-" if amount < 0 else ""
    text = f"{abs(amount):,.2f}"
    if currency == "USD":
        return f"{sign}${text}"
    return f"{sign}{text} {currency or '(no currency)'}"


# --- dates ------------------------------------------------------------------------------------

_MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
_MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})


def month_start(day: date) -> date:
    return day.replace(day=1)


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def parse_period(value: object, *, today: date | None = None) -> tuple[date, date, str] | None:
    """Read a report date as (start, end, 'DAY' | 'MONTH').

    Accepted: 2026-11-14, 2026-11-14T00:00:00, 11/14/2026 (US order, as on
    Amazon.com reports), 2026-11, 2026/11, Nov 2026, November 2026, Nov-2026.
    A date after ``today`` is refused.
    """
    if is_blank(value):
        return None
    if isinstance(value, datetime):
        value = value.date()
    if isinstance(value, date):
        day = value
        result = (day, day, "DAY")
    else:
        text = str(value).strip()
        result = None
        match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?",
                             text)
        if match:
            day = _date(int(match[1]), int(match[2]), int(match[3]), value)
            result = (day, day, "DAY")
        elif match := re.fullmatch(r"(\d{1,2})/(\d{1,2})/(\d{4})", text):
            day = _date(int(match[3]), int(match[1]), int(match[2]), value)
            result = (day, day, "DAY")
        elif match := re.fullmatch(r"(\d{4})[-/](\d{1,2})", text):
            start = _date(int(match[1]), int(match[2]), 1, value)
            result = (start, month_end(start), "MONTH")
        elif match := re.fullmatch(r"([A-Za-z]+)[\s\-.,]+(\d{4})", text):
            month = _MONTHS.get(match[1].lower().rstrip("."))
            if month is None:
                raise ValueError(f"'{value}' is not a month this app can read")
            start = date(int(match[2]), month, 1)
            result = (start, month_end(start), "MONTH")
        if result is None:
            raise ValueError(f"'{value}' is not a date this app can read (use 2026-11-14 or 2026-11)")
    today = today or date.today()
    if result[0] > today:
        raise ValueError(f"'{value}' is in the future")
    if result[0].year < 2000:
        raise ValueError(f"'{value}' is too far in the past")
    return result


def _date(year: int, month: int, day: int, original: object) -> date:
    try:
        return date(year, month, day)
    except ValueError:
        raise ValueError(f"'{original}' is not a real date") from None


# --- marketplaces, currencies, identifiers ------------------------------------------------------

def normalize_marketplace(value: object) -> str | None:
    if is_blank(value):
        return None
    text = str(value).strip().lower()
    text = re.sub(r"^https?://", "", text).removeprefix("www.").rstrip("/")
    if text in {"us", "usa", "united states", "amazon us", "amazon.com (us)"}:
        return PRIMARY_MARKETPLACE
    if not re.fullmatch(r"amazon\.[a-z.]{2,10}", text):
        raise ValueError(f"'{value}' is not an Amazon marketplace (for example Amazon.com)")
    return text


def normalize_currency(value: object) -> str | None:
    if is_blank(value):
        return None
    text = str(value).strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", text):
        raise ValueError(f"'{value}' is not a three-letter currency code")
    return text


def currency_for(marketplace: str | None) -> str | None:
    return MARKETPLACE_CURRENCY.get(marketplace or "")


def normalize_identifier(value: object) -> str | None:
    """An ASIN or ISBN in one spelling: upper case, no spaces or hyphens."""
    if is_blank(value):
        return None
    text = re.sub(r"[\s\-]", "", str(value)).upper()
    if text.endswith(".0") and text[:-2].isdigit():  # a spreadsheet turned an ISBN into a number
        text = text[:-2]
    if not re.fullmatch(r"[A-Z0-9]{10}|\d{13}", text):
        raise ValueError(f"'{value}' is not an ASIN (10 letters and digits) or ISBN")
    return text
