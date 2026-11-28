# Matching and pricing rules

Status: normative for v1 (PR 02). The machine-readable contract is [`contracts/schemas/pricing.schema.json`](../contracts/schemas/pricing.schema.json). The test cases are data files in [`contracts/testdata/pricing/`](../contracts/testdata/pricing/), with one folder per roadmap PR that must first pass them:

- `matching/`: PR 14, matching, with tax observed or unknown only.
- `read-failures/`: PR 15, the event log.
- `tax-estimate/`: PR 23, tax estimation.
- `notify-once/`: PR 24, the full event rules.

**Deferred to PR 11 and PR 12 (reader and source adapters):** these are not covered here:

- mapping each store's condition and grade labels to section 4;
- shipping thresholds and membership shipping;
- import charges;
- GTIN check digits;
- splitting a model number from its color or region suffix (section 3.2);
- deciding a listing's `role`.

The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## 1. Overview

Lookout evaluates one **offer** (one seller's listing, read for one `ship_to` destination) against one **target revision**. The evaluation has independent checks:

| Check | Question | Section |
|---|---|---|
| Identity | Is this listing the product the user asked for? | 3 |
| Condition | Is its condition one the user accepts? | 4 |
| Currency | Is it priced in USD? | 5 |
| Availability | Can it be bought now? | 6 |
| Price cap | Is its price, on the target's `cap_basis`, at or under the cap? | 7–9 |

An offer is **eligible** only when every check passes. Each check that fails or cannot be resolved adds a reason code (section 11). Eligibility is what `constraint_met` fires on, subject to hysteresis (section 10).

Two principles from roadmap decision 7 run through everything below:

- **Fail closed.** If a hard constraint depends on something Lookout does not know (shipping, tax, condition, availability, identity), the offer is not eligible. The offer is still tracked and is still shown, with the reason.
- **Notify once.** An offer that qualifies fires once. It has to clearly leave the cap, or stay ineligible for a cooldown, before it can fire again. A read that did not succeed never changes anything.

### 1.1 Why $189 + $18 matches the headphones but fails a $200 cap

Matching and qualifying are different questions, and Lookout answers them separately.

The listing is a Sony WH-1000XM5, the product the user asked for. The identity check passes, so it is a **match**. Lookout keeps it, watches it, and returns it from `get_matches`.

The user said "under $200 including shipping". That is a $200 cap on the `item+shipping` basis. The delivered price on that basis is $189 + $18 = $207. $207 > $200, so the cap check returns `fails` with reason `exceeds_cap`. The match is **not eligible**, and no `constraint_met` fires.

Nothing about the match is discarded. When a later read sees shipping drop to $5, the same match evaluates to $194 ≤ $200. It becomes eligible and fires one `constraint_met`. These are roadmap steps 3 and 4, and test cases `001` and `003`.

The reverse also holds. A $19 replacement ear-pad listing is under every cap, but it is not the product, so it never qualifies (test case `014`).

## 2. Money and arithmetic

- All amounts are US dollars. `Money` is an object with integer `amount_cents` and `currency: "USD"`. Amounts are never negative.
- Implementations MUST compute in integer cents or an exact decimal type. They MUST NOT use binary floating point.
- Observed amounts are whole cents, as displayed by the source. The only component that can produce fractional cents is estimated tax (rate × taxable base).
- **Rounding.** Lookout rounds once, half up, to whole cents, at the final total. "Half up" means half a cent rounds away from zero.
  - Every component other than estimated tax is already whole cents. So rounding the final total is the same as rounding the tax component once, and the tax component is stored already rounded.
  - As a result, the components of a price always add up exactly to its total.
  - Example: $194.00 × 7.25% = $14.065 → $14.07, total $208.07. Banker's rounding would give $208.06, which is wrong here (test case `025`).
  - Upper bounds are rounded the same way, half up. This matches how retailers round the tax they charge.

## 3. Product identity

The identity check compares the listing's identity facts with the target's identity spec. Discovery agents only suggest identity (`claimed_identity`). The facts used here come from Lookout's reader or a source adapter (roadmap decision 2).

### 3.1 Inputs

The target identity (`TargetIdentity`) is derived from the target spec's attributes (`Spec.attributes` in PR 01) and its constraints:

- `model_numbers`: the values of the attributes named `model_number` or `mpn`, as core model numbers (section 3.2).
- `gtins`: the values of the attributes named `gtin`. This list MAY be incomplete.
- `attributes`: every other attribute, for example `brand: Sony` and `model: WH-1000XM5`. These are the required attributes. They are used when the listing has no identifier that decides, and to detect conflicts.
- `bundles`: `accept` (the default) or `reject`. Taken from the constraints.

The listing identity facts (`ListingIdentity`) are:

- `role`: `product`, `accessory`, `bundle`, `multipack` or `unknown`. The reader decides the role from structured data and page structure.
- `model_number`, `gtin`, `attributes` and `quantity`, plus `bundle_items` for a bundle.

### 3.2 Normalization

- **Model numbers and MPNs:**
  - Only the **core** model number is compared. A color or region suffix after the first `/` (as in `WH-1000XM5/B`) is not part of the core. The reader records the suffix as a `variant` attribute, and the identity check compares that like any other attribute.
  - The core is case-folded, then spaces, hyphens, underscores and dots are removed. So `WH-1000XM5`, `wh1000xm5`, `WH 1000 XM5` and `WH-1000XM5/B` are all `WH1000XM5`.
  - Every other character is kept, so `S23` and `S23+` stay different.
  - The same rule applies to the attributes `model` and `mpn` (test case `023`).
  - Suffixes without a `/` (for example a trailing color letter) are brand-specific, so the reader splits them (PR 11/12).
- **GTINs:** keep the digits only, then left-pad with zeros to 14 digits.
- **Other attribute values:** compared case-insensitively after trimming whitespace.

### 3.3 Rules

Rules are applied in order. The first rule that decides stops the check.

1. **Role.**
   - `accessory`: mismatch, `accessory_only`. This holds even when the page names the target model ("for WH-1000XM5"). Compatibility text belongs in an attribute (`compatible_with`), never in the listing's `model_number`.
   - `multipack`, or `quantity` ≠ 1: mismatch, `quantity_not_one`. v1 does not compute per-unit prices.
   - `unknown`: ambiguous, `identity_unconfirmed`.
2. **Bundles.** For `role: bundle`:
   - If the target has `bundles: reject`: mismatch, `bundles_not_accepted`.
   - Otherwise the bundle needs exactly one item with `role: product` and `quantity` 1. Every other item must be an `accessory` or a `service`. If any item is an `other_product`, or there is more than one product: mismatch, `bundle_with_other_products`. If there is no product: mismatch, `accessory_only`.
   - The product item then goes through steps 3 and 4. A match found this way has `packaging: bundle`.
   - The price checked is the price of the whole bundle.
3. **Identifiers.** A model number decides whether it is the product. A GTIN can only confirm it.
   - **Model-number conflict.** The listing's `model_number` is not among the target's (and the target has some). If the listing's GTIN is also not among the target's: mismatch, `model_mismatch`. This is the generation rule: a WH-1000XM4 is not a WH-1000XM5, however similar the title, price or photos (test case `013`). If the GTIN *is* among the target's, the listing contradicts itself: ambiguous, `identity_conflict` (test case `024`).
   - **Identifier match.** The `model_number` is among the target's, or the `gtin` is among the target's. A GTIN match together with a model number that matches after normalization is a match. If a required attribute is present on the listing and conflicts with the target (the page says XM4, the GTIN says XM5): ambiguous, `identity_conflict`. Otherwise: match, `match_basis: identifier`.
   - **No decision.** A GTIN that is not in the target's list is neither a match nor a mismatch, because GTIN lists are often incomplete. Go on to step 4.
4. **Attributes.** This step runs only if no identifier decided.
   - The target has no required attributes: ambiguous, `identity_unconfirmed`.
   - A required attribute is present on the listing and differs: mismatch, `attribute_mismatch`.
   - A required attribute is missing from the listing: ambiguous, `identity_unconfirmed`.
   - Otherwise: match, `match_basis: attributes`.

Only `match` passes the identity check. `ambiguous` is surfaced, so the assistant can ask the user or the user can edit the target. It never qualifies.

These rules are the floor. PR 14 adds an `identity_confidence` score, and the Reflexion phase adds learned lessons. Either can turn a match into a non-match, but never the other way round.

## 4. Condition

Conditions, best first: `new`, `open_box`, `refurbished`, `used`. A fifth value, `for_parts` (not working, or sold for parts), is recognized only so it can be rejected. A target can never accept it, and the schema enforces that.

- `used` has an optional grade: `like_new` > `very_good` > `good` > `acceptable`. A target MAY set `min_used_grade`.
- The target lists `accepted_conditions` explicitly. "Used is fine" normalizes (PR 19) to `[new, open_box, refurbished, used]`.

Rules:

- Condition unknown: `condition_unknown`.
- Condition not in `accepted_conditions`, or `for_parts`: `condition_not_accepted`.
- `used`, the target sets `min_used_grade`, and the grade is unknown: `condition_unknown`.
- `used`, and the grade is worse than `min_used_grade`: `condition_not_accepted` (test case `017`).

## 5. Currency and `ship_to`

v1 supports US destinations, prices in USD and US sales tax.

- **Currency.** An offer not priced in USD is not eligible, with reason `currency_not_usd`. Lookout does not convert it. Its delivered price and cap evaluation are `null`, because there is no USD amount to compare. It is still tracked and shown (test case `012`).
- **`ship_to`.** Every target has a `ship_to`: country `US` and a 5-digit ZIP code. Shipping and tax are read for that ZIP. An amount shown for another destination, or for no destination, is not an observation for this ZIP. The exception is a national flat rate that does not depend on the destination, which counts as observed.
- **Delivery.** If the listing does not ship to `ship_to`, its shipping is **unknown**. So it fails closed on every basis that includes shipping (Q6).

## 6. Availability

- `in_stock` passes.
- `out_of_stock` or `preorder` fails with `not_in_stock`.
- `unknown` fails with `availability_unknown`.

Availability is a hard constraint, because restock events (PR 24) depend on it.

A read that does not succeed (`blocked`, `login_required`, `missing_price` or `error`) is not an observation of anything. It never becomes a stock or removal event. A `removed` read (a confirmed removal) is definite (section 10).

## 7. Delivered price

```
delivered_price = item + shipping + tax + known_fees
```

Every delivered price has exactly one `item`, one `shipping` and one `tax` component, and zero or more `fee` components.

| Component | What it is |
|---|---|
| `item` | The price of one unit in the offer's condition, as the page charges it. A crossed-out price, or the price of a different variant, does not count. |
| `shipping` | Delivery to `ship_to` for this one item. Free shipping is an observed $0.00. "Calculated at checkout", or no delivery to `ship_to`, is unknown. |
| `tax` | US sales tax for `ship_to`: observed, estimated (PR 23) or unknown (section 8). |
| `fee` | A mandatory charge shown before checkout that is neither tax nor shipping, for example a marketplace buyer fee or a state e-waste fee. Optional add-ons are not fees. If the page says a fee applies but not how much, record the fee with an unknown amount. A fee has a `label`. |

### 7.1 Provenance

Each component has a provenance, strongest first:

- `observed`: read from the page or a source API for this offer and `ship_to`, with an `evidence_ref`.
- `estimated`: computed by Lookout. In v1 only tax can be estimated. An estimated component has a point `amount`, an `upper_bound` ≥ `amount`, the inputs of the estimate, and no `evidence_ref`.
- `unknown`: no amount (`null`).

If sources disagree, the strongest provenance wins. Between two observed values, the one closer to checkout wins. Each component has a single source; Lookout never mixes values from different sources.

### 7.2 Totals

- `total` is the sum of all components, using point amounts. It is `null` if any component is unknown.
- `total_upper_bound` is the same sum, using `upper_bound` for estimated components. It is `null` if any component is unknown.
- `complete` is `true` if and only if no component is unknown.
- `missing` lists the kinds of the unknown components.

The delivered price describes the offer for its `ship_to`. It does not depend on the target's cap or basis.

## 8. Tax

### 8.1 Observed tax

Some sites display the tax for a ZIP before checkout. That amount is observed, as displayed. Lookout never recomputes it. Until PR 23, tax is observed or unknown.

### 8.2 Estimated tax (semantics here, implementation in PR 23)

PR 23 supplies, for a `ship_to` ZIP and a product category:

- `rate`: the best-estimate combined rate.
- `upper_rate`: the highest combined rate that could apply. Where the local rate is uncertain, this is the state's maximum combined rate. When the rate is known exactly, it equals `rate`.
- `shipping_taxable`: whether this state taxes shipping.
- `fees_taxable`: whether this state taxes the fees.

The category taxability flag is already applied; an exempt category gives rate 0.

The taxable base is the `item`, plus `shipping` if `shipping_taxable`, plus the fees if `fees_taxable`. Then:

- `amount = round_half_up(base × rate)`
- `upper_bound = round_half_up(base × upper_rate)`

If any part of the base is unknown, the tax is unknown.

Rules:

- The cap check uses the **upper bound** (section 9), so an estimate can never make an offer qualify that the highest plausible rate would push over the cap.
- When an offer qualifies using estimated tax, the cap evaluation has `uses_estimate: true`, and its `amount_upper_bound` is the basis total at the highest rate. Notifications say **"qualifies with estimated tax ≤ $X"**, where X is the `upper_bound` of the delivered price's tax component (test case `009`). The wording belongs to the notification layer, not the contract.
- **States with no statewide sales tax resolve exactly:** Oregon, Montana, New Hampshire and Delaware give `rate = upper_rate = 0` (test case `011`). Alaska has local taxes only, so it resolves exactly only where the local rate for the ZIP is known (Q4). Provenance stays `estimated`, because the category flag is still Lookout's inference.
- **Marketplace-facilitator laws** mean marketplaces collect tax on used and private-seller listings too. Seller type does not change the estimate.
- No rate for the ZIP or category: tax is `unknown`.

## 9. Cap evaluation

**A target MAY have no `max_price`.** In that case:

- `cap_evaluation` is `null`.
- Eligibility rests on identity, condition, currency and availability alone.
- Unknown price components do not affect eligibility.
- The delivered price is still computed and shown (test case `022`).

### 9.1 `cap_basis`

| `cap_basis` | Components included |
|---|---|
| `item` | `item` |
| `item+shipping` (default) | `item`, `shipping`, every `fee` |
| `item+shipping+tax` | `item`, `shipping`, `tax`, every `fee` |

Known fees count on both bases that include shipping. A mandatory fee is part of what the buyer pays before tax (test case `016`, Q3).

### 9.2 Amounts

The cap evaluation computes three amounts over the included components:

- `known_amount`: the sum of the **observed** included components. It is always present. No amount is negative, so it is a lower bound on the basis total.
- `amount`: the basis total, using point estimates. `null` if any included component is unknown.
- `amount_upper_bound`: the basis total, using upper bounds. `null` if any included component is unknown.

### 9.3 Result

The cap is **inclusive**: $200.00 meets a $200.00 cap (test case `010`). The rules are applied in order:

1. If `known_amount` > cap, the result is **`fails`**, with reason `exceeds_cap`. Add a `<kind>_unknown` reason for each included component that is unknown. The offer fails whatever the unknowns and estimates turn out to be.
2. If any included component is unknown, the result is **`unknown`**. Add one reason per unknown kind: `item_unknown`, `shipping_unknown`, `tax_unknown` or `fee_unknown`.
3. If `amount_upper_bound` ≤ cap, the result is **`meets`**, with no reasons. If an estimate was included, `uses_estimate` is true.
4. Otherwise an estimate may push the total over the cap, and the result is **`unknown`** with reason `estimated_tax_upper_bound_exceeds_cap` (test case `008`). This is fail closed: the offer might qualify, but Lookout cannot show that it does. PR 23 MAY add a lower rate, which would make some of these cases `fails`.

Only `meets` passes. `fails` and `unknown` are both not eligible. The difference matters to the user ("over the cap" versus "can't tell yet") and to hysteresis (section 10). Components outside the basis never affect the result.

### 9.4 Worked examples (cap $200.00)

In these examples the site displays 7.25% tax for the ZIP, so tax is observed. Test case `025` computes the same tax as an exact PR 23 estimate.

| Offer | `item+shipping` | `item+shipping+tax` | Test cases |
|---|---|---|---|
| $189 + $18 shipping | $207.00, `fails` | + $15.01 tax = $222.01, `fails` | 001, 002 |
| $189 + $5 shipping | $194.00, **`meets`** | + $14.07 tax = $208.07, `fails` | 003, 004 |
| $189 + unknown shipping | `unknown` (`shipping_unknown`) | `unknown` (`shipping_unknown` and `tax_unknown`: no tax can be shown before shipping is known) | 005, 006 |

## 10. Events, hysteresis and re-notification

This section defines when `constraint_met` fires. PR 24 adds `new_match`, `price_drop`, `restock` and `listing_removed`, using the same treatment of reads that do not succeed.

### 10.1 State

Hysteresis state is kept per (target revision, offer):

- `armed`: whether `constraint_met` may fire. It starts `true`.
- `ineligible_since`: the time of the first successful read that saw the offer definitely ineligible, counted since the offer was last seen eligible. It starts `null`.

A new target revision starts fresh state for every offer, because a changed constraint is a new question.

### 10.2 Policy

| Field | Default | Meaning |
|---|---|---|
| `rearm_margin_bps` | 250 (2.5%) | Margin, as a fraction of the cap |
| `rearm_margin_min` | $1.00 | The smallest margin |
| `cooldown_seconds` | 86400 (24 h) | How long the offer must stay definitely ineligible before it re-arms |

`margin = max(rearm_margin_min, round_half_up(cap × rearm_margin_bps / 10000))`. For a $200.00 cap the margin is $5.00.

### 10.3 Definite and unresolved

These reasons are **unresolved**: `item_unknown`, `shipping_unknown`, `tax_unknown`, `fee_unknown`, `estimated_tax_upper_bound_exceeds_cap`, `condition_unknown`, `availability_unknown` and `identity_unconfirmed`.

An ineligible evaluation is **definite** if at least one of its reasons is not unresolved, for example `exceeds_cap` or `not_in_stock`. A `removed` read is definite, with reason `listing_removed`.

### 10.4 Rules per read

Re-arming depends on state and elapsed time, not on how many reads there were or how far apart they were.

- **A read that does not succeed** (`blocked`, `login_required`, `missing_price` or `error`) changes nothing. It fires nothing, and the last evaluation stays as it was, for display.
- **A successful read** (`ok`, or `removed`, which counts as definitely ineligible). Apply the steps in this order:
  1. **Cooldown check.** If `armed` is false, `ineligible_since` is set, and the read time minus `ineligible_since` is at least `cooldown_seconds`, set `armed` to true and `ineligible_since` to `null`. This check runs on *every* successful read, eligible or not. So an offer that was last seen over the cap 24 h or more ago re-arms on its next read, however sparse the reads are (test case `027`).
  2. **Eligible:** set `ineligible_since` to `null`. If `armed` is true, fire `constraint_met` and set `armed` to false.
  3. **Definitely ineligible:**
     - If `armed` is false, the cap result is `fails`, and `known_amount` ≥ cap + margin, set `armed` to true. This is the **margin** rule.
     - Then, if `armed` is false and `ineligible_since` is `null`, set `ineligible_since` to this read's time.
     - If `armed` became true, set `ineligible_since` to `null`.
  4. **Ineligible and unresolved:** nothing more changes. An unknown is not evidence that the offer left the cap, so it neither starts the cooldown nor stops one that has started.

The cooldown is wall-clock time since the first read that saw the offer definitely ineligible. Only an eligible read resets it. Reads that do not succeed, or are unresolved, neither reset it nor extend it. Without a `max_price` the margin rule never applies, so only the cooldown can re-arm.

### 10.5 Examples

All use a cap of $200.00, the `item+shipping` basis, free shipping and the default policy.

- **Flapping:** 199.00 (fires) → 201.00 → 199.50 → 199.00. One event in total: $201.00 is under $205.00, and the reads are hours apart (test case `018`).
- **Margin boundary:** 199.00 (fires) → 204.99 → 199.00 (no event) → 205.00 (re-arms) → 198.00 (fires) (test case `019`).
- **Cooldown:** 199.00 (fires) → 201.00 at +1 h → blocked at +12 h → 201.00 at +25 h (re-arms) → 199.00 at +26 h (fires) (test case `020`).
- **Reads that do not succeed** (the PR 15 replay): 219.00 → blocked → 189.00 (fires) → error → login required → 189.00 → missing price → shipping unknown → 189.00. One event and no removal (test case `021`).
- **Removal:** 199.00 (fires) → removed at +1 h → removed at +26 h (re-arms) → 199.00 at +27 h (fires) (test case `026`).
- **Sparse reads:** 199.00 (fires) → 201.00 at +30 h (the cooldown starts) → 199.00 at +60 h (30 h later: re-arms and fires) (test case `027`).

Hysteresis is per offer, so two different offers that both qualify each fire once. PR 22 and PR 24 decide how these are grouped into notifications.

## 11. Reason codes

| Code | Check | Definite or unresolved |
|---|---|---|
| `accessory_only`, `quantity_not_one`, `bundles_not_accepted`, `bundle_with_other_products`, `model_mismatch`, `attribute_mismatch`, `identity_conflict` | identity | definite |
| `identity_unconfirmed` | identity | unresolved |
| `condition_not_accepted` | condition | definite |
| `condition_unknown` | condition | unresolved |
| `currency_not_usd` | currency | definite |
| `not_in_stock`, `listing_removed` | availability | definite |
| `availability_unknown` | availability | unresolved |
| `exceeds_cap` | price | definite |
| `item_unknown`, `shipping_unknown`, `tax_unknown`, `fee_unknown`, `estimated_tax_upper_bound_exceeds_cap` | price | unresolved |

`identity_conflict` is ambiguous but definite. The listing contradicts itself, and waiting will not resolve that; a person has to look (PR 26 feedback).

Reason lists are sets: their order carries no meaning.

## 12. Open questions

- **Q1. Bundles by default.** v1 accepts a bundle whose extras are all accessories or services, and checks the whole bundle price. Should the default be `reject`?
- **Q2. Variant suffixes without a slash.** Section 3.2 splits off a suffix after `/`. Brand-specific suffixes without a separator are split by the reader (PR 11/12). Is a per-brand table needed, or are PR 05's evaluation cases enough to justify one later?
- **Q3. Fees on `item+shipping`.** Fees are included because they are unavoidable. If users take "including shipping" literally, the spec needs a separate basis.
- **Q4. Alaska and Montana local taxes.** PR 23 decides whether these resolve exactly by ZIP or use an upper bound.
- **Q5. Inferred attributes as required attributes.** Section 3.1 treats every non-identifier attribute as required, including inferred ones. That relies on PR 19 letting the user correct inferences before discovery. A wrong inference makes correct listings mismatch. The alternative is to require only `source: user` attributes.
- **Q6. Undeliverable offers on the `item` basis.** Section 5 makes an offer that does not ship to `ship_to` have unknown shipping. That fails closed on the bases that include shipping. On the `item` basis shipping is not included, so an undeliverable offer could qualify. Should the `item` basis also require shipping to be known, or should "does not ship here" make the offer `out_of_stock`?
