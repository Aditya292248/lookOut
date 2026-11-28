# Reader fixtures

Hand-written, synthetic product pages for `tests/test_reader.py`. They copy the *structure* of real retail pages (which blocks exist, how offers nest, where list prices and variants sit) but contain no real retailer markup, copy or branding. Shop names and domains are made up (`shop.example.com` and similar). Do not paste real page HTML here. Archived real snapshots belong to the evaluation set (roadmap PR 05).

| File | Models |
|---|---|
| `marketplace_multi_seller.html` | One product, four offers: the site's own plus three marketplace sellers, no shipping details (the Best Buy shape in `docs/sources.md` section 3.7). |
| `strikethrough_list_price.html` | A sale with a StrikethroughPrice listed before the sale price, plus a nationwide flat shipping rate. |
| `product_group_variants.html` | A ProductGroup whose first variant is not the one in the page URL, with a group-level AggregateOffer. |
| `accessory_block.html` | A separate accessory Product block before the main product, a nested `isRelatedTo` product and an ItemList carousel. |
| `aggregate_offer.html` | One AggregateOffer with a low-high range and no individual offers. |
| `microdata_only.html` | A microdata product; the only JSON-LD is a breadcrumb. |
| `broken_json_ld.html` | A malformed JSON-LD block, then a valid one wrapped in an HTML comment with a raw newline in a string. |
| `no_structured_data.html` | A price in plain HTML and nothing machine-readable. |
| `non_usd.html` | An offer priced in EUR. |
| `graph_references.html` | One `@graph` joined by `@id` references: WebSite, ItemPage `mainEntity`, Product, Brand, Offer, and an unrelated Product. |
