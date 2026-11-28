# Test vectors

Test vectors are language-neutral data files. Each one pairs an input with the exact output the rules require. They are part of the contract: an implementation is correct only if it reproduces every vector.

## Pricing vectors (`pricing/`)

These encode [docs/pricing.md](../../docs/pricing.md). **PR 14 (basic matching and `get_matches`) implements against them.** Each vector's `required_from_pr` names the first PR that must pass it:

- 14: matching, with tax observed or unknown only.
- 15: the event log.
- 23: tax estimation.
- 24: the full event rules.

An implementation at PR N runs every vector with `required_from_pr` ≤ N. Later PRs add their own vectors and keep these passing.

Every file validates against the root of [`contracts/schemas/pricing.schema.json`](../schemas/pricing.schema.json):

```sh
uvx check-jsonschema --schemafile contracts/schemas/pricing.schema.json contracts/vectors/pricing/*.json
```

### Format

Each file is one JSON object:

| Field | Meaning |
|---|---|
| `id` | `NNN-short-name`, the same as the file name. Numbers are never reused. |
| `title` | One line describing the case. |
| `required_from_pr` | The first roadmap PR that must pass it (14, 15, 23 or 24). |
| `notes` | Optional. The arithmetic or the reasoning behind the case. |
| `spec_sections` | Sections of `docs/pricing.md` this vector exercises. |
| `kind` | `evaluation` or `sequence`. |
| `input` | See below. |
| `expected` | See below. |

**`kind: evaluation`** checks one offer against one target.

- `input.target` is an `EvaluationTarget`: identity spec, accepted conditions, an optional `max_price`, `cap_basis` and `ship_to`.
- `input.offer` is an `OfferObservation`: what one successful read found for that `ship_to`. Amounts are in the listing's currency, in minor units (`amount_minor`). `null` means unknown.
- `input.tax_rate` stands in for PR 23. It holds the rates for the target's ZIP and the product's category. `null` means no estimate is available. A `tax` component in the offer is tax the site displayed, which is observed and overrides the estimate.
- `expected` is an `OfferEvaluation`: identity, condition, `DeliveredPrice`, `CapEvaluation`, `eligible`, and every blocking reason.

**`kind: sequence`** checks hysteresis over a series of reads of one offer.

- `input.policy` is an optional `HysteresisPolicy`. If it is omitted, the defaults apply: a margin of max($1.00, 2.5% of the cap) and a cooldown of 24 h.
- `input.reads` lists reads in time order. A read with `outcome: ok` carries an `offer`. Any other outcome carries none.
- `expected.steps` has one entry per read: the cap result (`null` for reads that are not ok), eligibility after the read, whether the offer is armed after the read, and the events fired. `expected.event_count` is the total number of events.

### Comparing results

- `reasons` and `missing` are sets. Compare them without regard to order.
- Every other array is ordered. Delivered-price components are always in this order: `item`, `shipping`, `tax`, then fees in the order the listing gives them.
- An observed output component carries the `evidence_ref` of the input component it came from. Estimated and unknown components have `evidence_ref: null`.
- Amounts are exact integers. No tolerance is allowed.

### Fixtures, not real rates

Tax rates in these vectors are fixtures (for example `fixture:flat-7.25pct-exact`). They are chosen to exercise the rules, including half-up rounding at exactly half a cent. They are not the real rates for the ZIP codes used. Real rates, with their sources and dates, come from PR 23. The GTIN `012345678905` is the standard example UPC.

### Changing a vector

A vector changes only together with the section of `docs/pricing.md` that it encodes, in the same PR. If an implementation disagrees with a vector, fix the implementation, unless the PR also changes the spec.

### Index

| Vector | PR | Case |
|---|---|---|
| 001–006 | 14 | The roadmap's worked-examples table: $189 + $18, $189 + $5 and $189 + unknown shipping, under `item+shipping` and `item+shipping+tax` (7.25% tax displayed by the site) |
| 007 | 14 | Unknown tax under `item+shipping+tax` |
| 008 | 23 | Estimated tax whose upper bound crosses the cap |
| 009 | 23 | Estimated tax that meets the cap, with `estimated_tax_upper_bound` |
| 010 | 14 | A total exactly equal to the cap meets it (the cap is inclusive) |
| 011 | 23 | A state with no sales tax (Oregon) |
| 012 | 14 | An offer not priced in USD |
| 013 | 14 | The previous generation (XM4 for an XM5 target) |
| 014 | 14 | An accessory-only listing |
| 015 | 14 | A bundle that includes the product |
| 016 | 14 | A known marketplace fee under `item+shipping` |
| 017 | 14 | A used grade below the target's minimum |
| 018 | 24 | Hysteresis: 199 → 201 → 199.50 → 199 fires once |
| 019 | 24 | Hysteresis: the re-arm margin boundary |
| 020 | 24 | Hysteresis: re-arm after the cooldown, with a blocked read in between |
| 021 | 15 | Every outcome that does not succeed, plus an unknown shipping read, in the middle of a sequence |
| 022 | 14 | A target with no `max_price` |
| 023 | 14 | The `model` attribute is normalized like a model number |
| 024 | 14 | A model number that conflicts with a matching GTIN |
| 025 | 23 | The $189 + $5 worked example with estimated 7.25% tax (half-up rounding) |
| 026 | 24 | A confirmed removal counts toward the cooldown |
