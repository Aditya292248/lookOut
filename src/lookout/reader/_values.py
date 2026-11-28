"""Parsing of individual schema.org values: money, currency, GTINs, URLs, enumerations."""

import re
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from lookout.reader._nodes import Json, type_name
from lookout.reader.models import MAX_MINOR, Availability, Condition

# ISO 4217 minor units that are not 2. Everything else uses cents-like hundredths.
_ZERO_DECIMAL = frozenset(
    [
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "ISK",
        "JPY",
        "KMF",
        "KRW",
        "PYG",
        "RWF",
        "UGX",
        "UYI",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    ]
)
_THREE_DECIMAL = frozenset(["BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"])

_PLAIN = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_THOUSANDS = re.compile(r"[0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?")
_CURRENCY = re.compile(r"[A-Z]{3}")

_AVAILABILITY: dict[str, Availability] = {
    "instock": "in_stock",
    "onlineonly": "in_stock",
    "limitedavailability": "in_stock",
    "outofstock": "out_of_stock",
    "soldout": "out_of_stock",
    "discontinued": "out_of_stock",
    "preorder": "preorder",
    "presale": "preorder",
    "backorder": "preorder",
    "madetoorder": "preorder",
    # InStoreOnly and Reserved say nothing about buying it shipped: unknown.
}

_CONDITION: dict[str, Condition] = {
    "newcondition": "new",
    "refurbishedcondition": "refurbished",
    "usedcondition": "used",
    # DamagedCondition does not say whether it works, so it stays unknown.
}

_TRACKING_PARAMS = frozenset({"gclid", "fbclid", "msclkid", "dclid", "yclid", "_ga", "mc_eid"})


class PriceError(ValueError):
    pass


def currency_code(value: Json) -> str | None:
    if not isinstance(value, str):
        return None
    code = value.strip().upper()
    return code if _CURRENCY.fullmatch(code) else None


def minor_exponent(currency: str) -> int:
    if currency in _ZERO_DECIMAL:
        return 0
    if currency in _THREE_DECIMAL:
        return 3
    return 2


def to_minor(value: Json, currency: str) -> int:
    """A schema.org price as an integer in the currency's minor unit, without floats.

    Accepts JSON numbers (already Decimal), "1299.99" and "1,299.99". A leading "$" is
    tolerated for USD, because microdata text often carries it. Anything with more
    precision than the minor unit, a negative sign or another format is rejected.
    """
    if isinstance(value, bool) or not isinstance(value, int | Decimal | str):
        raise PriceError(f"not a number: {value!r}")
    if isinstance(value, str):
        text = value.strip()
        if currency == "USD":
            text = text.removeprefix("$").strip()
        if _THOUSANDS.fullmatch(text):
            text = text.replace(",", "")
        if not _PLAIN.fullmatch(text):
            raise PriceError(f"not a plain decimal: {value!r}")
        amount = Decimal(text)
    else:
        amount = Decimal(value)
    try:
        scaled = amount.scaleb(minor_exponent(currency))
        if not scaled.is_finite() or scaled < 0 or scaled != scaled.to_integral_value():
            raise PriceError(f"not a whole number of minor units: {value!r}")
    except InvalidOperation as exc:
        raise PriceError(f"not a number: {value!r}") from exc
    minor = int(scaled)
    if minor > MAX_MINOR:
        raise PriceError(f"out of range: {value!r}")
    return minor


def gtin(value: str) -> str | None:
    """Digits of a valid GTIN-8/12/13/14, or None if the length or check digit is wrong.

    Spaces and hyphens are allowed as separators. Zero-padding to 14 digits is left to the
    identity check (docs/pricing.md section 3.2).
    """
    text = re.sub(r"[\s-]", "", value)
    if not text.isascii() or not text.isdigit() or len(text) not in (8, 12, 13, 14):
        return None
    digits = [int(c) for c in text]
    body = reversed(digits[:-1])
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(body))
    return text if (10 - total % 10) % 10 == digits[-1] else None


def gtin14(value: str) -> str | None:
    """A GTIN of any length from 8 to 14 digits, zero-padded to 14, if its check digit is
    right. Used for the caller's selector, which may have lost its leading zeros."""
    text = re.sub(r"[\s-]", "", value)
    if not text.isascii() or not text.isdigit() or not 8 <= len(text) <= 14:
        return None
    return gtin(text.zfill(14))


def availability(value: str) -> Availability | None:
    return _AVAILABILITY.get(type_name(value).lower())


def condition(value: str) -> Condition | None:
    return _CONDITION.get(type_name(value).lower())


def normalize_url(url: str, base: str | None = None) -> str | None:
    """Compare-ready URL: absolute, lower-case scheme and host, no default port, no
    fragment, no trailing slash, tracking parameters dropped and the rest sorted."""
    try:
        parts = urlsplit(urljoin(base, url.strip()) if base else url.strip())
        port = parts.port
    except ValueError:
        return None
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    if scheme not in ("http", "https") or not host:
        return None
    if port is not None and (scheme, port) not in (("http", 80), ("https", 443)):
        host = f"{host}:{port}"
    path = parts.path.rstrip("/") or "/"
    query = sorted(
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_") and k.lower() not in _TRACKING_PARAMS
    )
    return urlunsplit((scheme, host, path, urlencode(query), ""))


def host_of(url: str | None, base: str | None = None) -> str | None:
    if url is None:
        return None
    normalized = normalize_url(url, base)
    if normalized is None:
        return None
    return (urlsplit(normalized).hostname or "").removeprefix("www.") or None


def same_site(a: str | None, b: str | None) -> bool:
    """`shop.example.com` and `www.example.com` are the same site as `example.com`."""
    if not a or not b:
        return False
    return a == b or a.endswith("." + b) or b.endswith("." + a)
