# Matching and pricing rules

Status: normative for v1 (PR 02). PR 14 implements basic matching against these rules, PR 23 implements tax estimation, and PR 24 extends the event rules. The machine-readable contract is [`contracts/schemas/pricing.schema.json`](../contracts/schemas/pricing.schema.json). The executable examples are in [`contracts/vectors/pricing/`](../contracts/vectors/pricing/).

The key words MUST, MUST NOT, SHOULD and MAY are used as in RFC 2119.

## 1. Overview

Lookout evaluates one **offer** (one seller's listing, read for one `ship_to` destination) against one **target revision**. The evaluation has independent checks:

| Check | Question | Section |
|---|---|---|
| Identity | Is this listing the product the user asked for? | 3 |
| Condition | Is its condition one the user accepts? | 4 |
| Region and currency | Is it a US offer in USD that delivers to `ship_to`? | 5 |
| Availability | Can it be bought now? | 6 |
| Price cap | Is its price, on the target's `cap_basis`, at or under the cap? | 7–9 |

An offer is **eligible** only when every check passes. Each failed or unresolved check adds a reason code (section 11). Eligibility is what `constraint_met` fires on, subject to hysteresis (section 10).

Two principles from roadmap decision 7 run through everything below:

- **Fail closed.** Anything a hard constraint depends on that Lookout does not know (shipping, tax, condition, availability, identity) makes the offer not eligible. The offer is still tracked and is still shown, with the reason.
- **Notify once.** An offer that qualifies fires once. It has to clearly leave the cap, or stay ineligible for a cooldown, before it can fire again. A read that did not succeed never changes anything.

### 1.1 Why $189 + $18 matches the headphones but fails a $200 cap

Matching and qualifying are different questions, and Lookout answers them separately.

The listing is a Sony WH-1000XM5, the product the user asked for. The identity check passes, so it is a **match**. Lookout keeps it, watches it, and returns it from `get_matches`.

The user said "under $200 including shipping". That is a $200 cap on the `item+shipping` basis. The delivered price on that basis is $189 + $18 = $207. $207 > $200, so the cap check returns `fails` with reason `exceeds_cap`. The match is **not eligible**, and no `constraint_met` fires.

Nothing about the match is discarded. When a later read sees shipping drop to $5, the same match evaluates to $194 ≤ $200. It becomes eligible and fires one `constraint_met`. This is roadmap steps 3 and 4. The vectors are `001` and `003`.

The reverse also holds. A $19 replacement ear-pad listing is under every cap, but it is not the product, so it never qualifies (vector `014`).

## 2. Money and arithmetic

- All amounts are US dollars. `Money` is an object with integer `amount_cents` and `currency: "USD"`. Amounts are never negative.
- Implementations MUST compute in integer cents or an exact decimal type. They MUST NOT use binary floating point.
- Observed amounts are whole cents, as displayed by the source. The only component that can produce fractional cents is computed tax (rate × taxable base).
- **Rounding.** Lookout rounds once, half up (0.5 cent rounds away from zero), to whole cents, at the final total. In v1 every offer has at most one computed component (tax), and every other component is already whole cents. So rounding the final total is the same as rounding the tax component once, and Lookout stores the tax component already rounded. As a result, the components of a price always add up exactly to its total.
  - Example: $194.00 × 7.25% = $14.065 → $14.07, total $208.07. Banker's rounding would give $208.06, which is wrong here.
  - Example: $207.00 × 7.25% = $15.0075 → $15.01, total $222.01.
- Upper bounds are rounded the same way, half up. This matches how retailers round the tax they charge. A ceiling would be more conservative by at most half a cent (open question Q4).

## 3. Product identity

The identity check compares the listing's identity facts with the target's identity spec. Discovery agents only suggest identity (`claimed_identity`). The facts used here come from Lookout's reader or a source adapter (roadmap decision 2).

### 3.1 Inputs

The target identity spec (from PR 19 normalization, editable by the user) has:

- `model_numbers`: every manufacturer model number or MPN the user accepts, for example `WH-1000XM5`. Color or region suffixes that the target accepts MUST be listed explicitly (see Q2).
- `gtins`: accepted GTINs (UPC, EAN, ISBN in GTIN form). This list MAY be incomplete.
- `attributes`: required attributes, for example `brand: Sony`, `model: WH-1000XM5`. Used only when the listing has no usable identifier.
- `bundles`: `accept` (default) or `reject`.

The listing identity facts have:

- `role`: `product`, `accessory`, `bundle`, `multipack` or `unknown`. The reader decides the role from structured data and page structure, not from title keywords alone.
- `model_number`, `gtin`, `attributes`, `quantity`, and, for a bundle, `bundle_items`.

### 3.2 Normalization

- Model numbers and MPNs: uppercase, then remove every character that is not A–Z or 0–9. `WH-1000XM5`, `wh1000xm5` and `WH 1000 XM5` are equal.
- GTINs: digits only, left-padded with zeros to 14 digits. A GTIN with a bad check digit is treated as absent.
- Attribute values: case-insensitive comparison after trimming whitespace.

### 3.3 Rules

Rules are applied in this order. The first rule that decides stops the check.

1. **Role.**
   - `accessory`: mismatch, `accessory_only`. This applies even if the page names the target model ("for WH-1000XM5"). Compatibility text is an attribute (`compatible_with`), never the listing's `model_number`.
   - `multipack`, or `quantity` ≠ 1: mismatch, `quantity_not_one`. v1 does not compute per-unit prices.
   - `unknown`: ambiguous, `identity_unconfirmed`.
2. **Bundles.** For `role: bundle`:
   - If the target has `bundles: reject`: mismatch, `bundles_not_accepted`.
   - Otherwise look at the `bundle_items`. It needs exactly one item with `role: product` and `quantity` 1. Every other item has to be an `accessory` or a `service` (case, cable, warranty, gift card).
     - An `other_product` item, or more than one product item: mismatch, `bundle_with_other_products`.
     - No product item: mismatch, `accessory_only`.
   - The product item then goes through steps 3 and 4. A match found this way has `packaging: bundle`.
   - The price checked is the price of the whole bundle. Lookout never subtracts an estimated value for the extras.
3. **Identifiers.** A model number is a discriminator. A GTIN is only positive evidence.
   - The listing `model_number` is present, the target has `model_numbers`, and the listing's is not among them: mismatch, `model_mismatch`. This is the generation rule. A WH-1000XM4 is not a WH-1000XM5, however similar the title, price or photos. A `gtin` match does not override this. If the GTIN matches but the model number conflicts: ambiguous, `identity_conflict`.
   - The `model_number` is among the target's, or the `gtin` is among the target's GTINs: match with `match_basis: identifier`. However, if a required attribute is present on the listing and conflicts with the target (the page says XM4, the GTIN says XM5): ambiguous, `identity_conflict`.
   - A GTIN that is not in the target's list is neither a match nor a mismatch, because GTIN lists are often incomplete. Evaluation goes on to step 4.
4. **Attributes.** This step runs only when no identifier decided.
   - The target has no required attributes: ambiguous, `identity_unconfirmed`.
   - Any required attribute is present on the listing and differs: mismatch, `attribute_mismatch`.
   - Any required attribute is missing on the listing: ambiguous, `identity_unconfirmed`.
   - Otherwise: match with `match_basis: attributes`.

Only `match` passes the identity check. `ambiguous` is surfaced so the assistant can ask the user or the user can edit the target. It never qualifies.

The deterministic rules above are the floor. PR 14 adds an `identity_confidence` score and the Reflexion phase adds learned lessons. These can turn a match into a non-match, but never the other way round.

## 4. Condition

Conditions, from best to worst: `new`, `open_box`, `refurbished`, `used`. `for_parts` (not working, or sold for parts) is recognized so that it can be rejected. It is never an acceptable condition for a target, and the schema does not allow it there.

- `used` has an optional grade: `like_new` > `very_good` > `good` > `acceptable`. A target MAY set `min_used_grade`.
- The target lists `accepted_conditions`. "Used is fine" normalizes (PR 19) to `[new, open_box, refurbished, used]`. Accepting a worse condition does not imply accepting the better ones; normalization lists them explicitly.
- Mapping source labels (PR 11 and PR 12 do this per source):
  - Manufacturer-certified, seller-refurbished, "Renewed" and graded refurbished programs map to `refurbished`.
  - "Open box" maps to `open_box`.
  - "Pre-owned" and similar map to `used`, with the source's grade mapped to the nearest grade that is no better.
- Rules:
  - The condition is unknown: `condition_unknown`. A source adapter MAY declare a documented source default, for example "this first-party retailer sells only new stock". It is recorded as evidence and counts as observed.
  - The condition is not in `accepted_conditions`, or it is `for_parts`: `condition_not_accepted`.
  - The condition is `used`, the target has `min_used_grade`, and the grade is unknown: `condition_unknown`. If the grade is worse than `min_used_grade`: `condition_not_accepted`.

## 5. Region, currency and `ship_to`

v1 supports US destinations, prices in USD, and US sales tax.

- **Currency.** An offer that is not priced in USD is not eligible, with reason `currency_not_usd`. Lookout does not convert it. Its delivered price and cap evaluation are `null`, because there is no USD amount to compare. The offer is still tracked and shown. Currency conversion would add an exchange-rate component with its own provenance, and is out of scope for v1.
- **`ship_to`.** Every target has a `ship_to` with country `US` and a 5-digit ZIP code. Shipping and tax are always read or estimated for that ZIP. An amount observed for a different destination, or for no destination, is not an observation for this ZIP. If the source shows a national flat rate that does not depend on the destination, that counts as observed.
- **Delivery.** If the listing does not deliver to `ship_to` (for example "does not ship to AK/HI", "local pickup only", "US only" for a non-US ZIP), the reason is `not_shippable_to_destination`. If Lookout cannot tell whether it delivers: `destination_unknown`. If shipping is observed for `ship_to`, delivery is known.
- **Import charges.** An offer that ships from outside the US can incur duties. If the listing shows an import charge (for example "import fees deposit"), that is a `fee` component. If the item ships from outside the US and no import charge is shown, the reader records a `fee` component with an unknown amount. Fees are included on the `item+shipping` and `item+shipping+tax` bases, so such an offer fails closed under them.

## 6. Availability

- `in_stock` passes.
- `out_of_stock` or `preorder` fails with `not_in_stock`.
- `unknown` fails with `availability_unknown`.

A read that does not succeed (`blocked`, `login_required`, `missing_price`, `error`) is not an observation of availability, and never becomes a stock or removal event. `removed` (confirmed removal) is a definite outcome. See section 10.

## 7. Delivered price

```
delivered_price = item + shipping + tax + known_fees
```

Every delivered price has exactly one `item`, one `shipping` and one `tax` component, plus zero or more `fee` components.

| Component | What it is | Notes |
|---|---|---|
| `item` | The price for one unit in the offer's condition, after any automatic discount the page applies. | Struck-through "was" prices, member-only prices, coupon codes, subscribe-and-save, and prices for other variants are not the item price (PR 11). |
| `shipping` | The cheapest delivery option offered to `ship_to` for this single item, without a membership. | Free shipping is observed $0.00. "Free over $35" counts only if this item alone meets the threshold. "Calculated at checkout" is unknown. |
| `tax` | US sales tax charged for `ship_to`. | Observed, estimated (PR 23) or unknown. Section 8. |
| `fee` | A mandatory charge shown before checkout that is not tax or shipping: marketplace buyer or service fees, state e-waste or recycling fees, import charges. | Optional add-ons (protection plans, faster shipping, gift wrap) are not fees. If the page says a fee applies but not its amount, record the fee as unknown. If the page shows no fee, record no fee component. A fee component has a `label`. |

### 7.1 Provenance

Every component carries a provenance, from strongest to weakest:

- `observed`: read from the page or a source API, for this offer and this `ship_to`, with an `evidence_ref`.
- `estimated`: computed by Lookout. In v1 only tax can be estimated. An estimated component carries a point `amount`, an `upper_bound` ≥ `amount`, and the inputs of the estimate.
- `unknown`: no amount. `amount` is `null`.

When several sources disagree, the strongest provenance wins. Between two observed values, the one closest to checkout wins; a cart or checkout preview beats a listing badge. Lookout never mixes them; one component has one source.

### 7.2 Totals

- `total`: the sum of all components using point amounts. `null` if any component is unknown.
- `total_upper_bound`: the same sum using `upper_bound` for estimated components. `null` if any component is unknown. It equals `total` when nothing is estimated.
- `complete`: `true` if and only if no component is unknown.
- `missing`: the kinds of the unknown components, without duplicates.

The delivered price describes the offer for its `ship_to`. It does not depend on the target's cap or basis. The cap evaluation (section 9) decides which components count.

## 8. Tax

### 8.1 Observed tax

Some sites display the tax for a ZIP before checkout. That amount is observed, as displayed. Lookout never recomputes it.

### 8.2 Estimated tax (semantics here, implementation in PR 23)

PR 23 provides, for a `ship_to` ZIP and product category:

- `rate`: the best-estimate combined state and local rate.
- `upper_rate`: the highest combined rate that could apply. This is the state's maximum combined rate when the local rate is uncertain. It equals `rate` when the rate is known exactly.
- `shipping_taxable` and `fees_taxable`: whether this state taxes those charges.
- The category taxability flag, already applied. A category that is exempt gives a rate of 0.

The taxable base is `item`, plus `shipping` when `shipping_taxable`, plus the fees when `fees_taxable`. Then:

- `amount = round_half_up(base × rate)`
- `upper_bound = round_half_up(base × upper_rate)`

If any part of the taxable base is unknown, the tax is unknown too. For example, $189 + unknown shipping in a state that taxes shipping gives an unknown tax.

Rules:

- The cap check always uses the **upper bound** (section 9). An estimate can never let an offer qualify that the highest plausible rate would push over the cap.
- When an offer qualifies and its tax is estimated, the event and match say: **"qualifies with estimated tax ≤ $X"**, where X is the tax upper bound in dollars and cents, for example "qualifies with estimated tax ≤ $17.94". This is the `qualifier` field of the cap evaluation. It is required exactly when the result is `meets` and the basis includes an estimated component.
- States with no statewide sales tax resolve exactly: Oregon, Montana, New Hampshire and Delaware give `rate = upper_rate = 0`. Alaska has no state tax but has local taxes, so it resolves exactly only when the local rate for the ZIP is known (Q5). An exact estimate keeps provenance `estimated`, because the category flag is still Lookout's inference, and the "≤ $X" wording still applies.
- Marketplace-facilitator laws mean marketplaces collect tax on used and private-seller listings as well. Seller type does not change the estimate.
- If PR 23 has no rate for the ZIP or category, the tax is `unknown`.

## 9. Cap evaluation

### 9.1 `cap_basis`

| `cap_basis` | Components included |
|---|---|
| `item` | `item` |
| `item+shipping` (default) | `item`, `shipping`, every `fee` |
| `item+shipping+tax` | `item`, `shipping`, `tax`, every `fee` |

Known fees count in both bases that include shipping. A mandatory fee is part of what the buyer pays before tax, and "including shipping" is not a promise to ignore it (Q3). `item` is the sticker-price basis, for users who say "the price is under $200" and accept any shipping.

### 9.2 Amounts

The cap evaluation computes three amounts over the included components:

- `known_amount`: the sum of the included components whose amount is known, using point estimates. Always present. Because no amount is negative, it is a lower bound on the basis total.
- `amount`: the basis total using point estimates. `null` if any included component is unknown.
- `amount_upper_bound`: the basis total using upper bounds. `null` if any included component is unknown.

### 9.3 Result

The cap is **inclusive**. A basis total exactly equal to the cap meets it: $200.00 meets a $200.00 cap (vector `010`).

Rules, applied in order:

1. `known_amount` > cap: **`fails`**, reason `exceeds_cap`, plus a `<kind>_unknown` reason for each unknown included component. It fails whatever the unknowns turn out to be. This includes the case where only the point estimate of tax pushes it over.
2. Any included component unknown: **`unknown`**, one `<kind>_unknown` reason per unknown kind (`item_unknown`, `shipping_unknown`, `tax_unknown`, `fee_unknown`).
3. `amount_upper_bound` ≤ cap: **`meets`**, no reasons. If an estimate was included, `uses_estimate` is true and `qualifier` is set (section 8.2).
4. Otherwise the point estimate is under the cap but the upper bound is over it: **`unknown`**, reason `estimated_tax_upper_bound_exceeds_cap`. Fail closed: the offer might qualify, but Lookout cannot show it does.

Only `meets` passes the price check. `fails` and `unknown` are both not eligible. The distinction is for the user ("over the cap" vs "can't tell yet") and for hysteresis (section 10).

Components outside the basis never affect the result. An unknown tax does not matter under `item+shipping`.

### 9.4 Worked examples (cap $200.00)

The tax rate is a 7.25% fixture rate with `shipping_taxable` true, known exactly (`rate = upper_rate`). Real rates come from PR 23.

| Offer | `item+shipping` | `item+shipping+tax` | Vectors |
|---|---|---|---|
| $189 + $18 shipping | $207.00 → `fails` (`exceeds_cap`) | $207.00 × 1.0725 = $222.0075 → $222.01 → `fails` | 001, 002 |
| $189 + $5 shipping | $194.00 → **`meets`** | $194.00 × 1.0725 = $208.065 → $208.07 → `fails` | 003, 004 |
| $189 + unknown shipping | `unknown` (`shipping_unknown`) | `unknown` (`shipping_unknown`, `tax_unknown`: tax on unknown shipping is unknown) | 005, 006 |

## 10. Events, hysteresis and re-notification

This section defines when `constraint_met` fires. PR 24 adds `new_match`, `price_drop`, `restock` and `listing_removed`, and uses the same rule for reads that do not succeed.

### 10.1 State

Lookout keeps hysteresis state per pair of (target revision, offer):

- `armed`: whether a `constraint_met` may fire. It starts as `true`.
- `eligible`: the result of the last successful evaluation. It starts as `null`.
- `ineligible_since`: when the offer was first seen definitely ineligible after it last fired. It starts as `null`.

A new target revision (for example the user changes the cap) starts fresh state for every offer. A changed constraint is a new question.

### 10.2 Policy

| Field | Default | Meaning |
|---|---|---|
| `rearm_margin_bps` | 250 (2.5%) | Margin as a fraction of the cap. |
| `rearm_margin_min` | $1.00 | The smallest margin. |
| `cooldown_seconds` | 86400 (24 h) | How long an offer has to stay definitely ineligible to re-arm. |

`margin = max(rearm_margin_min, round_half_up(cap × rearm_margin_bps / 10000))`. For a $200.00 cap the margin is $5.00.

### 10.3 Reasons, definite and unresolved

The **unresolved** reasons are `item_unknown`, `shipping_unknown`, `tax_unknown`, `fee_unknown`, `estimated_tax_upper_bound_exceeds_cap`, `condition_unknown`, `availability_unknown`, `destination_unknown` and `identity_unconfirmed`.

An ineligible evaluation is **definite** if at least one of its reasons is not unresolved. For example, `exceeds_cap` or `not_in_stock` is definite. An evaluation whose only reason is `shipping_unknown` is unresolved. A confirmed `removed` read is definite (`listing_removed`).

### 10.4 Rules per read

- **A read that does not succeed** (`blocked`, `login_required`, `missing_price`, `error`) changes nothing. Eligibility, `armed` and `ineligible_since` stay as they were. It fires nothing. It neither starts nor extends nor interrupts a cooldown. The offer's freshness gets older, and that is shown separately.
- **A successful read (`ok`)** is evaluated fully, then:
  - **Eligible.** Set `ineligible_since` to `null`. If `armed`, fire `constraint_met` and set `armed` to `false`.
  - **Ineligible and unresolved.** `eligible` becomes `false`. Nothing else changes. An unknown is not evidence that the offer left the cap, so it neither re-arms nor counts towards the cooldown.
  - **Ineligible and definite, while not armed.** Re-arm (set `armed` to `true` and `ineligible_since` to `null`) if either of these holds:
    - **Margin:** the cap result is `fails` and `known_amount` ≥ cap + margin.
    - **Cooldown:** `ineligible_since` is set and the read time minus `ineligible_since` ≥ `cooldown_seconds`.

    Otherwise, if `ineligible_since` is `null`, set it to this read's time.
  - **Ineligible while armed.** Nothing changes besides `eligible`.
- **A `removed` read** is handled like a successful read that is definitely ineligible with reason `listing_removed`.

### 10.5 Examples (cap $200.00, `item+shipping`, free shipping, default policy)

- **Flapping:** 199.00 (fires) → 201.00 → 199.50 → 199.00. One event. $201.00 is under $205.00, so it does not re-arm, and the time between reads is well under 24 h (vector `018`).
- **Margin boundary:** 199.00 (fires) → 204.99 → 199.00 (no event) → 205.00 (re-arms) → 198.00 (fires). Two events (vector `019`).
- **Cooldown:** 199.00 (fires) → 201.00 at +1 h → blocked at +12 h → 201.00 at +25 h (24 h after +1 h, re-arms) → 199.00 at +26 h (fires) (vector `020`).
- **Reads that did not succeed (the PR 15 replay):** 219.00 → blocked → 189.00 (fires) → error → 189.00 → shipping unknown → 189.00. One event and no removal (vector `021`).

Hysteresis is per offer. Two different offers that both qualify each fire once. PR 22 and PR 24 decide how those are grouped into notifications.

## 11. Reason codes

| Code | Check | Definite or unresolved |
|---|---|---|
| `accessory_only` | identity | definite |
| `quantity_not_one` | identity | definite |
| `bundles_not_accepted` | identity | definite |
| `bundle_with_other_products` | identity | definite |
| `model_mismatch` | identity | definite |
| `attribute_mismatch` | identity | definite |
| `identity_conflict` | identity | definite |
| `identity_unconfirmed` | identity | unresolved |
| `condition_not_accepted` | condition | definite |
| `condition_unknown` | condition | unresolved |
| `currency_not_usd` | region | definite |
| `not_shippable_to_destination` | region | definite |
| `destination_unknown` | region | unresolved |
| `not_in_stock` | availability | definite |
| `availability_unknown` | availability | unresolved |
| `listing_removed` | availability | definite |
| `exceeds_cap` | price | definite |
| `item_unknown`, `shipping_unknown`, `tax_unknown`, `fee_unknown` | price | unresolved |
| `estimated_tax_upper_bound_exceeds_cap` | price | unresolved |

`identity_conflict` is definite even though it says "ambiguous". The listing's own data contradicts itself, and waiting does not resolve it. A human has to look at it (PR 26 feedback).

Reason lists are sets. Order carries no meaning.

## 12. Open questions

- **Q1. Bundles by default.** v1 accepts bundles where everything except the product is an accessory or a service, and compares the whole bundle price with the cap. Should a target be able to require "product only"? (`bundles: reject` exists for that. The question is whether `accept` is the right default.)
- **Q2. Model-number variants.** Color and region suffixes (`WH-1000XM5/B`, `WH1000XM5/S`) are distinct after normalization. v1 requires PR 19 to list every accepted variant explicitly. A suffix-stripping rule per brand could come later, with evaluation data from PR 05.
- **Q3. Fees on the `item+shipping` basis.** Fees are included because they are unavoidable. If users read "including shipping" literally, a separate `item+shipping+fees` basis would be needed.
- **Q4. Rounding of upper bounds.** Half up, the same as charged tax. Rounding the upper bound up instead would be stricter by at most half a cent.
- **Q5. Alaska and Montana local taxes.** Alaska has local sales taxes. Some Montana resort areas have local resort taxes. PR 23 decides whether these resolve exactly by ZIP or use an upper bound.
- **Q6. Targets without a cap.** PR 01's target allows no `max_price`. Then the price check is skipped and the cap evaluation is `null`. The vectors here always have a cap.
