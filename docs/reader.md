# Structured product-page reader

Status: roadmap PR 11. Code in [`src/lookout/reader/`](../src/lookout/reader/), tests in [`tests/test_reader.py`](../tests/test_reader.py) with synthetic pages in [`tests/fixtures/reader/`](../tests/fixtures/reader/).

```python
from lookout.reader import OfferSelector, read_offer

result = read_offer(html, page_url, OfferSelector(first_party=True))
```

- `result.outcome`: `ok` or `missing_price` (a `ReadOutcome`).
- `result.reason`: a `ReaderReason` when not ok, for example `ambiguous_offer`.
- `result.observation`: an `OfferObservation` (pricing.schema.json) when ok. `to_contract()` gives the schema's JSON.
- `result.evidence`: where each value came from, for example `{"item": "ld+json[2]#/offers/1/price"}`.
- `result.flags`: what was noticed but did not stop the read, for example `list_price_ignored` or `currency_not_usd`.

The reader is a pure function. It does not fetch, follow redirects or read the clock. The caller (PR 12 adapters, PR 16 browser tools) passes the HTML and the final URL, and maps fetch failures to `blocked`, `login_required`, `removed` or `error` itself.

## Choosing the offer

A product page often carries more than one price: a crossed-out list price, other variants, marketplace sellers, and recommended accessories in their own JSON-LD blocks. The reader picks one offer or none. It never takes the first or the lowest.

1. **Structured data.** Every `<script type="application/ld+json">` block that parses is used. A block that does not parse is skipped and flagged (`malformed_json_ld`); it does not affect the others. Microdata is read only when JSON-LD describes no product.
2. **Top-level products.** A product counts only at a block's root, in a root array, in `@graph`, as a WebPage's `mainEntity`, or as an Offer's `itemOffered`. Products nested under another thing (`isRelatedTo`, `isAccessoryOrSparePartFor`, an `ItemList` carousel) are never the page's product. `@id` references are followed across blocks.
3. **Variants.** A product with `hasVariant` contributes its variants' offers. The group's own offers (usually an AggregateOffer across every variant) are ignored (`group_offers_ignored`).
4. **The page's product.** If the selector has `sku`, `gtin`, `mpn` or `url`, those decide (offer first, then variant or product; a group's identifiers are not inherited by its variants). Otherwise, if more than one product or variant remains, the one whose `url` or `@id` (or an offer's `url`) equals the page URL, then the canonical URL, then og:url. Then `mainEntity` or a matching `mainEntityOfPage`. A URL match picks the product, never a seller: every offer of the matched product stays in. Still more than one: `variant_unresolved` (same group) or `ambiguous_product`.
5. **The offer.** Filter by `seller_name`, then `first_party`, then `condition`. Offers that are exactly the same collapse into one. Still more than one: `ambiguous_offer`.
   - First party means the seller's name equals og:site_name or the name of a top-level Organization or WebSite whose URL is on the page's site, or the seller's URL is on the page's site. If no offer names a seller, the page is the seller.
6. **The price.**
   - The offer's `price` and every `priceSpecification` that is not a list price must agree, or the read is `conflicting_prices`. List prices are `priceType` StrikethroughPrice, ListPrice, SRP, MSRP, InvoicePrice and MinimumAdvertisedPrice. They are never used (`list_price_ignored`).
   - Installment, subscription and per-unit specifications (`billingDuration`, `billingIncrement`, `priceComponentType`, `referenceQuantity` other than 1) are skipped.
   - An AggregateOffer that lists its offers is expanded into them. Without listed offers it is a price only when `offerCount` is 1 or `lowPrice` equals `highPrice`. Otherwise it is `aggregate_price_range`. `highPrice` is never the price.
   - Prices are parsed as decimals (JSON numbers never become floats) into the currency's minor unit. A price of zero is `price_zero`, because pages use it for "see price in cart".

## Mapping

| Lookout | From |
|---|---|
| `item` component | The chosen price, `amount_minor` in the offer currency's minor unit. |
| `currency` | `priceCurrency`. Any value is kept; non-USD is flagged `currency_not_usd` and rejected later by the matcher (pricing.md section 5). |
| `shipping` component | Observed only for exactly one rate whose `shippingDestination` is the whole US (no region, postal code or locality). A rule for part of the US, a rule with no destination, several US rates, a rate range, a threshold, another currency or `doesNotShip` make it unknown, with a flag. A rate with no currency counts only if it is 0. Rules for other countries are ignored. No `shippingDetails`: unknown (pricing.md section 5, fail closed). |
| tax, fees | Never read. Embedded data does not carry them. |
| `availability` | InStock, OnlineOnly, LimitedAvailability: `in_stock`. OutOfStock, SoldOut, Discontinued: `out_of_stock`. PreOrder, PreSale, BackOrder, MadeToOrder: `preorder`. Anything else or missing: `unknown`. |
| `condition` | NewCondition, RefurbishedCondition, UsedCondition. DamagedCondition and anything else: unknown. The offer's value wins over the product's. |
| `identity.model_number` | `mpn`, else `model`, split at the first `/`: the core goes here and the suffix becomes `attributes.variant` (pricing.md section 3.2). |
| `identity.gtin` | `gtin14`, `gtin13`, `gtin12`, `gtin8`, `gtin`, if the length and check digit are valid (else dropped, `gtin_invalid`). Not zero-padded. |
| `identity.attributes` | `brand`, `model`, `mpn`, `color`, `size`, `material`, `variant`. |
| `identity.role` | Always `product`, `quantity` 1. See gaps. |

## Evidence references

Every extracted value has an entry in `result.evidence`, keyed by field. A reference is the block and an RFC 6901 JSON Pointer into it:

- `ld+json[2]#/offers/1/price`: the third `application/ld+json` script on the page (counting malformed ones), then the path.
- `microdata[0]#/offers/price`: the first top-level microdata item, converted to the same JSON shape (a property with several values is an array).

When a value was reached through an `@id` reference, the pointer is where the referenced object is written, for example `ld+json[0]#/@graph/5/price`.

## Gaps in `pricing.schema.json`

The schema was not edited. These came up:

1. **`ReadOutcome` has no "ambiguous".** An unresolvable page returns `missing_price` with a `ReaderReason`. That keeps decision 7 (a read that doesn't succeed changes nothing) but merges "no price" with "several prices". PR 13/15 may want the reason stored with the read.
2. **`OfferObservation` has evidence only on price components.** Availability, condition, currency and identity have nowhere to put an `evidence_ref`, so `ReaderResult.evidence` carries them. PR 13 storage should keep that map.
3. **No seller or offer identity on `OfferObservation`.** The seller name, the offer URL and SKU are what make a marketplace offer stable (PR 13 offer IDs). The reader returns the seller and the offer's reference outside the observation.
4. **No `ship_to` input.** `OfferObservation` is defined "for the target's ship_to", but the reader cannot resolve region or postal-code shipping rules without a ZIP-to-state table, so any sub-national rule makes shipping unknown. Adding a `ship_to` parameter is a PR 12 decision.
5. **`role` is not decided.** Embedded data says "Product" for headphones and ear pads alike. The reader reports `product` and leaves accessory detection to the identity rules (an accessory's own model number mismatches). Deciding `accessory`, `bundle` or `multipack` from page structure is still open (pricing.md defers it to PR 11/12).
6. **`open_box` and used grades.** schema.org has no open-box condition or grade, so structured data never produces them. Store-specific labels stay with PR 12.
