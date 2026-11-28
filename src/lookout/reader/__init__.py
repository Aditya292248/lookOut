"""Structured product-page reader (roadmap PR 11).

`read_offer(html, page_url, selector)` turns a fetched product page into an
`OfferObservation` for the selected offer, or a `missing_price` outcome with a reason.
Fetching is the caller's job (PR 12 and PR 16).
"""

from lookout.reader.models import (
    ListedComponent,
    ListingIdentity,
    OfferObservation,
    OfferSelector,
    ReaderFlag,
    ReaderReason,
    ReaderResult,
)
from lookout.reader.reader import read_offer

__all__ = [
    "ListedComponent",
    "ListingIdentity",
    "OfferObservation",
    "OfferSelector",
    "ReaderFlag",
    "ReaderReason",
    "ReaderResult",
    "read_offer",
]
