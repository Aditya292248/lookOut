"""Input and output types of the structured product-page reader.

`ListedComponent`, `ListingIdentity` and `OfferObservation` mirror the `$defs` of the same
names in `contracts/schemas/pricing.schema.json`; `OfferObservation.to_contract()` returns
JSON that validates against that schema. The reader never produces a tax component, a fee,
a bundle or a used grade: embedded product data does not carry them reliably.
"""

from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Condition = Literal["new", "open_box", "refurbished", "used", "for_parts"]
Availability = Literal["in_stock", "out_of_stock", "preorder", "unknown"]
ComponentKind = Literal["item", "shipping", "tax", "fee"]
Method = Literal["json_ld", "microdata"]
"""Where the offer was read from. Matches `Evidence.method` in common.schema.json."""

MAX_MINOR = 100_000_000
"""Upper bound of `Cents` in pricing.schema.json."""

EvidenceRef = Annotated[str, Field(min_length=1, max_length=200)]


class ReaderReason(StrEnum):
    """Why a read did not produce an observation. Every reason maps to `missing_price`."""

    NO_STRUCTURED_DATA = "no_structured_data"
    """The page has no parseable JSON-LD and no microdata."""
    NO_PRODUCT = "no_product"
    """Structured data is present but none of it describes a product."""
    NO_OFFER = "no_offer"
    """The product has no offer."""
    AMBIGUOUS_PRODUCT = "ambiguous_product"
    """Several products on the page could be the page's own product."""
    VARIANT_UNRESOLVED = "variant_unresolved"
    """A product group lists several variants and the page does not say which is selected."""
    SELECTOR_NOT_MATCHED = "selector_not_matched"
    """No product, variant or offer carries the sku, gtin, mpn or url the caller asked for."""
    SELLER_NOT_MATCHED = "seller_not_matched"
    """No offer is from the seller the caller asked for."""
    FIRST_PARTY_UNKNOWN = "first_party_unknown"
    """The caller asked for the first-party offer, offers name sellers, and the page does
    not say who the site itself is."""
    CONDITION_NOT_MATCHED = "condition_not_matched"
    """No offer is in the condition the caller asked for."""
    AMBIGUOUS_OFFER = "ambiguous_offer"
    """Several different offers remain after every filter."""
    AGGREGATE_PRICE_RANGE = "aggregate_price_range"
    """The only offer is an AggregateOffer spanning a range of prices."""
    CONFLICTING_PRICES = "conflicting_prices"
    """The offer states more than one current price."""
    PRICE_MISSING = "price_missing"
    """The offer has no current price (a list or strikethrough price alone does not count)."""
    PRICE_UNPARSEABLE = "price_unparseable"
    """The price is not a non-negative decimal in the currency's minor unit."""
    PRICE_ZERO = "price_zero"
    """The price is zero, which pages use for "see price in cart" or unavailable."""
    CURRENCY_MISSING = "currency_missing"
    """The offer has a price but no ISO 4217 currency."""


class ReaderFlag(StrEnum):
    """Things the reader noticed that did not stop the read."""

    MALFORMED_JSON_LD = "malformed_json_ld"
    """At least one JSON-LD block did not parse and was skipped."""
    CURRENCY_NOT_USD = "currency_not_usd"
    """The offer is priced in another currency. The matcher rejects it (currency_not_usd)."""
    LIST_PRICE_IGNORED = "list_price_ignored"
    """A strikethrough, list or MSRP price was present and not used."""
    GROUP_OFFERS_IGNORED = "group_offers_ignored"
    """A product group's own offers were not used, because they cover every variant."""
    GTIN_INVALID = "gtin_invalid"
    """A GTIN had the wrong length or check digit and was dropped."""
    SHIPPING_DESTINATION_DEPENDENT = "shipping_destination_dependent"
    """Shipping details depend on the destination, or name none, so shipping is unknown."""
    SHIPPING_AMBIGUOUS = "shipping_ambiguous"
    """Shipping details give several rates, a range, or another currency."""
    SHIPPING_DOES_NOT_SHIP = "shipping_does_not_ship"
    """Shipping details say the offer does not ship to the US."""


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class ListedComponent(_Frozen):
    kind: ComponentKind
    amount_minor: Annotated[int, Field(ge=0, le=MAX_MINOR)] | None
    """Amount in the offer currency's minor unit (cents for USD), or None if unknown."""
    label: Annotated[str, Field(min_length=1, max_length=100)] | None = None
    evidence_ref: EvidenceRef | None


class ListingIdentity(_Frozen):
    role: Literal["product", "accessory", "bundle", "multipack", "unknown"]
    title: Annotated[str, Field(min_length=1, max_length=300)] | None = None
    quantity: Annotated[int, Field(ge=1)] = 1
    model_number: Annotated[str, Field(min_length=1, max_length=64)] | None = None
    gtin: Annotated[str, Field(pattern=r"^[0-9]{8,14}$")] | None = None
    attributes: Annotated[dict[str, str], Field(max_length=20)] = Field(
        default_factory=dict[str, str]
    )


class OfferObservation(_Frozen):
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
    identity: ListingIdentity
    condition: Condition | None = None
    used_grade: Literal["like_new", "very_good", "good", "acceptable"] | None = None
    availability: Availability
    components: tuple[ListedComponent, ...]

    def component(self, kind: ComponentKind) -> ListedComponent | None:
        return next((c for c in self.components if c.kind == kind), None)

    def to_contract(self) -> dict[str, Any]:
        """JSON for `pricing.schema.json#/$defs/OfferObservation`.

        Optional members that are None are left out; `amount_minor` and `evidence_ref`
        are required by the schema, so a component keeps them as null.
        """
        data = self.model_dump(mode="json", exclude={"components"}, exclude_none=True)
        data["components"] = [
            c.model_dump(mode="json", exclude_none=True)
            | {"amount_minor": c.amount_minor, "evidence_ref": c.evidence_ref}
            for c in self.components
        ]
        return data


class OfferSelector(_Frozen):
    """Which offer on the page the caller means. Every field that is set must match.

    Identity fields (sku, gtin, mpn, url) pick the product or variant; they are matched at
    the offer first, then the variant, then a plain product. Without them, the reader uses
    the page URL and canonical URL. seller_name, first_party and condition then pick one
    offer of that product.
    """

    sku: Annotated[str, Field(min_length=1)] | None = None
    gtin: Annotated[str, Field(min_length=8)] | None = None
    mpn: Annotated[str, Field(min_length=1)] | None = None
    url: Annotated[str, Field(min_length=1)] | None = None
    """URL of the variant or offer, matched after normalization."""
    seller_name: Annotated[str, Field(min_length=1)] | None = None
    """Seller name, compared case-insensitively."""
    first_party: bool = False
    """Only the site's own offer, not a marketplace seller's."""
    condition: Condition | None = None

    @property
    def has_identity(self) -> bool:
        return any(v is not None for v in (self.sku, self.gtin, self.mpn, self.url))


class ReaderResult(_Frozen):
    """The outcome of reading one page.

    `outcome` is a `ReadOutcome` (pricing.schema.json): `ok` with an observation, or
    `missing_price` with a reason. The reader never returns `blocked`, `login_required`,
    `removed` or `error`; those describe fetching, which the caller does.
    """

    outcome: Literal["ok", "missing_price"]
    reason: ReaderReason | None = None
    observation: OfferObservation | None = None
    method: Method | None = None
    offer_ref: EvidenceRef | None = None
    """Evidence reference of the chosen offer object."""
    seller: str | None = None
    evidence: dict[str, EvidenceRef] = Field(default_factory=dict[str, EvidenceRef])
    """Where each extracted value came from, keyed by field: item, shipping, currency,
    availability, condition, seller, identity.title, identity.gtin, identity.model_number
    and identity.attributes.<name>."""
    flags: tuple[ReaderFlag, ...] = ()
    detail: str = ""
    """A sentence for people: what was chosen, or why nothing was."""

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.outcome == "ok":
            if self.observation is None or self.reason is not None:
                raise ValueError("an ok result has an observation and no reason")
        elif self.observation is not None or self.reason is None:
            raise ValueError("a missing_price result has a reason and no observation")
        return self
