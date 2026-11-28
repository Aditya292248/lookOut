# Test vectors

Test vectors are language-neutral data files. Each one pairs an input with the results the rules require. They are part of the contract: an implementation is correct only if it reproduces every vector in its group.

## Pricing vectors (`pricing/`)

These encode [docs/pricing.md](../../docs/pricing.md). Each folder belongs to the PR that implements it:

| Folder | Implemented by | Covers |
|---|---|---|
| `pr14/` | PR 14, basic matching and `get_matches` | Identity, condition, currency, availability, delivered price and cap evaluation, with tax observed or unknown only |
| `pr15/` | PR 15, the event log | Reads that do not succeed never change eligibility, and the $219 → blocked → $189 replay |
| `pr23/` | PR 23, sales-tax estimation | Estimated tax, upper bounds, half-up rounding, and a state with no sales tax |
| `pr24/` | PR 24, the full event rules | Hysteresis: the margin, the cooldown, removals and sparse reads |

An implementation at PR N must pass every folder for that PR and every earlier one. Later PRs add vectors to their own folders.

Every file, including `_defaults.json`, validates against the root of [`contracts/schemas/pricing.schema.json`](../schemas/pricing.schema.json):

```sh
uvx check-jsonschema --schemafile contracts/schemas/pricing.schema.json \
  contracts/vectors/pricing/_defaults.json contracts/vectors/pricing/pr*/*.json
```

### Defaults and the merge rule

[`pricing/_defaults.json`](pricing/_defaults.json) holds one full `EvaluationTarget` and one full `OfferObservation`:

- The target is a Sony WH-1000XM5, used is fine, with a $200 cap on `item+shipping`, shipped to ZIP 60601.
- The offer is $189 + $18 shipping, used (good), in stock, with no tax shown.

A vector's `input.target` and `input.offer`, and the `offer` of each read in a sequence, are **JSON Merge Patches** ([RFC 7396](https://www.rfc-editor.org/rfc/rfc7396)) over those defaults:

- Objects merge recursively.
- `null` removes a member. For example, `"max_price": null` means no cap, and `"used_grade": null` means the grade is unknown.
- Arrays and scalars replace the default. So a patch that sets `components` gives the whole list.
- An omitted patch means the default, unchanged.

The merged target must validate against `EvaluationTarget`, and the merged offer against `OfferObservation`. `input.tax_rate` stands in for PR 23; it is not merged, and omitting it means no estimate is available. `input.policy` in a sequence is optional; without it the defaults apply: a margin of max($1.00, 2.5% of the cap) and a 24 h cooldown.

### Expected results

**Evaluation vectors.** `expected` lists assertions about the computed `OfferEvaluation`, keyed by path:

- Paths look like `cap_evaluation.amount` or `delivered_price.components[2].upper_bound`.
- `eligible` and `reasons` are always asserted. Other fields are asserted only where the vector tests them.
- Each value must equal the computed value exactly, with integer cents and no tolerance.
- A path ending in `reasons` or `missing` is compared as a set.
- Fields that are not listed are not compared, but the whole computed `OfferEvaluation` must still validate against its schema.
- Delivered-price components are always in this order: `item`, `shipping`, `tax`, then fees in listing order. So `components[2]` is always the tax.

**Sequence vectors.** `expected.steps` has one entry per read:

- the cap result, which is `null` for a read that is not `ok`;
- eligibility after the read, carried over by reads that change nothing;
- whether the offer is armed after the read;
- the events fired.

`expected.event_count` is the total number of events.

### Fixtures, not real rates

Tax rates here are fixtures, for example `fixture:flat-7.25pct-exact`. They are chosen to exercise the rules, including rounding exactly half a cent. They are not the real rates for the ZIP codes used; PR 23 brings the real rates, with sources and dates. The GTIN `012345678905` is the standard example UPC.

### Changing a vector

A vector changes only together with the section of `docs/pricing.md` it encodes, in the same PR. If an implementation disagrees with a vector, fix the implementation unless the spec is changing too. Vector numbers are never reused.

### Index

| Vector | Case |
|---|---|
| pr14/001–006 | The roadmap's worked-examples table: $189 + $18, $189 + $5 and $189 + unknown shipping, on both bases (7.25% tax displayed by the site) |
| pr14/007 | Unknown tax under `item+shipping+tax` |
| pr14/010 | A total exactly equal to the cap meets it: the cap is inclusive |
| pr14/012 | An offer not priced in USD |
| pr14/013 | The previous generation (XM4 for an XM5 target) |
| pr14/014 | A listing that is only an accessory |
| pr14/015 | A bundle that includes the product |
| pr14/016 | A known marketplace fee under `item+shipping` |
| pr14/017 | A used grade below the target's minimum |
| pr14/022 | A target with no `max_price` |
| pr14/023 | Model-number normalization (`wh1000xm5/B` with a matching GTIN) |
| pr14/024 | A model number that conflicts with a matching GTIN |
| pr15/021 | Every read outcome that does not succeed, and an unknown shipping read |
| pr23/008 | An estimated-tax upper bound that crosses the cap |
| pr23/009 | Estimated tax that meets the cap |
| pr23/011 | A state with no sales tax (Oregon) |
| pr23/025 | The $189 + $5 worked example with estimated tax (half-up rounding) |
| pr24/018 | 199 → 201 → 199.50 → 199 fires once |
| pr24/019 | The re-arm margin boundary |
| pr24/020 | Re-arming after the cooldown, with a blocked read in between |
| pr24/026 | A confirmed removal starts the cooldown |
| pr24/027 | Reads more than 24 h apart still re-arm |
