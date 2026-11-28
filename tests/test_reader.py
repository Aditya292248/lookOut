"""Structured product-page reader (roadmap PR 11).

Fixtures in tests/fixtures/reader are synthetic pages modeled on real structures. The
roadmap acceptance check is the three `test_acceptance_*` tests: a crossed-out price, a
different variant or a recommended accessory cannot replace the actual offer price.
"""

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator, validate

from lookout.reader import (
    OfferSelector,
    ReaderFlag,
    ReaderReason,
    ReaderResult,
    read_offer,
)
from lookout.reader._values import gtin, normalize_url, to_minor

FIXTURES = Path(__file__).parent / "fixtures" / "reader"
SCHEMAS = Path(__file__).resolve().parent.parent / "contracts" / "schemas"

MARKETPLACE_URL = "https://www.shop.example.com/product/sony-wh-1000xm5-black/J7XS000001"
STRIKETHROUGH_URL = "https://audio-corner.example.net/p/wh-1000xm5"
GROUP_URL = "https://headphone-hub.example.org/products/wh-1000xm5"
ACCESSORY_URL = "https://tune-supply.example.com/sony-wh-1000xm5.html"
GRAPH_URL = "https://quiet-gear.example.com/sony-xm5"


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def read(name: str, url: str, selector: OfferSelector | None = None) -> ReaderResult:
    return read_offer(fixture(name), url, selector)


def page(*blocks: Any, head: str = "") -> str:
    """A minimal page with one JSON-LD script per block (str blocks are inserted raw)."""
    scripts = "".join(
        '<script type="application/ld+json">'
        + (b if isinstance(b, str) else json.dumps(b))
        + "</script>"
        for b in blocks
    )
    return f"<!doctype html><html><head>{head}{scripts}</head><body></body></html>"


def product(**fields: Any) -> dict[str, Any]:
    return {"@context": "https://schema.org", "@type": "Product", "name": "Thing", **fields}


def offer(price: Any = "10.00", currency: str | None = "USD", **fields: Any) -> dict[str, Any]:
    o: dict[str, Any] = {"@type": "Offer", "price": price, **fields}
    if currency is not None:
        o["priceCurrency"] = currency
    return o


def ok(result: ReaderResult) -> tuple[int | None, int | None]:
    """(item, shipping) amounts of an ok result."""
    assert result.outcome == "ok", (result.reason, result.detail)
    assert result.observation is not None
    item = result.observation.component("item")
    shipping = result.observation.component("shipping")
    assert item is not None
    assert shipping is not None
    return item.amount_minor, shipping.amount_minor


def failed(result: ReaderResult, reason: ReaderReason) -> None:
    assert result.outcome == "missing_price"
    assert result.observation is None
    assert result.reason == reason, result.detail


@pytest.fixture(scope="module")
def observation_schema() -> dict[str, Any]:
    schema = json.loads((SCHEMAS / "pricing.schema.json").read_text(encoding="utf-8"))
    schema["$ref"] = "#/$defs/OfferObservation"
    return schema


# Roadmap acceptance -------------------------------------------------------------------


def test_acceptance_crossed_out_price_cannot_replace_offer_price() -> None:
    result = read("strikethrough_list_price.html", STRIKETHROUGH_URL)
    assert ok(result) == (18900, 500)
    assert ReaderFlag.LIST_PRICE_IGNORED in result.flags
    assert result.evidence["item"] == "ld+json[0]#/offers/priceSpecification/1/price"


def test_acceptance_different_variant_cannot_replace_selected_variant_price() -> None:
    result = read("product_group_variants.html", GROUP_URL + "?color=silver")
    assert ok(result) == (17999, None)
    assert result.observation is not None
    assert result.observation.identity.gtin == "0027745000027"
    assert result.observation.identity.attributes["color"] == "Silver"
    assert result.evidence["item"] == "ld+json[0]#/hasVariant/1/offers/price"
    # The group's AggregateOffer (which spans both variants) is never the price either.
    assert ReaderFlag.GROUP_OFFERS_IGNORED in result.flags


def test_acceptance_recommended_accessory_cannot_replace_offer_price() -> None:
    result = read("accessory_block.html", ACCESSORY_URL)
    assert ok(result) == (18900, None)
    assert result.offer_ref == "ld+json[1]#/offers"
    assert result.observation is not None
    assert result.observation.identity.model_number == "WH1000XM5"


# Selecting the offer ------------------------------------------------------------------


def test_marketplace_offers_without_a_selector_are_ambiguous() -> None:
    failed(read("marketplace_multi_seller.html", MARKETPLACE_URL), ReaderReason.AMBIGUOUS_OFFER)


def test_marketplace_first_party_offer() -> None:
    result = read("marketplace_multi_seller.html", MARKETPLACE_URL, OfferSelector(first_party=True))
    assert ok(result) == (16999, None)
    assert result.seller == "Shop Example"
    assert result.method == "json_ld"
    assert result.offer_ref == "ld+json[2]#/offers/1"
    assert result.evidence["item"] == "ld+json[2]#/offers/1/price"
    assert result.evidence["seller"] == "ld+json[2]#/offers/1/seller/name"
    observation = result.observation
    assert observation is not None
    assert observation.availability == "in_stock"
    assert observation.condition == "new"
    assert observation.currency == "USD"
    identity = observation.identity
    assert identity.role == "product"
    assert identity.model_number == "WH1000XM5"
    assert identity.gtin is None
    assert identity.attributes == {"brand": "Sony", "model": "WH1000XM5/B", "variant": "B"}
    # No shippingDetails: shipping is unknown, never assumed free (docs/pricing.md 5).
    shipping = observation.component("shipping")
    assert shipping is not None
    assert shipping.evidence_ref is None
    assert observation.component("tax") is None


def test_marketplace_seller_by_name() -> None:
    result = read(
        "marketplace_multi_seller.html", MARKETPLACE_URL, OfferSelector(seller_name="sound outlet")
    )
    assert ok(result) == (23900, None)
    assert result.seller == "Sound Outlet"


def test_marketplace_out_of_stock_seller_reads_out_of_stock() -> None:
    result = read(
        "marketplace_multi_seller.html",
        MARKETPLACE_URL,
        OfferSelector(seller_name="Gadget Warehouse"),
    )
    assert ok(result) == (25499, None)
    assert result.observation is not None
    assert result.observation.availability == "out_of_stock"


def test_marketplace_unknown_seller() -> None:
    result = read(
        "marketplace_multi_seller.html", MARKETPLACE_URL, OfferSelector(seller_name="Nobody")
    )
    failed(result, ReaderReason.SELLER_NOT_MATCHED)


def test_first_party_from_organization_block_without_og_site_name() -> None:
    html = fixture("marketplace_multi_seller.html").replace(
        '<meta property="og:site_name" content="Shop Example">', ""
    )
    result = read_offer(html, MARKETPLACE_URL, OfferSelector(first_party=True))
    assert ok(result) == (16999, None)


def test_first_party_unknown_when_page_does_not_name_the_site() -> None:
    html = page(
        product(offers=[offer("1.00", seller={"name": "A"}), offer("2.00", seller={"name": "B"})])
    )
    result = read_offer(html, "https://x.example.com/p", OfferSelector(first_party=True))
    failed(result, ReaderReason.FIRST_PARTY_UNKNOWN)


def test_first_party_by_seller_url_on_the_page_host() -> None:
    html = page(
        product(
            offers=[
                offer("1.00", seller={"name": "Other", "url": "https://other.example.net/"}),
                offer("2.00", seller={"name": "Us", "url": "https://shop.example.com/about"}),
            ]
        )
    )
    result = read_offer(html, "https://www.shop.example.com/p/1", OfferSelector(first_party=True))
    assert ok(result) == (200, None)


def test_first_party_when_no_offer_names_a_seller() -> None:
    html = page(product(offers=offer("12.34")))
    result = read_offer(html, "https://x.example.com/p", OfferSelector(first_party=True))
    assert ok(result) == (1234, None)


def test_condition_selector() -> None:
    html = page(
        product(
            offers=[
                offer("100.00", itemCondition="https://schema.org/NewCondition"),
                offer("80.00", itemCondition="https://schema.org/UsedCondition"),
            ]
        )
    )
    url = "https://x.example.com/p"
    assert ok(read_offer(html, url, OfferSelector(condition="used"))) == (8000, None)
    failed(read_offer(html, url), ReaderReason.AMBIGUOUS_OFFER)
    failed(
        read_offer(html, url, OfferSelector(condition="refurbished")),
        ReaderReason.CONDITION_NOT_MATCHED,
    )


def test_identical_offers_collapse() -> None:
    html = page(product(offers=[offer("5.00"), offer("5.00")]))
    assert ok(read_offer(html, "https://x.example.com/p")) == (500, None)


# Variants -----------------------------------------------------------------------------


def test_variant_from_sku_selector_even_when_url_says_otherwise() -> None:
    result = read(
        "product_group_variants.html", GROUP_URL + "?color=silver", OfferSelector(sku="XM5-BLK")
    )
    assert ok(result) == (19999, None)


def test_variant_from_gtin_selector_ignores_padding() -> None:
    result = read("product_group_variants.html", GROUP_URL, OfferSelector(gtin="27745000034"))
    assert ok(result) == (19999, None)


def test_variant_from_url_selector() -> None:
    selector = OfferSelector(url=GROUP_URL + "?color=silver&utm_source=newsletter")
    assert ok(read("product_group_variants.html", GROUP_URL, selector)) == (17999, None)


def test_variant_unresolved_when_page_url_is_the_group() -> None:
    failed(read("product_group_variants.html", GROUP_URL), ReaderReason.VARIANT_UNRESOLVED)


def test_variant_selector_without_match() -> None:
    result = read("product_group_variants.html", GROUP_URL, OfferSelector(sku="XM5-BLUE"))
    failed(result, ReaderReason.SELECTOR_NOT_MATCHED)


def test_group_identifiers_are_not_inherited_by_variants() -> None:
    html = page(
        {
            "@context": "https://schema.org",
            "@type": "ProductGroup",
            "sku": "GROUP-1",
            "hasVariant": [product(sku="V1", offers=offer("1.00"))],
        }
    )
    failed(
        read_offer(html, "https://x.example.com/p", OfferSelector(sku="GROUP-1")),
        ReaderReason.SELECTOR_NOT_MATCHED,
    )
    assert ok(read_offer(html, "https://x.example.com/p")) == (100, None)


def test_group_with_offers_only_at_group_level() -> None:
    html = page(
        {
            "@context": "https://schema.org",
            "@type": "ProductGroup",
            "offers": offer("150.00"),
            "hasVariant": [product(name="Black"), product(name="Silver")],
        }
    )
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.VARIANT_UNRESOLVED)


# Which product is the page's ----------------------------------------------------------


def test_page_url_picks_the_product_not_the_seller() -> None:
    # The first-party offer's url is the page URL, the marketplace offer's is not. That
    # must not silently select the first-party offer: it picks the product, then both
    # offers remain.
    url = "https://x.example.com/p"
    html = page(
        product(name="Pouch", url="https://x.example.com/pouch", offers=offer("9.00")),
        product(
            name="Headphones",
            offers=[
                offer("169.99", url=url, seller={"name": "Us"}),
                offer("214.99", url=url + "?seller=42", seller={"name": "Market"}),
            ],
        ),
    )
    failed(read_offer(html, url), ReaderReason.AMBIGUOUS_OFFER)
    assert ok(read_offer(html, url, OfferSelector(seller_name="Market"))) == (21499, None)


def test_accessory_block_without_urls_is_ambiguous_not_guessed() -> None:
    html = page(
        product(name="Ear pads", offers=offer("19.99")),
        product(name="Headphones", offers=offer("189.00")),
    )
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.AMBIGUOUS_PRODUCT)


def test_accessory_block_with_selector() -> None:
    html = page(
        product(name="Ear pads", mpn="PAD-1", offers=offer("19.99")),
        product(name="Headphones", mpn="WH1000XM5", offers=offer("189.00")),
    )
    result = read_offer(html, "https://x.example.com/p", OfferSelector(mpn="wh1000xm5"))
    assert ok(result) == (18900, None)


def test_nested_and_carousel_products_are_never_candidates() -> None:
    # Without the canonical URL and og:url, and read from another URL, nothing says which
    # top-level product (ear pads, headphones) is the page's. The isRelatedTo case and
    # the ItemList cable are not even counted.
    lines = fixture("accessory_block.html").splitlines()
    html = "".join(line for line in lines if "canonical" not in line and "og:url" not in line)
    result = read_offer(html, "https://tune-supply.example.com/landing")
    failed(result, ReaderReason.AMBIGUOUS_PRODUCT)
    assert "2 products" in result.detail


def test_main_entity_decides_when_urls_do_not() -> None:
    result = read("graph_references.html", GRAPH_URL + "?ref=homepage")
    assert ok(result) == (19400, 0)


def test_graph_references_are_followed_and_cited() -> None:
    result = read("graph_references.html", GRAPH_URL, OfferSelector(first_party=True))
    assert ok(result) == (19400, 0)
    assert result.offer_ref == "ld+json[0]#/@graph/5"
    assert result.evidence["item"] == "ld+json[0]#/@graph/5/price"
    assert (
        result.evidence["shipping"] == "ld+json[0]#/@graph/5/shippingDetails/0/shippingRate/value"
    )
    assert result.evidence["identity.attributes.brand"] == "ld+json[0]#/@graph/4/name"
    assert result.seller == "Quiet Gear"
    observation = result.observation
    assert observation is not None
    assert observation.availability == "preorder"
    assert observation.identity.gtin == "002774500007"


def test_top_level_array_and_mainentityofpage() -> None:
    html = page(
        [
            product(name="Pouch", offers=offer("12.00")),
            product(
                name="Headphones",
                mainEntityOfPage={"@id": "https://x.example.com/p"},
                offers=offer("150.00"),
            ),
        ]
    )
    # Neither product has a url, so the page URL alone cannot pick; mainEntityOfPage does.
    assert ok(read_offer(html, "https://x.example.com/p")) == (15000, None)


def test_offer_rooted_block() -> None:
    html = page(
        {
            "@context": "https://schema.org",
            "@type": "Offer",
            "price": "42.00",
            "priceCurrency": "USD",
            "itemOffered": {"@type": "Product", "name": "Widget"},
        }
    )
    result = read_offer(html, "https://x.example.com/p")
    assert ok(result) == (4200, None)
    assert result.offer_ref == "ld+json[0]#"


def test_duplicate_product_blocks_collapse() -> None:
    block = product(offers=offer("33.00"))
    assert ok(read_offer(page(block, block), "https://x.example.com/p")) == (3300, None)


# Prices -------------------------------------------------------------------------------


def test_offer_price_plus_strikethrough_spec() -> None:
    html = page(
        product(
            offers=offer(
                "189.00",
                priceSpecification={
                    "@type": "UnitPriceSpecification",
                    "priceType": "StrikethroughPrice",
                    "price": "249.99",
                    "priceCurrency": "USD",
                },
            )
        )
    )
    result = read_offer(html, "https://x.example.com/p")
    assert ok(result) == (18900, None)
    assert result.evidence["item"] == "ld+json[0]#/offers/price"


@pytest.mark.parametrize("price_type", ["ListPrice", "https://schema.org/MSRP", "SRP"])
def test_list_price_alone_is_not_a_price(price_type: str) -> None:
    spec = {"@type": "UnitPriceSpecification", "priceType": price_type, "price": "249.99"}
    html = page(product(offers=offer(None, priceSpecification=spec)))
    result = read_offer(html, "https://x.example.com/p")
    failed(result, ReaderReason.PRICE_MISSING)
    assert ReaderFlag.LIST_PRICE_IGNORED in result.flags


def test_offer_price_disagreeing_with_sale_spec_is_conflicting() -> None:
    spec = {"@type": "UnitPriceSpecification", "priceType": "SalePrice", "price": "189.00"}
    html = page(product(offers=offer("249.99", priceSpecification=spec)))
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.CONFLICTING_PRICES)


def test_installment_and_per_unit_specs_are_ignored() -> None:
    specs = [
        {"@type": "UnitPriceSpecification", "price": "15.75", "billingDuration": "P1M"},
        {
            "@type": "UnitPriceSpecification",
            "price": "0.50",
            "referenceQuantity": {"@type": "QuantitativeValue", "value": "100", "unitCode": "MLT"},
        },
    ]
    html = page(product(offers=offer("189.00", priceSpecification=specs)))
    assert ok(read_offer(html, "https://x.example.com/p")) == (18900, None)


def test_aggregate_offer_range_is_ambiguous() -> None:
    result = read("aggregate_offer.html", "https://price-bazaar.example.com/item/wh-1000xm5")
    failed(result, ReaderReason.AGGREGATE_PRICE_RANGE)


@pytest.mark.parametrize(
    ("aggregate", "expected"),
    [
        ({"lowPrice": "50.00", "highPrice": "50.00"}, 5000),
        ({"lowPrice": "50.00", "offerCount": 1}, 5000),
        ({"price": "50.00", "offerCount": "1"}, 5000),
    ],
)
def test_aggregate_offer_that_is_one_price(aggregate: dict[str, Any], expected: int) -> None:
    html = page(product(offers={"@type": "AggregateOffer", "priceCurrency": "USD", **aggregate}))
    assert ok(read_offer(html, "https://x.example.com/p")) == (expected, None)


@pytest.mark.parametrize(
    "aggregate",
    [
        {"highPrice": "254.99"},
        {"lowPrice": "169.99"},
        {"lowPrice": "169.99", "highPrice": "254.99", "offerCount": 1},
    ],
)
def test_aggregate_offer_high_or_lone_low_price_is_never_the_price(
    aggregate: dict[str, Any],
) -> None:
    html = page(product(offers={"@type": "AggregateOffer", "priceCurrency": "USD", **aggregate}))
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.AGGREGATE_PRICE_RANGE)


def test_aggregate_offer_with_listed_offers_uses_them() -> None:
    aggregate = {
        "@type": "AggregateOffer",
        "priceCurrency": "USD",
        "lowPrice": "169.99",
        "highPrice": "214.99",
        "offers": [
            {"@type": "Offer", "price": "214.99", "seller": {"name": "Market"}},
            {"@type": "Offer", "price": "169.99", "seller": {"name": "Shop"}},
        ],
    }
    html = page(product(offers=aggregate), head='<meta property="og:site_name" content="Shop">')
    url = "https://x.example.com/p"
    result = read_offer(html, url, OfferSelector(first_party=True))
    assert ok(result) == (16999, None)
    assert result.evidence["currency"] == "ld+json[0]#/offers/priceCurrency"
    failed(read_offer(html, url), ReaderReason.AMBIGUOUS_OFFER)


@pytest.mark.parametrize(
    ("price", "reason"),
    [
        (None, ReaderReason.PRICE_MISSING),
        ("0", ReaderReason.PRICE_ZERO),
        (0, ReaderReason.PRICE_ZERO),
        ("169.999", ReaderReason.PRICE_UNPARSEABLE),
        ("-5.00", ReaderReason.PRICE_UNPARSEABLE),
        ("about 20", ReaderReason.PRICE_UNPARSEABLE),
        ("1.299,00", ReaderReason.PRICE_UNPARSEABLE),
        ({"value": 3}, ReaderReason.PRICE_UNPARSEABLE),
    ],
)
def test_unusable_prices(price: Any, reason: ReaderReason) -> None:
    failed(read_offer(page(product(offers=offer(price))), "https://x.example.com/p"), reason)


def test_price_without_currency() -> None:
    html = page(product(offers=offer("10.00", currency=None)))
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.CURRENCY_MISSING)


def test_product_without_offers() -> None:
    failed(read_offer(page(product()), "https://x.example.com/p"), ReaderReason.NO_OFFER)


def test_json_number_prices_are_exact() -> None:
    # 1199.99 and 0.29 are not exact binary floats; the reader never goes through float.
    html = page("""{"@type": "Product", "offers": {"@type": "Offer", "price": 1199.99,
                 "priceCurrency": "USD"}}""")
    assert ok(read_offer(html, "https://x.example.com/p")) == (119999, None)


# Currency -----------------------------------------------------------------------------


def test_non_usd_offer_is_read_and_flagged() -> None:
    result = read("non_usd.html", "https://klangladen.example.de/sony-wh-1000xm5")
    assert ok(result) == (27900, None)
    assert result.observation is not None
    assert result.observation.currency == "EUR"
    assert ReaderFlag.CURRENCY_NOT_USD in result.flags


def test_zero_decimal_currency_minor_units() -> None:
    html = page(product(offers=offer("39800", currency="JPY")))
    result = read_offer(html, "https://x.example.jp/p")
    assert ok(result) == (39800, None)
    assert ReaderFlag.CURRENCY_NOT_USD in result.flags


# Shipping -----------------------------------------------------------------------------


def _shipping_page(*details: Any) -> str:
    return page(product(offers=offer("100.00", shippingDetails=list(details))))


def _rule(value: Any, currency: str | None = "USD", **destination: Any) -> dict[str, Any]:
    rate: dict[str, Any] = {"@type": "MonetaryAmount", "value": value}
    if currency is not None:
        rate["currency"] = currency
    rule: dict[str, Any] = {"@type": "OfferShippingDetails", "shippingRate": rate}
    if destination:
        rule["shippingDestination"] = {"@type": "DefinedRegion", **destination}
    return rule


DEPENDENT = ReaderFlag.SHIPPING_DESTINATION_DEPENDENT
AMBIGUOUS = ReaderFlag.SHIPPING_AMBIGUOUS
HAWAII = _rule("19.99", addressCountry="US", addressRegion="HI")


@pytest.mark.parametrize(
    ("details", "expected", "flag"),
    [
        ([_rule("5.99", addressCountry="US")], 599, None),
        ([_rule(0, currency=None, addressCountry="US")], 0, None),
        ([_rule("5.99", addressCountry={"@type": "Country", "name": "US"})], 599, None),
        ([_rule("5.99", addressCountry="US"), _rule("30", addressCountry="CA")], 599, None),
        ([_rule("5.99")], None, DEPENDENT),
        ([_rule("5.99", addressCountry="US"), HAWAII], None, DEPENDENT),
        ([_rule("9", addressCountry="US", postalCode="02115")], None, DEPENDENT),
        (
            [_rule("5.99", addressCountry="US"), _rule("24.99", addressCountry="US")],
            None,
            AMBIGUOUS,
        ),
        ([_rule("5.99", currency="CAD", addressCountry="US")], None, AMBIGUOUS),
        ([_rule("5.99", currency=None, addressCountry="US")], None, AMBIGUOUS),
        ([_rule("30", addressCountry="CA")], None, None),
    ],
)
def test_shipping(details: list[Any], expected: int | None, flag: ReaderFlag | None) -> None:
    result = read_offer(_shipping_page(*details), "https://x.example.com/p")
    assert ok(result) == (10000, expected)
    if flag is not None:
        assert flag in result.flags
    assert ("shipping" in result.evidence) == (expected is not None)


def test_shipping_does_not_ship() -> None:
    rule = {
        "@type": "OfferShippingDetails",
        "doesNotShip": True,
        "shippingDestination": {"@type": "DefinedRegion", "addressCountry": "US"},
    }
    result = read_offer(_shipping_page(rule), "https://x.example.com/p")
    assert ok(result) == (10000, None)
    assert ReaderFlag.SHIPPING_DOES_NOT_SHIP in result.flags


# Microdata, broken and missing data ---------------------------------------------------


def test_microdata_fallback() -> None:
    result = read("microdata_only.html", "https://renewed.example.com/p/wh-1000xm5")
    assert ok(result) == (14995, 0)
    assert result.method == "microdata"
    assert result.evidence["item"] == "microdata[0]#/offers/price"
    assert result.evidence["shipping"] == "microdata[0]#/offers/shippingDetails/shippingRate/value"
    observation = result.observation
    assert observation is not None
    assert observation.condition == "refurbished"
    assert observation.availability == "in_stock"
    assert observation.identity.gtin == "0027745000041"
    assert observation.identity.attributes["brand"] == "Sony"
    assert observation.identity.title == "Sony WH-1000XM5 (Certified Refurbished)"


def test_microdata_text_price_with_dollar_sign() -> None:
    html = """<div itemscope itemtype="http://schema.org/Product"><span itemprop="name">X</span>
      <div itemprop="offers" itemscope itemtype="http://schema.org/Offer">
      <span itemprop="price">$1,049.00</span><meta itemprop="priceCurrency" content="USD">
      </div></div>"""
    assert ok(read_offer(html, "https://x.example.com/p")) == (104900, None)


def test_json_ld_product_wins_over_microdata() -> None:
    html = page(product(offers=offer("20.00"))).replace(
        "<body></body>",
        '<body><div itemscope itemtype="https://schema.org/Product">'
        '<div itemprop="offers" itemscope itemtype="https://schema.org/Offer">'
        '<meta itemprop="price" content="1.00"><meta itemprop="priceCurrency" content="USD">'
        "</div></div></body>",
    )
    result = read_offer(html, "https://x.example.com/p")
    assert ok(result) == (2000, None)
    assert result.method == "json_ld"


def test_broken_block_does_not_break_the_others() -> None:
    result = read("broken_json_ld.html", "https://budget-beats.example.com/wh-1000xm4")
    assert ok(result) == (9999, None)
    assert ReaderFlag.MALFORMED_JSON_LD in result.flags
    assert result.evidence["item"] == "ld+json[1]#/offers/price"
    assert result.observation is not None
    assert result.observation.availability == "in_stock"


def test_no_structured_data() -> None:
    result = read("no_structured_data.html", "https://plain.example.com/p")
    failed(result, ReaderReason.NO_STRUCTURED_DATA)
    assert result.method is None


def test_structured_data_without_a_product() -> None:
    html = page({"@context": "https://schema.org", "@type": "WebPage", "name": "Speakable"})
    failed(read_offer(html, "https://x.example.com/p"), ReaderReason.NO_PRODUCT)


def test_only_malformed_json_ld() -> None:
    result = read_offer(page('{"@type": "Product",'), "https://x.example.com/p")
    failed(result, ReaderReason.NO_PRODUCT)
    assert ReaderFlag.MALFORMED_JSON_LD in result.flags


# Value mapping ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://schema.org/InStock", "in_stock"),
        ("http://schema.org/InStock", "in_stock"),
        ("InStock", "in_stock"),
        ("schema:LimitedAvailability", "in_stock"),
        ("https://schema.org/OnlineOnly", "in_stock"),
        ("https://schema.org/OutOfStock", "out_of_stock"),
        ("https://schema.org/SoldOut", "out_of_stock"),
        ("https://schema.org/Discontinued", "out_of_stock"),
        ("https://schema.org/PreOrder", "preorder"),
        ("https://schema.org/BackOrder", "preorder"),
        ("https://schema.org/InStoreOnly", "unknown"),
        ("Available now!", "unknown"),
    ],
)
def test_availability_mapping(raw: str, expected: str) -> None:
    result = read_offer(page(product(offers=offer(availability=raw))), "https://x.example.com/p")
    ok(result)
    assert result.observation is not None
    assert result.observation.availability == expected


def test_missing_availability_is_unknown() -> None:
    result = read_offer(page(product(offers=offer())), "https://x.example.com/p")
    ok(result)
    assert result.observation is not None
    assert result.observation.availability == "unknown"
    assert "availability" not in result.evidence


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("https://schema.org/NewCondition", "new"),
        ("UsedCondition", "used"),
        ("https://schema.org/RefurbishedCondition", "refurbished"),
        ("https://schema.org/DamagedCondition", None),
        ("Like new", None),
    ],
)
def test_condition_mapping(raw: str, expected: str | None) -> None:
    result = read_offer(page(product(offers=offer(itemCondition=raw))), "https://x.example.com/p")
    ok(result)
    assert result.observation is not None
    assert result.observation.condition == expected


def test_product_level_condition_is_used_when_offer_has_none() -> None:
    html = page(product(itemCondition="https://schema.org/UsedCondition", offers=offer()))
    result = read_offer(html, "https://x.example.com/p")
    ok(result)
    assert result.observation is not None
    assert result.observation.condition == "used"
    assert result.evidence["condition"] == "ld+json[0]#/itemCondition"


def test_invalid_gtin_is_dropped_and_flagged() -> None:
    html = page(product(gtin13="0027745000011", offers=offer()))
    result = read_offer(html, "https://x.example.com/p")
    ok(result)
    assert result.observation is not None
    assert result.observation.identity.gtin is None
    assert ReaderFlag.GTIN_INVALID in result.flags


@pytest.mark.parametrize(
    ("value", "currency", "expected"),
    [
        ("169.99", "USD", 16999),
        ("169.9", "USD", 16990),
        ("169.990", "USD", 16999),
        ("1,299.99", "USD", 129999),
        ("$5", "USD", 500),
        (Decimal("0.29"), "USD", 29),
        (189, "USD", 18900),
        ("39800", "JPY", 39800),
        ("1.234", "KWD", 1234),
    ],
)
def test_to_minor(value: Any, currency: str, expected: int) -> None:
    assert to_minor(value, currency) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0027745000010", "0027745000010"),
        ("0 027745 00001 0", "0027745000010"),
        ("002774500007", "002774500007"),
        ("01234565", "01234565"),
        ("0027745000011", None),
        ("12345", None),
        ("ABCDEFGHIJKLM", None),
    ],
)
def test_gtin(value: str, expected: str | None) -> None:
    assert gtin(value) == expected


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://Shop.Example.com/p/1/", "https://shop.example.com/p/1"),
        ("https://shop.example.com:443/p/1#reviews", "https://shop.example.com/p/1"),
        ("https://shop.example.com/p?b=2&a=1&utm_source=x", "https://shop.example.com/p?a=1&b=2"),
        ("/p/1", "https://shop.example.com/p/1"),
    ],
)
def test_normalize_url(a: str, b: str) -> None:
    base = "https://shop.example.com/x"
    assert normalize_url(a, base) == normalize_url(b, base)


# Contract conformance -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "url", "selector"),
    [
        ("marketplace_multi_seller.html", MARKETPLACE_URL, OfferSelector(first_party=True)),
        ("strikethrough_list_price.html", STRIKETHROUGH_URL, None),
        ("product_group_variants.html", GROUP_URL + "?color=silver", None),
        ("accessory_block.html", ACCESSORY_URL, None),
        ("microdata_only.html", "https://renewed.example.com/p", None),
        ("broken_json_ld.html", "https://budget-beats.example.com/wh-1000xm4", None),
        ("non_usd.html", "https://klangladen.example.de/sony-wh-1000xm5", None),
        ("graph_references.html", GRAPH_URL, None),
    ],
)
def test_observation_matches_pricing_schema(
    observation_schema: dict[str, Any],
    name: str,
    url: str,
    selector: OfferSelector | None,
) -> None:
    result = read(name, url, selector)
    assert result.observation is not None, result.detail
    validate(result.observation.to_contract(), observation_schema, cls=Draft202012Validator)
    assert all(len(ref) <= 200 for ref in result.evidence.values())


def test_results_are_deterministic() -> None:
    html = fixture("marketplace_multi_seller.html")
    selector = OfferSelector(first_party=True)
    first = read_offer(html, MARKETPLACE_URL, selector)
    assert first == read_offer(html, MARKETPLACE_URL, selector)
