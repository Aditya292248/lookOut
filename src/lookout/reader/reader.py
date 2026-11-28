"""Read the selected offer from a product page's embedded schema.org data.

The rules, in order (docs/reader.md has the reasoning):

1. Structured data. Use every JSON-LD block that parses. Fall back to microdata only if
   JSON-LD describes no product.
2. Products. Only top-level products count: a block's root, a root array element, an
   `@graph` member, a WebPage's `mainEntity`, or an Offer's `itemOffered`. Products nested
   under another thing (`isAccessoryOrSparePartFor`, `isRelatedTo`, `ItemList` carousels)
   are never the page's product.
3. Variants. A product with `hasVariant` contributes its variants, not its own offers,
   because a group's offers cover every variant.
4. The page's product. The caller's selector (sku, gtin, mpn, url) decides if given.
   Otherwise the variant or product whose URL is the page URL, the canonical URL or
   og:url, then the `mainEntity`. If several remain, the read is ambiguous.
5. The offer. Filter by seller, first party and condition. If several different offers
   remain, the read is ambiguous. The first or lowest offer is never picked.
6. The price. The offer's `price` and any priceSpecification that is not a list,
   strikethrough or MSRP price must agree. AggregateOffer `lowPrice` counts only when the
   aggregate is a single price, and `highPrice` never does.
"""

import json
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace

from lookout.reader import _values as values
from lookout.reader._nodes import Graph, Json, Loc, Node
from lookout.reader._page import Page, parse_page
from lookout.reader.models import (
    Availability,
    Condition,
    ListedComponent,
    ListingIdentity,
    Method,
    OfferObservation,
    OfferSelector,
    ReaderFlag,
    ReaderReason,
    ReaderResult,
)

PRODUCT_TYPES = frozenset(
    {"Product", "ProductGroup", "IndividualProduct", "SomeProducts", "Vehicle", "Car"}
)
_PAGE_TYPES = frozenset({"WebPage", "ItemPage"})
_OFFER_TYPES = frozenset({"Offer", "AggregateOffer"})
_SITE_TYPES = frozenset(
    {"Organization", "Corporation", "OnlineStore", "OnlineBusiness", "Store", "WebSite"}
)
_PRICE_SPEC_TYPES = frozenset({"UnitPriceSpecification", "PriceSpecification"})
_LIST_PRICE_TYPES = frozenset(
    {"strikethroughprice", "listprice", "srp", "msrp", "invoiceprice", "minimumadvertisedprice"}
)
_NOT_UNIT_PRICE = ("billingDuration", "billingIncrement", "priceComponentType")
_US = frozenset({"us", "usa", "united states", "united states of america"})
_REGIONAL_KEYS = (
    "addressRegion",
    "addressLocality",
    "postalCode",
    "postalCodePrefix",
    "postalCodeRange",
    "geoMidpoint",
    "geoRadius",
)
_GTIN_KEYS = ("gtin14", "gtin13", "gtin12", "gtin8", "gtin")
_ATTRIBUTE_KEYS = ("color", "size", "material")


class _ReadError(Exception):
    def __init__(self, reason: ReaderReason, detail: str) -> None:
        super().__init__(detail)
        self.reason = reason
        self.detail = detail


@dataclass(frozen=True, slots=True, eq=False)
class _Entry:
    """A top-level product and, for an Offer-rooted block, the offer that names it."""

    product: Node
    offers: tuple[Node, ...] | None = None
    main: bool = False


@dataclass(frozen=True, slots=True, eq=False)
class _Candidate:
    root: Node
    leaf: Node
    offer: Node
    aggregate: Node | None
    """The AggregateOffer this offer was listed in, if any."""
    main: bool


@dataclass(slots=True)
class _Context:
    page_url: str
    page: Page
    selector: OfferSelector
    flags: set[ReaderFlag] = field(default_factory=set[ReaderFlag])
    evidence: dict[str, str] = field(default_factory=dict[str, str])


def read_offer(html: str, page_url: str, selector: OfferSelector | None = None) -> ReaderResult:
    """Extract the selected offer from a product page's JSON-LD or microdata.

    Pure: no fetching, no clock. `page_url` is the URL the HTML was served from, after
    redirects. The result is `ok` with an `OfferObservation`, or `missing_price` with a
    reason when the page has no usable offer or the right one cannot be told apart.
    """
    page = parse_page(html)
    ctx = _Context(page_url=page_url, page=page, selector=selector or OfferSelector())
    if page.malformed_json_ld:
        ctx.flags.add(ReaderFlag.MALFORMED_JSON_LD)

    method: Method = "json_ld"
    roots = _json_ld_roots(page)
    entries = _entries(roots, ctx)
    if not entries:
        method = "microdata"
        roots = _microdata_roots(page)
        entries = _entries(roots, ctx)

    try:
        if not entries:
            if not (page.json_ld or page.malformed_json_ld or page.microdata):
                raise _ReadError(
                    ReaderReason.NO_STRUCTURED_DATA, "The page has no JSON-LD or microdata."
                )
            raise _ReadError(ReaderReason.NO_PRODUCT, "No structured data block is a product.")
        chosen = _choose(entries, roots, ctx)
        observation, seller = _observe(chosen, ctx)
    except _ReadError as failed:
        return ReaderResult(
            outcome="missing_price",
            reason=failed.reason,
            method=method if entries else None,
            flags=tuple(sorted(ctx.flags)),
            detail=failed.detail,
        )

    item = observation.component("item")
    amount = item.amount_minor if item is not None else None
    return ReaderResult(
        outcome="ok",
        observation=observation,
        method=method,
        offer_ref=chosen.offer.loc.ref,
        seller=seller,
        evidence=ctx.evidence,
        flags=tuple(sorted(ctx.flags)),
        detail=(
            f"Offer {chosen.offer.loc.ref} from {seller or 'an unnamed seller'}: "
            f"{amount} {observation.currency} minor units."
        ),
    )


# Finding products ---------------------------------------------------------------------


def _json_ld_roots(page: Page) -> list[Node]:
    graph = Graph()
    for index, value in page.json_ld:
        graph.index(value, Loc("json_ld", index))
    roots: list[Node] = []
    for index, value in page.json_ld:
        _collect_roots(value, Loc("json_ld", index), graph, roots)
    return roots


def _microdata_roots(page: Page) -> list[Node]:
    graph = Graph()
    for index, item in enumerate(page.microdata):
        graph.index(item, Loc("microdata", index))
    return [graph.node(item, Loc("microdata", i)) for i, item in enumerate(page.microdata)]


def _collect_roots(value: Json, loc: Loc, graph: Graph, out: list[Node]) -> None:
    if isinstance(value, list):
        for i, item in enumerate(value):
            if isinstance(item, dict):
                _collect_roots(item, loc.child(i), graph, out)
    elif isinstance(value, dict):
        if "@graph" in value:
            _collect_roots(value["@graph"], loc.child("@graph"), graph, out)
        out.append(graph.node(value, loc))


def _entries(roots: Sequence[Node], ctx: _Context) -> list[_Entry]:
    page_urls = _page_urls(ctx)
    found: list[_Entry] = []
    for node in roots:
        if node.is_a(PRODUCT_TYPES):
            main = any(
                values.normalize_url(url, ctx.page_url) in page_urls
                for url in _urls(node, "mainEntityOfPage")
            )
            found.append(_Entry(node, main=main))
        elif node.is_a(_PAGE_TYPES):
            found.extend(
                _Entry(n, main=True) for n in node.nodes("mainEntity") if n.is_a(PRODUCT_TYPES)
            )
        elif node.is_a(_OFFER_TYPES):
            found.extend(
                _Entry(n, offers=(node,))
                for n in node.nodes("itemOffered")
                if n.is_a(PRODUCT_TYPES)
            )

    # The same product can be reached twice (an @graph member that is also the mainEntity)
    # or emitted twice in identical blocks. Keep one, remembering whether any was main.
    result: list[_Entry] = []
    positions: dict[object, int] = {}
    for entry in found:
        offers = None if entry.offers is None else tuple(id(o.data) for o in entry.offers)
        keys: list[object] = [(id(entry.product.data), offers)]
        if entry.offers is None:
            keys.append(_fingerprint(entry.product.data))
        position = next((positions[k] for k in keys if k in positions), None)
        if position is None:
            positions.update(dict.fromkeys(keys, len(result)))
            result.append(entry)
        elif entry.main and not result[position].main:
            result[position] = replace(result[position], main=True)
    return result


def _fingerprint(data: dict[str, Json]) -> str:
    return "content:" + json.dumps(data, sort_keys=True, default=str)


def _urls(node: Node, key: str) -> list[str]:
    urls = [text for value, _ in node.scalars(key) if isinstance(text := value, str)]
    urls.extend(
        ref
        for n in node.nodes(key)
        for ref in (n.data.get("@id"), n.data.get("url"))
        if isinstance(ref, str)
    )
    return urls


def _page_urls(ctx: _Context) -> list[str]:
    raw = (ctx.page_url, ctx.page.canonical_url, ctx.page.og_url)
    urls = [values.normalize_url(u, ctx.page_url) for u in raw if u]
    return [u for u in urls if u is not None]


# Choosing the offer -------------------------------------------------------------------


def _choose(entries: Sequence[_Entry], roots: Sequence[Node], ctx: _Context) -> _Candidate:
    candidates = _candidates(entries, ctx)
    if not candidates:
        if ReaderFlag.GROUP_OFFERS_IGNORED in ctx.flags:
            raise _ReadError(
                ReaderReason.VARIANT_UNRESOLVED,
                "Only the product group has offers; they do not say which variant they are for.",
            )
        raise _ReadError(ReaderReason.NO_OFFER, "The product has no offers.")
    candidates = _scope_to_product(candidates, ctx)
    candidates = _filter_offers(candidates, roots, ctx)
    distinct = _distinct_offers(candidates)
    if len(distinct) > 1:
        refs = ", ".join(c.offer.loc.ref for c in distinct)
        raise _ReadError(
            ReaderReason.AMBIGUOUS_OFFER,
            f"{len(distinct)} different offers remain ({refs}); a seller, first-party or "
            "condition selector is needed.",
        )
    return distinct[0]


def _candidates(entries: Sequence[_Entry], ctx: _Context) -> list[_Candidate]:
    out: list[_Candidate] = []
    for entry in entries:
        root = entry.product
        variants = [v for v in root.nodes("hasVariant") if v.is_a(PRODUCT_TYPES)]
        if variants:
            if root.has("offers"):
                ctx.flags.add(ReaderFlag.GROUP_OFFERS_IGNORED)
            for variant in variants:
                out.extend(_offers_of(root, variant, variant.nodes("offers"), entry.main))
        else:
            offers = list(entry.offers) if entry.offers is not None else root.nodes("offers")
            out.extend(_offers_of(root, root, offers, entry.main))
    return out


def _offers_of(root: Node, leaf: Node, offers: Iterable[Node], main: bool) -> list[_Candidate]:
    out: list[_Candidate] = []
    for offer in offers:
        if offer.types and not offer.is_a(_OFFER_TYPES):
            continue
        listed = [o for o in offer.nodes("offers") if not o.types or o.is_a(_OFFER_TYPES)]
        if "AggregateOffer" in offer.types and listed:
            out.extend(_Candidate(root, leaf, o, offer, main) for o in listed)
        else:
            out.append(_Candidate(root, leaf, offer, None, main))
    return out


def _scope_to_product(candidates: list[_Candidate], ctx: _Context) -> list[_Candidate]:
    selector = ctx.selector
    if selector.has_identity:
        kept = [c for c in candidates if _matches_selector(c, ctx)]
        if not kept:
            raise _ReadError(
                ReaderReason.SELECTOR_NOT_MATCHED,
                "No product, variant or offer matches the selector's identifiers.",
            )
        candidates = kept
    elif len(_leaves(candidates)) > 1:
        candidates = _scope_by_page(candidates, ctx)

    leaves = _leaves(candidates)
    if len(leaves) > 1:
        roots = {id(c.root.data) for c in candidates}
        if len(roots) == 1:
            raise _ReadError(
                ReaderReason.VARIANT_UNRESOLVED,
                f"{len(leaves)} variants and the page does not say which one is selected.",
            )
        refs = ", ".join(leaf.loc.ref for leaf in leaves)
        raise _ReadError(
            ReaderReason.AMBIGUOUS_PRODUCT,
            f"{len(leaves)} products could be the page's product ({refs}).",
        )
    return candidates


def _leaves(candidates: Sequence[_Candidate]) -> list[Node]:
    seen: dict[int, Node] = {}
    for c in candidates:
        seen.setdefault(id(c.leaf.data), c.leaf)
    return list(seen.values())


def _scope_by_page(candidates: list[_Candidate], ctx: _Context) -> list[_Candidate]:
    """Narrow to the product or variant the page URL, canonical URL or og:url names.

    Every offer of a matched product stays in: a URL picks the product, never a seller.
    """
    for target in _page_urls(ctx):
        for level in ("leaf", "root"):
            matched = {
                id(c.leaf.data) for c in candidates if target in _candidate_urls(c, level, ctx)
            }
            if matched:
                return [c for c in candidates if id(c.leaf.data) in matched]
    main = [c for c in candidates if c.main]
    return main or candidates


def _candidate_urls(c: _Candidate, level: str, ctx: _Context) -> set[str]:
    if level == "leaf":
        raw = _urls(c.leaf, "url") + _urls(c.offer, "url")
        if c.leaf is c.root:
            raw += _urls(c.leaf, "@id")
    else:
        raw = _urls(c.root, "url") + _urls(c.root, "@id")
    return {u for u in (values.normalize_url(r, ctx.page_url) for r in raw) if u}


def _matches_selector(c: _Candidate, ctx: _Context) -> bool:
    selector = ctx.selector
    sources = _identity_sources(c)
    if selector.sku is not None and not _same_text(_first_text(sources, "sku"), selector.sku):
        return False
    if selector.mpn is not None and not _same_text(_first_text(sources, "mpn"), selector.mpn):
        return False
    if selector.gtin is not None:
        wanted = values.gtin14(selector.gtin)
        found: set[str | None] = set()
        for node in sources:
            for key in _GTIN_KEYS:
                text = node.text(key)
                if text is not None:
                    found.add(values.gtin14(text[0]))
        if wanted is None or wanted not in found:
            return False
    if selector.url is not None:
        wanted_url = values.normalize_url(selector.url, ctx.page_url)
        if wanted_url is None or wanted_url not in _candidate_urls(c, "leaf", ctx):
            return False
    return True


def _identity_sources(c: _Candidate) -> list[Node]:
    """Where a candidate's identifiers come from, most specific first. A group's own
    identifiers name the group, not the variant, so they are not inherited."""
    return [c.offer, c.leaf]


def _first_text(nodes: Sequence[Node], key: str) -> str | None:
    for node in nodes:
        found = node.text(key)
        if found is not None:
            return found[0]
    return None


def _same_text(a: str | None, b: str) -> bool:
    return a is not None and a.strip().casefold() == b.strip().casefold()


def _filter_offers(
    candidates: list[_Candidate], roots: Sequence[Node], ctx: _Context
) -> list[_Candidate]:
    selector = ctx.selector
    if selector.seller_name is not None:
        candidates = [c for c in candidates if _same_text(_seller(c), selector.seller_name)]
        if not candidates:
            raise _ReadError(
                ReaderReason.SELLER_NOT_MATCHED, f"No offer is sold by {selector.seller_name!r}."
            )
    if selector.first_party:
        candidates = _first_party(candidates, roots, ctx)
    if selector.condition is not None:
        candidates = [c for c in candidates if _condition(c)[0] == selector.condition]
        if not candidates:
            raise _ReadError(
                ReaderReason.CONDITION_NOT_MATCHED,
                f"No offer is in condition {selector.condition!r}.",
            )
    return candidates


def _seller(c: _Candidate) -> str | None:
    found = c.offer.name("seller")
    return found[0] if found is not None else None


def _first_party(
    candidates: list[_Candidate], roots: Sequence[Node], ctx: _Context
) -> list[_Candidate]:
    """Offers sold by the site itself.

    The site is known from og:site_name and from top-level Organization or WebSite nodes
    whose URL is on the page's host. A seller whose name or URL matches is first party.
    If no offer names a seller at all, the page is selling them itself.
    """
    if all(not c.offer.has("seller") for c in candidates):
        return candidates
    page_host = values.host_of(ctx.page_url)
    names = {ctx.page.site_name.casefold()} if ctx.page.site_name else set[str]()
    for node in roots:
        if node.is_a(_SITE_TYPES) and any(
            values.same_site(values.host_of(u, ctx.page_url), page_host) for u in _urls(node, "url")
        ):
            found = node.text("name")
            if found is not None:
                names.add(found[0].casefold())

    kept: list[_Candidate] = []
    for c in candidates:
        sellers = c.offer.nodes("seller")
        name = _seller(c)
        seller_hosts = [values.host_of(u, ctx.page_url) for s in sellers for u in _urls(s, "url")]
        if (name is not None and name.casefold() in names) or any(
            values.same_site(h, page_host) for h in seller_hosts
        ):
            kept.append(c)
    if not kept:
        if not names:
            raise _ReadError(
                ReaderReason.FIRST_PARTY_UNKNOWN,
                "Offers name sellers, but the page does not say which seller is the site.",
            )
        raise _ReadError(ReaderReason.SELLER_NOT_MATCHED, "No offer is sold by the site itself.")
    return kept


def _distinct_offers(candidates: list[_Candidate]) -> list[_Candidate]:
    """Collapse offers that state exactly the same thing (pages repeat themselves)."""
    seen: dict[str, _Candidate] = {}
    for c in candidates:
        seen.setdefault(_fingerprint(c.offer.data) + _fingerprint(c.leaf.data), c)
    return list(seen.values())


# Building the observation -------------------------------------------------------------


def _observe(c: _Candidate, ctx: _Context) -> tuple[OfferObservation, str | None]:
    amount, currency = _price(c, ctx)
    if currency != "USD":
        ctx.flags.add(ReaderFlag.CURRENCY_NOT_USD)
    item = ListedComponent(kind="item", amount_minor=amount, evidence_ref=ctx.evidence["item"])
    shipping = _shipping(c, currency, ctx)

    seller_found = c.offer.name("seller")
    if seller_found is not None:
        ctx.evidence["seller"] = seller_found[1].ref
    condition, condition_loc = _condition(c)
    if condition_loc is not None:
        ctx.evidence["condition"] = condition_loc.ref

    observation = OfferObservation(
        currency=currency,
        identity=_identity(c, ctx),
        condition=condition,
        availability=_availability(c, ctx),
        components=(item, shipping),
    )
    return observation, seller_found[0] if seller_found is not None else None


def _price(c: _Candidate, ctx: _Context) -> tuple[int, str]:
    offer = c.offer
    currency_found = _currency(c)
    if "AggregateOffer" in offer.types:
        return _aggregate_price(c, currency_found, ctx)

    stated: list[tuple[Json, Loc, tuple[str, Loc] | None]] = []
    for value, loc in offer.values("price"):
        stated.append((value, loc, currency_found))
    for spec in offer.nodes("priceSpecification"):
        if spec.types and not spec.is_a(_PRICE_SPEC_TYPES):
            continue
        price_type = spec.text("priceType")
        if price_type is not None and price_type[0].rsplit("/", 1)[-1].lower() in (
            _LIST_PRICE_TYPES
        ):
            ctx.flags.add(ReaderFlag.LIST_PRICE_IGNORED)
            continue
        if any(spec.has(k) for k in _NOT_UNIT_PRICE) or _not_single_unit(spec):
            continue
        spec_currency = _currency_of(spec) or currency_found
        for value, loc in spec.values("price"):
            stated.append((value, loc, spec_currency))

    stated = [s for s in stated if s[0] is not None]
    if not stated:
        raise _ReadError(ReaderReason.PRICE_MISSING, f"Offer {offer.loc.ref} has no current price.")

    parsed: list[tuple[int, str, Loc, Loc]] = []
    for value, loc, cur in stated:
        if cur is None:
            raise _ReadError(
                ReaderReason.CURRENCY_MISSING, f"Price {loc.ref} has no priceCurrency."
            )
        try:
            parsed.append((values.to_minor(value, cur[0]), cur[0], loc, cur[1]))
        except values.PriceError as exc:
            raise _ReadError(ReaderReason.PRICE_UNPARSEABLE, f"Price {loc.ref}: {exc}") from exc

    if len({(amount, cur) for amount, cur, _, _ in parsed}) > 1:
        refs = ", ".join(loc.ref for _, _, loc, _ in parsed)
        raise _ReadError(
            ReaderReason.CONFLICTING_PRICES, f"Offer {offer.loc.ref} states several prices: {refs}."
        )
    amount, currency, loc, currency_loc = parsed[0]
    return _record_price(amount, currency, loc, currency_loc, ctx)


def _aggregate_price(
    c: _Candidate, currency_found: tuple[str, Loc] | None, ctx: _Context
) -> tuple[int, str]:
    """An AggregateOffer is a price only when it is one price: offerCount 1, or
    lowPrice equal to highPrice. highPrice is never read as the price on its own."""
    offer = c.offer
    count = offer.scalar("offerCount")
    single_count = count is not None and str(count[0]).strip() == "1"
    present = [(k, f) for k in ("price", "lowPrice", "highPrice") if (f := offer.scalar(k))]
    if not present:
        raise _ReadError(ReaderReason.PRICE_MISSING, f"Offer {offer.loc.ref} has no price.")
    if currency_found is None:
        raise _ReadError(ReaderReason.CURRENCY_MISSING, f"Offer {offer.loc.ref} has no currency.")
    currency, currency_loc = currency_found
    parsed: dict[str, tuple[int, Loc]] = {}
    for key, (value, loc) in present:
        try:
            parsed[key] = (values.to_minor(value, currency), loc)
        except values.PriceError as exc:
            raise _ReadError(ReaderReason.PRICE_UNPARSEABLE, f"Price {loc.ref}: {exc}") from exc
    has_range = "lowPrice" in parsed and "highPrice" in parsed
    if len({amount for amount, _ in parsed.values()}) > 1 or not (single_count or has_range):
        raise _ReadError(
            ReaderReason.AGGREGATE_PRICE_RANGE,
            f"AggregateOffer {offer.loc.ref} spans several offers; its low and high prices "
            "are not the price of any one of them.",
        )
    amount, loc = parsed.get("price") or parsed.get("lowPrice") or parsed["highPrice"]
    return _record_price(amount, currency, loc, currency_loc, ctx)


def _record_price(
    amount: int, currency: str, loc: Loc, currency_loc: Loc, ctx: _Context
) -> tuple[int, str]:
    if amount == 0:
        raise _ReadError(ReaderReason.PRICE_ZERO, f"Price {loc.ref} is zero.")
    ctx.evidence["item"] = loc.ref
    ctx.evidence["currency"] = currency_loc.ref
    return amount, currency


def _not_single_unit(spec: Node) -> bool:
    for ref in spec.nodes("referenceQuantity"):
        found = ref.scalar("value")
        if found is not None and str(found[0]).strip() not in ("1", "1.0"):
            return True
    return False


def _currency(c: _Candidate) -> tuple[str, Loc] | None:
    found = _currency_of(c.offer)
    if found is None and c.aggregate is not None:
        found = _currency_of(c.aggregate)
    return found


def _currency_of(node: Node) -> tuple[str, Loc] | None:
    for key in ("priceCurrency", "currency"):
        found = node.text(key)
        if found is not None:
            code = values.currency_code(found[0])
            if code is not None:
                return code, found[1]
    return None


def _shipping(c: _Candidate, currency: str, ctx: _Context) -> ListedComponent:
    """Observed only for one destination-independent US rate; unknown otherwise
    (docs/pricing.md section 5: an amount for another or no destination is not an
    observation for the target's ZIP)."""
    unknown = ListedComponent(kind="shipping", amount_minor=None, evidence_ref=None)
    rates: set[int] = set()
    rate_loc: Loc | None = None
    for details in c.offer.nodes("shippingDetails"):
        scope = _destination_scope(details)
        if scope == "other":
            continue
        if scope != "us":
            ctx.flags.add(ReaderFlag.SHIPPING_DESTINATION_DEPENDENT)
            return unknown
        if _is_true(details, "doesNotShip"):
            ctx.flags.add(ReaderFlag.SHIPPING_DOES_NOT_SHIP)
            return unknown
        if details.has("freeShippingThreshold"):
            ctx.flags.add(ReaderFlag.SHIPPING_AMBIGUOUS)
            return unknown
        rate_nodes = details.nodes("shippingRate")
        if not rate_nodes:
            ctx.flags.add(ReaderFlag.SHIPPING_AMBIGUOUS)
            return unknown
        for rate in rate_nodes:
            parsed = _rate(rate, currency)
            if parsed is None:
                ctx.flags.add(ReaderFlag.SHIPPING_AMBIGUOUS)
                return unknown
            rates.add(parsed[0])
            rate_loc = rate_loc or parsed[1]
    if not rates or rate_loc is None:
        return unknown
    if len(rates) > 1:
        ctx.flags.add(ReaderFlag.SHIPPING_AMBIGUOUS)
        return unknown
    ctx.evidence["shipping"] = rate_loc.ref
    return ListedComponent(kind="shipping", amount_minor=rates.pop(), evidence_ref=rate_loc.ref)


def _is_true(node: Node, key: str) -> bool:
    found = node.scalar(key)
    if found is None:
        return False
    value = found[0]
    return value is True or (isinstance(value, str) and value.strip().lower() == "true")


def _destination_scope(details: Node) -> str:
    """`us` for a nationwide US rule, `regional` for part of the US, `none` when no
    destination is given, `other` for a rule that excludes the US."""
    regions = details.nodes("shippingDestination")
    if not regions:
        return "none"
    scopes: set[str] = set()
    for region in regions:
        country = region.name("addressCountry")
        if country is None or country[0].strip().casefold() not in _US:
            scopes.add("other" if country is not None else "none")
        elif any(region.has(k) for k in _REGIONAL_KEYS):
            scopes.add("regional")
        else:
            scopes.add("us")
    for scope in ("regional", "none", "us"):
        if scope in scopes:
            return scope
    return "other"


def _rate(rate: Node, currency: str) -> tuple[int, Loc] | None:
    found = rate.scalar("value")
    if found is None:
        return None
    rate_currency = _currency_of(rate)
    try:
        if rate_currency is None:
            # A rate without a currency is only unambiguous when it is free.
            amount = values.to_minor(found[0], currency)
            return (0, found[1]) if amount == 0 else None
        if rate_currency[0] != currency:
            return None
        return values.to_minor(found[0], currency), found[1]
    except values.PriceError:
        return None


def _condition(c: _Candidate) -> tuple[Condition | None, Loc | None]:
    for node in (c.offer, c.leaf):
        found = node.text("itemCondition")
        if found is not None:
            return values.condition(found[0]), found[1]
    return None, None


def _availability(c: _Candidate, ctx: _Context) -> Availability:
    found = c.offer.text("availability")
    if found is None:
        return "unknown"
    ctx.evidence["availability"] = found[1].ref
    return values.availability(found[0]) or "unknown"


def _identity(c: _Candidate, ctx: _Context) -> ListingIdentity:
    sources = _identity_sources(c)
    evidence = ctx.evidence

    title = c.leaf.text("name") or c.root.text("name")
    if title is not None:
        evidence["identity.title"] = title[1].ref

    gtin: str | None = None
    for node in sources:
        for key in _GTIN_KEYS:
            found = node.text(key)
            if found is None or gtin is not None:
                continue
            gtin = values.gtin(found[0])
            if gtin is None:
                ctx.flags.add(ReaderFlag.GTIN_INVALID)
            else:
                evidence["identity.gtin"] = found[1].ref

    attributes: dict[str, str] = {}

    def attribute(name: str, found: tuple[str, Loc] | None) -> None:
        if found is not None and name not in attributes:
            attributes[name] = found[0][:200]
            evidence[f"identity.attributes.{name}"] = found[1].ref

    brand = c.leaf.name("brand") or c.root.name("brand")
    attribute("brand", brand)
    mpn = _first_found(sources, "mpn")
    model = c.leaf.name("model")
    attribute("model", model)
    attribute("mpn", mpn)
    for key in _ATTRIBUTE_KEYS:
        attribute(key, c.leaf.text(key))

    model_number: str | None = None
    source = mpn or model
    if source is not None:
        core, _, suffix = source[0].partition("/")
        core = core.strip()
        if core and len(core) <= 64:
            model_number = core
            evidence["identity.model_number"] = source[1].ref
            if suffix.strip():
                attribute("variant", (suffix.strip(), source[1]))

    return ListingIdentity(
        role="product",
        title=title[0][:300] if title is not None else None,
        model_number=model_number,
        gtin=gtin,
        attributes=attributes,
    )


def _first_found(nodes: Sequence[Node], key: str) -> tuple[str, Loc] | None:
    for node in nodes:
        found = node.text(key)
        if found is not None:
            return found
    return None
