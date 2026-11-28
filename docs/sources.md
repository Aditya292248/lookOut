# Source qualification

Status: roadmap PR 03. This page applies to the first category, consumer headphones in the US. The running example is a Sony WH-1000XM5, used is fine, with a cap of $200 on `item+shipping`.

**Not legal advice.** The access-basis notes below paraphrase public terms as an engineer read them on the verification date. They help decide what to build first. Each operator who runs Lookout accepts each source's terms under their own account. Before relying on a source, read its current terms yourself.

Verification date: **2026-11-28**. Every claim is tagged:

- **[live]**: observed today in a real response (an API call, a product page, or a terms page loaded in a browser).
- **[docs]**: read today in the source's official documentation or terms, but not exercised.
- **[archived]**: read in a recent web-archive copy, because the live page refused automated fetches.
- **[unverified]**: from memory or a third-party summary. Treat it as a lead, not a fact.

## 1. What a source must provide

From [`pricing.md`](pricing.md) and [`contracts.md`](contracts.md), a source adapter (PR 12) or the structured reader (PR 11) has to produce an `Observation` with these parts:

| Capability | What it means | What fails closed if it's missing |
|---|---|---|
| **Discovery** | Find new listings for a target (search by text, GTIN or model). This backs `search_source` for agents and the incremental new-listing search (PR 17). | Nothing is found, but nothing wrong is reported either. |
| **Refresh** | Re-read one known offer by its ID or URL, cheaply and often. It must tell a confirmed removal apart from a failed read. | Stale observations. A failed read must never become a stock or removal event. |
| **Price incl. shipping to a US ZIP** | The item price plus shipping to the target's `ship_to` ZIP, or a national flat rate. Tax as displayed, if any. | `shipping_unknown`, so the offer can't qualify on `item+shipping` (the default). |
| **Stock and condition** | Availability, plus a condition and used grade that map onto section 4 of `pricing.md`. | `availability_unknown`, `condition_unknown`. |
| **Access basis** | A documented, permitted way to do all of the above for automated price monitoring, under credentials the operator brings. | The source isn't used. |

Lookout is open source and self-hosted. That rules out any design where the project holds a shared key or redistributes data: **each operator registers their own credentials**. A source whose terms only work for a single licensed business, or that bans price alerts outright, doesn't fit.

## 2. Recommendation

**Primary: eBay Browse API. Fallback: Reverb API.**

**Why eBay is primary**

- It is the deepest US source of used WH-1000XM5 listings, and it also carries new, open-box and refurbished stock.
- It is an official REST API, not scraping.
- **It is the only candidate that returns shipping cost for a specific US ZIP.** You pass the ZIP in the `X-EBAY-C-ENDUSERCTX` header. Every other source gives a national or regional rate at best.
- It has numbered condition IDs with used grades (Like New, Very Good, Good, Acceptable). These map directly onto `pricing.md` section 4.
- Its terms allow showing listings to end users. They require fresh data (no more than 6 hours old, or disclose the age). They don't ban price alerts.

**Why Reverb is the fallback**

- It is an official API, and it worked today without any approval step. Search and single-listing refresh both returned price, a per-region shipping rate, a condition grade and the listing state.
- It covers new, used (graded Mint through Poor) and B-stock (open box).
- Its terms permit reasonable apps built by any registered user with a personal token. They require an attribution notice and a link back to the listing. They don't mention price alerts.
- It is run by a different company from eBay, so losing eBay access doesn't take both sources down.
- Its weaknesses:
  - Volume is low: 46 WH-1000XM5 listings today, about half of them new from dealers.
  - Shipping is quoted per region ("continental US"), not per ZIP.

**The main risk, and what to do about it**

eBay's Buy APIs page says production use is a Limited Release for eBay partners. You apply through the eBay Partner Network, and approval depends on your business model [live, see 3.1]. That means **each operator needs their own eBay approval**, and approval isn't guaranteed. So:

- PR 12 (first live source adapter) can start on **Reverb**, which needs no approval, while the user's eBay production application is pending (open item O1).
- If eBay approves, eBay becomes the primary adapter as planned.
- If eBay refuses, Reverb stays primary, and Best Buy's Products and Open Box APIs (section 3.3) become the second source for new and open-box stock.

**PR 03 acceptance status: partial.** The roadmap asks for the primary and the fallback to be verified. Reverb, the fallback, was verified live. eBay, the primary, is verified from its docs and terms only, and stays unverified until open items O1 and O2 pass. If O2 fails, Reverb becomes the verified primary and eBay drops to "later".

**Why not the others**

- **Rejected: Amazon and Walmart.** Their affiliate terms explicitly ban price tracking and price alerts. Walmart's affiliate API also isn't issuing new keys.
- **Rejected: Back Market, Swappa, Mercari, Facebook Marketplace, OfferUp and Target.** None has a buyer API, and the terms we could read ban scraping.
- **Later: Best Buy.** It is good for new and open-box stock, but it has no used stock and no per-ZIP shipping.
- **Later: retailer product pages read through JSON-LD.** This route only covers URLs the user submits, it can't do discovery, and it seldom gives shipping.

## 3. Sources

### 3.1 eBay Browse API (verdict: primary)

**What it offers.** New (condition 1000), open box ("New other", 1500), refurbished (2000–2030, 2500) and used (2750 Like New, 3000, 4000 Very Good, 5000 Good, 6000 Acceptable), from many sellers [docs]. Auctions are excluded by default; filter to `buyingOptions:{FIXED_PRICE}`.

**Access method.** Official REST API. OAuth2 client credentials, application token, scope `https://api.ebay.com/oauth/api_scope`, marketplace header `X-EBAY-C-MARKETPLACE-ID: EBAY_US` [docs: OpenAPI spec v1.20.4].

| Capability | Supported | How | Gaps |
|---|---|---|---|
| Discovery | Yes | `GET /buy/browse/v1/item_summary/search`. Takes `q` (up to 100 characters), or `gtin` / `epid` (these can't be combined with `q`), plus `category_ids`. Filters: `conditionIds:{…}`, `buyingOptions:{FIXED_PRICE}`, `price:[..200]` with `priceCurrency:USD`, `deliveryCountry:US`, `deliveryPostalCode:<ZIP>` (returns only items that ship to that ZIP), `itemLocationCountry:US`. `sort=price` sorts on price plus shipping. Up to 200 results per page, 10,000 in total [docs]. | Shipping in search results is an estimate. Lookout re-reads every candidate through refresh before matching. |
| Refresh | Yes | `GET /buy/browse/v1/item/{item_id}`, or `get_item_by_legacy_id` (which needs `legacy_variation_id` for multi-variation listings). `fieldgroups=COMPACT` returns only the fields that change, such as price and availability [docs]. | eBay's docs don't say which error code an ended item returns. A 404 / `11001` also covers malformed IDs and sandbox/production mix-ups [unverified]. PR 12 must treat `itemEndDate` in the past as a confirmed removal (`removed`). A bare 404 is `error`, a failed read that changes nothing, never a removal on its own. (`not_found` is a source-tools access outcome, not a `ReadOutcome`.) |
| Price + shipping to ZIP | Yes, per ZIP | Send `X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DUS%2Czip%3D<ZIP>` (URL-encoded). `price` is the item price excluding shipping. `shippingOptions[]` gives `shippingCost`, `shippingCostType` (`FIXED` or `CALCULATED`) and `shipToLocationUsedForEstimate`. For calculated-shipping listings, `shippingOptions` is returned **only** when the header is present [docs]. | Shipping is `observed` only when the header was sent and `shipToLocationUsedForEstimate.postalCode` equals `ship_to`. Otherwise it is `unknown`, **even for `FIXED`**: sellers can set different fixed rates for AK, HI and PR, or exclude locations, so a fixed rate isn't destination-independent. `taxes[]` gives a jurisdiction and percentage, not an amount, so tax stays `unknown` until PR 23. Local-pickup-only listings: shipping `unknown`. |
| Stock + condition | Yes | `estimatedAvailabilities[].estimatedAvailabilityStatus`: `IN_STOCK`, `LIMITED_STOCK`, `OUT_OF_STOCK`. Also `conditionId`, `condition` and `conditionDescription` [docs]. | `availabilityThreshold` is fixed at 10, so the quantity is coarse (not needed here). Proposed mapping, decided in PR 12: 1000 → `new`; 1500 → `open_box`; 1750 (new with defects) → `condition_unknown`; 2000–2500 → `refurbished`; 2750 → `used`/`like_new`; 3000 → `used` with no grade; 4000/5000/6000 → `used` `very_good`/`good`/`acceptable`; 7000 → `for_parts`. |

**Access basis.**

- API License Agreement: https://developer.ebay.com/join/api-license-agreement [live, loaded in a browser; automated fetches got 403].
  - You may show publicly available eBay content to promote eBay and let your users search and browse listings.
  - Content that is no longer public must be deleted.
  - eBay content must not be mixed with non-eBay content. It must be "visually isolated" from third-party listings.
  - Displayed listing data may be at most six hours older than eBay's site, and other content at most 24 hours. Otherwise you must disclose how stale it is.
  - eBay's written permission is needed to derive site-wide statistics and similar data.
  - Seller arbitrage and automatic repricing against other sites are banned.
  - eBay can suspend access for any use it considers against its business interests.
  - The AI and model-training bans found in the agreement are written for "Restricted APIs" (market trends, pricing strategy, AI outputs). Browse doesn't appear to be one of those, but this is a reading, not a confirmation.
  - The agreement doesn't specifically mention price alerts to end users.
- Buy APIs requirements: https://developer.ebay.com/api-docs/buy/static/buy-requirements.html [live].
  - Many Buy APIs are Limited Release.
  - Production use is for eBay partners. You apply through the eBay Partner Network, sign contracts, and approval isn't guaranteed.
  - Sandbox is open to everyone.
- Call limits: Browse gets 5,000 calls per day. More is available through eBay's Application Growth Check [archived 2026-07-22, https://developer.ebay.com/develop/get-started/api-call-limits].
- robots.txt (https://www.ebay.com/robots.txt) [docs]:
  - `Disallow: /sch/` (search).
  - There is no blanket `/itm/` disallow.
  - The comments in the file forbid automated access without permission.
  - Not relevant here: Lookout reads eBay only through the API. eBay's search page returned 403 today both to curl and to a real browser [live].

**Constraints this places on later PRs**

- PR 17: refresh displayed eBay offers at least every 6 hours. Otherwise, show the observation age, which `get_matches` freshness already carries.
- PR 13: delete eBay content from offer history once the listing is no longer public. Keep only Lookout's own derived facts: the ID, the timestamps, and the decision.
- PR 22: offer grouping must keep eBay offers labeled as eBay and visually separate. Don't merge them into one cross-site listing.
- PR 05: frozen evaluation snapshots of eBay listings conflict with the deletion rule. Use synthetic or Reverb inputs for eBay-shaped test cases, or get permission.

### 3.2 Reverb API (verdict: fallback)

**What it offers.** Mainly music gear, but it does carry consumer headphones. Today a search for "sony wh-1000xm5" returned **46 live listings** [live]:

- New listings from dealers, $398–$454 with free continental-US shipping.
- Used listings graded Mint, Excellent and Very Good, $110–$330 plus $10–$24 shipping.

Three of the first ten results would meet the $200 `item+shipping` cap once the regional shipping rule below is adopted: $110 + $10.86, $120 + $12.86 and $144 + $10.00.

**Access method.** Official REST API, `https://api.reverb.com/api`, using these headers:

- `Accept: application/hal+json`
- `Accept-Version: 3.0`
- `X-Display-Currency: USD`
- `Authorization: Bearer <personal access token>`, with scope `public`

Today's read-only requests worked **without a token** [live]. Lookout should still require one, because the API terms bind registered developers.

| Capability | Supported | How | Gaps |
|---|---|---|---|
| Discovery | Yes | `GET /api/listings?query=<text>&per_page=…`. `X-Shipping-Region: US_CON` limits results to listings that ship to the continental US. There are also condition and price filters [live for `query` and the header; others docs/unverified]. Each listing has `make` and `model` fields (`Sony`, `WH-1000XM5`) and a `comparison_shopping_page_id` [live]. | No GTIN (`upc_does_not_apply`), so identity relies on model plus attributes. Many listings are dealer bundles, which go through the bundle rules in `pricing.md` 3.3. |
| Refresh | Yes | `GET /api/listings/{id}` returned the full listing [live]. A non-existent ID returned 404 [live]. | A 404 is `error`, a failed read that changes nothing. Only `state.slug` = `sold`/`ended` is a confirmed removal (`removed`; the slugs are to be confirmed in PR 12). |
| Price + shipping to ZIP | Regional, not per ZIP | `price.amount_cents` and `buyer_price.amount_cents` (equal on the listing checked), `listing_currency` (`USD`); `tax_included: false`. `shipping.rates[]` gives `region_code` (for example `US_CON`), `rate.amount_cents`, `carrier_calculated` and `destination_postal_code_needed` [live]. | Which of `price` and `buyer_price` checkout charges is unconfirmed. PR 12 must check, and record the one checkout charges when they differ (likely `buyer_price`). **Proposed extension to `pricing.md` section 5, which today covers only a *national* flat rate:** a `US_CON` rate is the same for every continental-US ZIP, so it would count as `observed` for those ZIPs. PR 12 must add this rule to `pricing.md` (with a ZIP → state table) before relying on it; until then, Reverb shipping is `unknown`. The rate never applies to AK, HI, PR or military ZIPs: shipping there is `unknown` unless the listing has a matching region. If `carrier_calculated` or `destination_postal_code_needed` is true, shipping is `unknown`. No per-ZIP quote endpoint was found (open item O3). Tax is collected at checkout, so it's `unknown` until PR 23. |
| Stock + condition | Yes | `state.slug` (`live` …), `inventory`, and `condition.slug`/`display_name`: brand-new, mint, excellent, very-good, good, fair, poor, non-functioning, b-stock [live for live, very-good, mint, excellent, brand-new; the rest docs/unverified]. | Proposed mapping, decided in PR 12. Reverb has six used grades and Lookout has four, so the mapping **rounds down, never up**: brand-new → `new`; b-stock → `open_box`; mint → `used` `like_new`; excellent → `used` `very_good`; very-good → `very_good`; good → `good`; fair and poor → `acceptable`; non-functioning → `for_parts`. `has_inventory` was `false` on a live single-unit listing, so don't use it for stock. |

**Access basis.**

- Reverb APIs and Apps Terms of Use: https://reverb.com/legal/reverbcom-api-terms-of-use [live, loaded in a browser].
  - **The licence:**
    - It is personal, non-transferable and revocable, for building apps.
    - Reasonable commercial use is allowed.
    - The default limit is 10,000 calls per day. The developer docs give a separate read limit of 2,000 per minute (https://www.reverb-api.com/docs/rate-limiting-and-terms-of-service) [docs].
  - **What you must do:**
    - Link back to the Reverb listing.
    - Show a contact email.
    - Publish your own terms and privacy policy.
    - Display a notice that the app "uses the Reverb API but is not endorsed" by Reverb.
  - **What you must not do:**
    - Cache content beyond reasonable periods needed to provide the service.
    - Use the API to compete with Reverb.
    - Use it primarily to drive traffic away from Reverb.
    - Use Reverb content for analytics or machine learning without authorization.
    - Collect personal data about members.
    - Scrape the website.
  - The terms don't mention price monitoring or alerts.
- robots.txt (https://reverb.com/robots.txt) [docs]: only `/api/my/`, a few `/api/listings/*/…` sub-resources and `/item/*/offers/new` are disallowed. Not relevant to API use.

**Constraints this places on later PRs**

- PR 25 and PR 28: show the Reverb notice in the operator UI and in the docs.
- PR 05: evaluation snapshots of Reverb content are a grey area under the analytics/ML clause. Keep the snapshots small and local, or ask Reverb.
- Don't store seller names beyond what the evidence needs. The terms protect member personal data.

### 3.3 Best Buy Products API and Open Box API (verdict: later)

**What it offers.** New stock, plus open box graded "excellent" and "certified" [docs]. Refurbished and pre-owned are possible through the `condition` and `preowned` fields [docs], but there is no used peer marketplace. The bestbuy.com product page now also lists third-party marketplace sellers (see 3.7).

**Access method.** Official REST API with an API key [docs: https://bestbuyapis.github.io/api-documentation/, which developer.bestbuy.com/documentation redirects to].

| Capability | Supported | How | Gaps |
|---|---|---|---|
| Discovery | Yes | `/v1/products(search=…&manufacturer=sony)`, or by `upc` / `modelNumber`. Open box: `/beta/products/openBox(categoryId=…)` or `(sku in(…))` [docs]. | Best Buy's catalog only. |
| Refresh | Yes | `/v1/products/{sku}.json`; open box via `/beta/products/{sku}/openBox` [docs]. | `active=false` means the product left the catalog. The Open Box API is still under `/beta/`. |
| Price + shipping to ZIP | National only | `salePrice`, `regularPrice`, `shippingCost` (the "lowest shipping cost"), `freeShipping`, `shippingLevelsOfService[].unitShippingPrice` [docs]. | No per-ZIP shipping. The only ZIP-aware endpoints are store lookups. A national flat rate counts as observed, but whether `shippingCost` really is destination-independent must be confirmed in PR 12. The open-box offers have no shipping fields. |
| Stock + condition | Partly | `onlineAvailability`, `orderable`, `condition`, `preowned`; open-box `offers[].condition` [docs]. | Open-box results don't include availability fields. `orderable` values aren't documented. |

**Access basis.**

- API Terms of Use: https://developer.bestbuy.com/legal, last updated 2021-02-23 [docs].
  - Content may be stored temporarily, for no more than 72 hours.
  - All content must be attributed to Best Buy, with the Best Buy logo on every screen that shows API data, and no more prominent than your own branding.
  - No sublicensing, redistribution, or third-party access to the API.
  - You may not use the API to help third parties analyse Best Buy pricing.
  - Nothing harmful to Best Buy's interests.
  - The limit is 50,000 calls per day and 5 per second; over the limit you get a 403.
  - A personal price-watch for the operator's own use isn't explicitly addressed.
- Key issuance: a Best Buy developer post reportedly stopped issuing keys to free email domains such as Gmail, tying keys to a company [unverified; the post returned 403]. That would block many self-hosting individuals.
- robots.txt (https://www.bestbuy.com/robots.txt) [docs]: product pages under `/site/` are allowed for `*`, apart from specific sub-paths. There is no crawl-delay. Model-training crawlers are disallowed.

**Why later.** It is the likeliest place to find a **new** WH-1000XM5 under $200: the page showed $169.99 today [live]. But the v1 example asks for used, and it offers no ZIP shipping. The logo and 72-hour rules are workable. Pick it up when the fallback needs new-stock coverage, or after O4 confirms who can get a key.

### 3.4 Amazon Creators API, formerly PA-API 5.0 (verdict: rejected)

**What it offers.** New and used offers on Amazon.

**Access method.** PA-API 5.0 is retired. Its documentation now redirects to a deprecation notice, and PA-API calls get HTTP 403. The replacement, the Creators API, uses OAuth2 client credentials with scope `creatorsapi::default` [docs: https://affiliate-program.amazon.com/creatorsapi/docs/en-us/paapiv5-deprecation].

| Capability | Supported | Gaps |
|---|---|---|
| Discovery | Yes (SearchItems) | |
| Refresh | Yes (GetItems, 10 ASINs per call) | |
| Price + shipping to ZIP | Item price only | No shipping cost and no delivery information are documented in OffersV2. Shipping would always be `unknown` [docs]. |
| Stock + condition | Partly | The `condition` filter accepts only `Any` or `New`, so there is no used-only filter [docs]. |

**Access basis.**

- Eligibility: an Associates account plus 10 qualifying sales in the past 30 days. Access lapses after 30 days with no sales [docs: https://affiliate-program.amazon.com/creatorsapi/docs/].
- Associates Program Policies (https://affiliate-program.amazon.com/help/operating/policies) [docs]:
  - Content may be cached for at most 24 hours.
  - Prices refreshed less often than hourly need an "as of" timestamp.
  - Content may be used only to drive traffic to Amazon.
  - No client-side apps.
  - The participation requirements say a participating site "must not have price tracking and/or price alerting functionality" (§6(y)).
- robots.txt (https://www.amazon.com/robots.txt) [docs]: `/dp/` pages are allowed, but `/gp/offer-listing/` (other sellers' offers) is disallowed.
- Live check: `/dp/B09XS7JWHH` returned a captcha page to a plain HTTP client [live].

**Why rejected.** The policies ban price alerts, which is Lookout's purpose. The sales requirement also excludes most self-hosters, and no shipping data is available.

### 3.5 Walmart affiliate API and Marketplace API (verdict: rejected)

**What it offers.** Walmart.com new stock, plus "Restored" (refurbished) and marketplace sellers, including open box. A search today showed open-box and "Restored" WH-1000XM5 listings [live].

**Access method.** Affiliate Product Lookup and Search API on walmart.io, signed with RSA headers (`WM_CONSUMER.ID`, `WM_SEC.AUTH_SIGNATURE`, …) [unverified]. The walmart.io docs are rendered by JavaScript and couldn't be read. A third-party integration doc says Walmart no longer issues new affiliate API keys [unverified: https://ce-docs.keywordrush.com/modules/affiliate/walmart]. The Marketplace API is for sellers managing their own items, so it isn't usable here [docs: https://developer.walmart.com/us-marketplace/docs/item-search-for-the-walmart-catalog].

| Capability | Supported | Gaps |
|---|---|---|
| Discovery | Yes (affiliate Search), if a key can be had | No new keys are being issued. |
| Refresh | Yes (affiliate Product Lookup) | Same. |
| Price + shipping to ZIP | `salePrice`, `standardShipRate` [unverified] | No ZIP-specific shipping. |
| Stock + condition | `stock` text values [unverified] | No reliable condition field. |

**Access basis.**

- Walmart affiliate operating agreement (https://affiliates.walmart.com/terms, updated June 2026) [docs]:
  - §3(a) bans price tracking and price alert functionality, scraping, and redistributing the data feed.
  - §13 requires prices to be updated within 24 hours of a change.
  - Links must be affiliate links.
- robots.txt (https://www.walmart.com/robots.txt) [docs]: `/ip/` product pages are allowed, `/search` is disallowed.

**Why rejected.** Price alerts are banned and no new keys are being issued. The product page route is covered in 3.7.

### 3.6 Used marketplaces without an API (verdict: rejected)

| Site | What it offers | Buyer API | Terms and robots.txt |
|---|---|---|---|
| **Back Market** | Refurbished only. For headphones the grades are just Excellent and Good [docs: https://help.backmarket.com/hc/articles/360026656634]. | None. The API at https://api.backmarket.dev/ is for approved sellers [docs]. | The US terms page couldn't be found (404). A UK pro-terms page bans scraping robots [unverified]. robots.txt disallows `*/search` and `/en-us/*.html` but allows `/en-us/p/…` [docs]. Our search request got a bot-challenge page (403) [live]. |
| **Swappa** | Used, peer to peer, with listing approval. It carries the WH-1000XM5 [unverified, search snippets]. | None found. | The terms and policies pages returned 403 to automated fetches, so they weren't read. robots.txt disallows only `/cgi-bin/` [docs]. |
| **Mercari US** | Used, peer to peer. | None. | Its prohibited-conduct rules ban robots, crawlers and scrapers [unverified, https://www.mercari.com/help_center/article/341]. |
| **Facebook Marketplace** | Used, local. | None. | robots.txt is `Disallow: /` for `*`, and automated collection needs written permission [docs]. |
| **OfferUp** | Used, local. | None. | robots.txt disallows `/search` and query filters [docs]. |

**Why rejected.** None has a buyer API, so the only route is scraping. Where the terms could be read, they forbid it. Swappa is the one worth revisiting: if its terms turn out to allow automated reading of public listing pages, the PR 11 reader could handle it (open item O5).

### 3.7 Retailer product pages read through JSON-LD (verdict: later, for user-submitted URLs only)

This is the "URL-based `track_target`" path from PR 08 and PR 11. The user hands Lookout a product URL, and the structured reader extracts the selected offer from embedded schema.org data. This path does no discovery, so it never replaces an API source.

| Page | Fetch today | JSON-LD Offer | Price | Shipping to ZIP | Stock + condition | Terms posture |
|---|---|---|---|---|---|---|
| Best Buy `/site/…/6505727.p` | Plain HTTP client: no response (timeout). Real browser: 200, redirected to the new `/product/…/J7XSRH5CXG` URL [live]. | **Yes.** `Product` with `model: WH1000XM5/B`, `sku`, brand, and **4 `Offer`s**: Best Buy $169.99 plus three marketplace sellers ($214.99–$254.99). No GTIN [live]. | Yes, per offer [live]. | **No** `shippingDetails` → `shipping_unknown` [live]. | `availability` InStock and `itemCondition` NewCondition on each offer [live]. | robots.txt allows product pages. The API terms don't cover page reads. Bot protection blocks plain HTTP clients. |
| Walmart `/ip/…` | Plain HTTP client: 200 [live]. | **No.** The only JSON-LD is a `WebPage` "speakable" block. Price, `availabilityStatus`, `conditionType`, seller and a `shippingOption` with `shipPrice` are in the `__NEXT_DATA__` app state, keyed to a ZIP Walmart inferred from the requester [live]. | Only in app state. | Only for the inferred ZIP. Lookout can't set a ZIP without a session, so it's `unknown`. | Only in app state. | The affiliate terms ban scraping (3.5). robots.txt allows `/ip/`. |
| Amazon `/dp/…` | Captcha page [live]. | Not reached. | | | | Rejected (3.4). |
| B&H, Crutchfield | 403, "Just a moment…" bot challenge [live]. | Not reached. | | | | robots.txt allows B&H product pages [docs]. Terms not read. |
| Sony Store (electronics.sony.com) | 403 [live]. | Not reached. | | | | Not read. |
| Target | The search page returned 200 but is rendered client-side [live]. | Not checked: the terms rule it out. | | | | Target's terms ban scraping and unapproved automated or "agentic" tools [unverified, search snippet of https://www.target.com/terms]. robots.txt allows `/p/` [docs]. Rejected. |

**Findings for PR 11 and PR 16**

- A JSON-LD `Product` can carry **several `Offer`s from different sellers** (Best Buy above). The reader must choose the offer for the seller and condition of the tracked listing, never "the first price" or "the lowest price".
- Of the retailer pages checked, Best Buy was the only one with a usable JSON-LD Offer, and it had no shipping data. On the default `item+shipping` basis, these offers fail closed as `shipping_unknown` until PR 11/12 model a retailer's published flat-rate or free-shipping policy as an observed fact (deferred in `pricing.md`).
- Most retailers block plain HTTP clients. These reads need the browser runtime (PR 16) and per-domain policy (PR 10). A blocked read must stay `blocked`.

## 4. Capability matrix

| Source | Access | Discovery | Refresh | Price + shipping to ZIP | Stock | Condition / used grade | Access basis | Verdict |
|---|---|---|---|---|---|---|---|---|
| eBay Browse API | Official API, OAuth app token | Yes: text, GTIN, ePID, condition, price and ships-to-ZIP filters | Yes: `getItem`, `COMPACT` | **Yes, per ZIP** via `X-EBAY-C-ENDUSERCTX`; `unknown` without it | Yes | Yes: condition IDs with used grades | API licence allows display. Data at most 6 h stale or disclosed. No mixing with other sources. Production needs EPN approval per operator. | **Primary** |
| Reverb API | Official API, personal token (worked without one today) | Yes: text, region, condition | Yes: `/listings/{id}` | Regional flat rate (`US_CON`): observed for continental-US ZIPs once `pricing.md` adopts the proposed regional rule; calculated → `unknown` | Yes: `state` | Yes: Mint…Poor, B-stock | API terms allow reasonable apps. Attribution notice, link back, reasonable caching, no ML. | **Fallback** |
| Best Buy Products + Open Box API | Official API, key | Yes | Yes | National only | Yes; open box partial | New, open box, refurbished; no used | Terms: 72 h caching, logo, no third-party price analysis. Key may need a company email. | Later |
| Best Buy product pages (JSON-LD) | Public page, browser | No | Yes (browser) | No → `unknown` | Yes | New only (on this page) | robots.txt allows; heavy bot protection | Later (URL tracking, PR 11) |
| Amazon Creators API (PA-API 5 retired) | Affiliate API | Yes | Yes | No shipping data | Yes | `Any` / `New` only | Bans price tracking and alerts; ongoing sales requirement | Rejected |
| Walmart affiliate API | Affiliate API | Yes | Yes | National rate only | Yes | Weak | Bans price tracking and alerts; no new keys | Rejected |
| Walmart product pages | Public page | No | App-state only | Inferred ZIP only → `unknown` | App-state only | App-state only | No Product JSON-LD; affiliate terms ban scraping | Rejected |
| Back Market | Seller API only | No | No | No | No | Excellent / Good | Scraping banned (UK terms); bot challenge | Rejected |
| Swappa | None | No | No | No | No | Used | Terms not readable | Rejected (revisit, O5) |
| Mercari, Facebook Marketplace, OfferUp | None | No | No | No | No | Used | Scraping banned or robots.txt disallows | Rejected |
| Target | None | No | No | No | No | New | Terms ban scraping and agentic tools | Rejected |
| B&H, Crutchfield, Sony Store pages | Public page | No | Not reached (403) | Not reached | Not reached | New | Terms not read; bot challenge | Later (PR 11, if terms allow) |

## 5. What was verified and how

**Observed live on 2026-11-28:**

- **Reverb API, without a token:**
  - `GET https://api.reverb.com/api/listings?query=sony%20wh-1000xm5&per_page=10` with `X-Shipping-Region: US_CON` returned 200, 46 results, and listing fields for price, shipping rates by region (with the `carrier_calculated` flag), condition, state and make/model.
  - `GET /api/listings/101416111` returned 200 with the full listing.
  - `GET /api/listings/1` returned 404.
- **Best Buy product page, in a real browser:** a `Product` JSON-LD with four `Offer`s (price, InStock, NewCondition, seller), no `shippingDetails` and no GTIN. A plain HTTP client timed out.
- **Walmart `/ip/` page, plain HTTP client:** 200. No Product JSON-LD. Offer data is only in `__NEXT_DATA__`, tied to a ZIP inferred from the requester.
- **Blocked:**
  - Amazon `/dp/`: captcha.
  - B&H and Crutchfield: Cloudflare challenge (403).
  - Sony Store: 403.
  - Back Market search: challenge page (403).
  - eBay search page: 403, both to curl and to the browser.
- **Terms pages loaded in a browser:**
  - eBay API License Agreement (the display, staleness, mixing and arbitrage clauses).
  - eBay Buy APIs Requirements (Limited Release, EPN application).
  - Reverb APIs and Apps Terms of Use (all clauses cited).

**Read in docs today but not exercised:**

- eBay Browse OpenAPI spec v1.20.4 and the Browse guide (the ZIP header).
- eBay condition ID table.
- Best Buy API docs and `/legal`.
- Amazon Creators API docs and Associates policies.
- Walmart affiliate agreement and Marketplace API docs.
- Reverb rate-limit docs.
- robots.txt for eBay, Best Buy, Amazon, Walmart, Reverb, Back Market, Swappa, Mercari, Facebook, OfferUp, Target and B&H.

**Archived copies only:** eBay API call limits (snapshot of 2026-07-22).

**Unverified:**

- Best Buy's key restriction to company emails.
- The Walmart affiliate API's fields, its auth, and that it has stopped issuing new keys.
- The scraping terms of Swappa, Back Market (US), Mercari and Target.
- The eBay error code for ended items.

**Not verified at all, because each needs an account:** any eBay production call (O1, O2), a Best Buy API call (O4), and any Amazon or Walmart API call (rejected, so not pursued).

## 6. Open items for the user

No accounts were created and no terms were accepted while preparing this page. Each item below needs the user. Credentials must be read from an environment variable or from `%USERPROFILE%\.lookout\<source>.key`. Never paste them into chat, and never commit them.

**O1. eBay production access (blocks eBay as primary).**

1. Create an eBay developer account at https://developer.ebay.com and a **production** keyset (Client ID and Client Secret).
2. Apply for Buy API production access through the eBay Partner Network, as described on the Buy APIs Requirements page. Use case: a self-hosted watch that searches and re-reads fixed-price listings for one user, and links each alert to the eBay listing.
3. Approval may require contracts and isn't guaranteed.
4. Store the credentials as `LOOKOUT_EBAY_CLIENT_ID` and `LOOKOUT_EBAY_CLIENT_SECRET`, or in `%USERPROFILE%\.lookout\ebay.key` (two lines: client ID, then client secret).

**O2. eBay verification request, once O1 has a keyset.**

1. Mint an application token: `POST https://api.ebay.com/identity/v1/oauth2/token`, with HTTP Basic `client_id:client_secret` and the body `grant_type=client_credentials&scope=https%3A%2F%2Fapi.ebay.com%2Foauth%2Fapi_scope`.
   - Expect `access_token`, `expires_in` (about 7200) and `token_type`.
2. Make one search call:

   ```
   GET https://api.ebay.com/buy/browse/v1/item_summary/search?q=sony%20wh-1000xm5&filter=buyingOptions:%7BFIXED_PRICE%7D,conditionIds:%7B2750%7C3000%7C4000%7C5000%7D,deliveryCountry:US,price:%5B..200%5D,priceCurrency:USD&limit=5
   Authorization: Bearer <token>
   X-EBAY-C-MARKETPLACE-ID: EBAY_US
   X-EBAY-C-ENDUSERCTX: contextualLocation=country%3DUS%2Czip%3D<ship_to ZIP>
   ```

   - **Expect 200** with `itemSummaries[]`. Each entry has `itemId`, `price.value`/`currency`, `shippingOptions[].shippingCost.value` and `shippingCostType`, `condition`/`conditionId`, and `itemWebUrl`.
   - **An access-denied error** means the keyset lacks Buy API production access. Record that and fall back to Reverb as primary.
   - Optionally, call `GET /buy/browse/v1/item/{itemId}` with the same headers. Check that `shippingOptions[].shipToLocationUsedForEstimate.postalCode` equals the ZIP you sent, and that `estimatedAvailabilities[]` is present.

**O3. Reverb token and per-ZIP shipping.**

1. Create a personal access token with scope `public` under Reverb account settings, then API & Integrations. Store it as `LOOKOUT_REVERB_TOKEN` or in `%USERPROFILE%\.lookout\reverb.key`.
2. Verify with `GET https://api.reverb.com/api/listings?query=sony%20wh-1000xm5` and `Authorization: Bearer <token>`. Expect the same fields as the unauthenticated call above.
3. Open questions for PR 12:
   - Does Reverb expose a per-postal-code shipping quote for `carrier_calculated` listings? Until it does, those listings have `shipping_unknown`.
   - Which of `price` and `buyer_price` does checkout charge when they differ?

**O4. Best Buy key eligibility (only when Best Buy is picked up).**

- Confirm whether developer.bestbuy.com still issues keys to individuals with free email domains.
- If it does, store the key as `LOOKOUT_BESTBUY_KEY` or in `%USERPROFILE%\.lookout\bestbuy.key`.
- Verify with `GET https://api.bestbuy.com/v1/products(sku=6505727)?format=json&show=sku,name,modelNumber,salePrice,shippingCost,freeShipping,onlineAvailability,condition&apiKey=<key>`. SKU 6505727 is the black WH-1000XM5 page checked in 3.7. Querying by SKU avoids putting the `/` of `WH1000XM5/B` inside the query syntax. Expect `products[]` with one entry and those fields.
- Lookout must never log the URL, because the key is a query parameter.

**O5. Swappa terms (optional).** Read https://swappa.com/terms in a browser. If it allows automated reading of public listing pages, Swappa becomes a candidate for URL tracking through the PR 11 reader.

**O6. Policy decisions that come from the terms (for the maintainer).**

- Accept eBay's 6-hour staleness rule and its no-mixing rule as constraints on PR 17 and PR 22.
- Keep eBay and Reverb listing content out of the PR 05 frozen snapshots and the Reflexion data, unless permission is obtained.
