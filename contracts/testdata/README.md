# Test data

Each JSON file here is a test case: language-neutral data that pairs an input with the results the rules require. These are test data, not runnable tests: PR 14 adds the pytest runner that loads them. They are part of the contract, so an implementation is correct only if it reproduces every test case in its group.

## Pricing test cases (`pricing/`)

These encode [docs/pricing.md](../../docs/pricing.md). Each folder names the roadmap PR that must first pass it:

| Folder | Must pass from | Covers |
|---|---|---|
| `matching/` | PR 14, basic matching and `get_matches` | Identity, condition, currency, availability, delivered price and cap evaluation, with tax observed or unknown only |
| `read-failures/` | PR 15, the event log | Reads that do not succeed never change eligibility, and the $219 → blocked → $189 replay |
| `tax-estimate/` | PR 23, sales-tax estimation | Estimated tax, upper bounds, half-up rounding, and a state with no sales tax |
| `notify-once/` | PR 24, the full event rules | Hysteresis: the margin, the cooldown, removals and sparse reads |

An implementation at PR N must pass every folder for that PR and every earlier one. Later PRs add test cases to their own folders.

Every file, including `_defaults.json`, validates against the root of [`contracts/schemas/pricing.schema.json`](../schemas/pricing.schema.json):

```sh
uvx check-jsonschema --schemafile contracts/schemas/pricing.schema.json \
  contracts/testdata/pricing/_defaults.json contracts/testdata/pricing/*/*.json
```

### Defaults and the merge rule

[`pricing/_defaults.json`](pricing/_defaults.json) holds one full `EvaluationTarget` and one full `OfferObservation`:

- The target is a Sony WH-1000XM5, used is fine, with a $200 cap on `item+shipping`, shipped to ZIP 60601.
- The offer is $189 + $18 shipping, used (good), in stock, with no tax shown.

A test case's `input.target` and `input.offer`, and the `offer` of each read in a sequence, are **JSON Merge Patches** ([RFC 7396](https://www.rfc-editor.org/rfc/rfc7396)) over those defaults:

- Objects merge recursively.
- `null` removes a member. For example, `"max_price": null` means no cap, and `"used_grade": null` means the grade is unknown.
- Arrays and scalars replace the default. So a patch that sets `components` gives the whole list.
- An omitted patch means the default, unchanged.

The merged target must validate against `EvaluationTarget`, and the merged offer against `OfferObservation`. `input.tax_rate` stands in for PR 23; it is not merged, and omitting it means no estimate is available. `input.policy` in a sequence is optional; without it the defaults apply: a margin of max($1.00, 2.5% of the cap) and a 24 h cooldown.

### Expected results

**Evaluation test cases.** `expected` lists assertions about the computed `OfferEvaluation`, keyed by path:

- Paths look like `cap_evaluation.amount` or `delivered_price.components[2].upper_bound`.
- `eligible` and `reasons` are always asserted. Other fields are asserted only when the case is about them.
- Each value must equal the computed value exactly, with integer cents and no tolerance.
- A path ending in `reasons` or `missing` is compared as a set.
- Fields that are not listed are not compared, but the whole computed `OfferEvaluation` must still validate against its schema.
- Delivered-price components are always in this order: `item`, `shipping`, `tax`, then fees in listing order. So `components[2]` is always the tax.

**Sequence test cases.** `expected.steps` has one entry per read:

- the cap result, which is `null` for a read that is not `ok`;
- eligibility after the read, carried over by reads that change nothing;
- whether the offer is armed after the read;
- the events fired.

`expected.event_count` is the total number of events.

### Fixtures, not real rates

Tax rates here are fixtures, for example `fixture:flat-7.25pct-exact`. They are chosen to exercise the rules, including rounding exactly half a cent. They are not the real rates for the ZIP codes used; PR 23 brings the real rates, with sources and dates. The GTIN `012345678905` is the standard example UPC.

### Changing a test case

A test case changes only together with the section of `docs/pricing.md` it encodes, in the same PR. If an implementation disagrees with a test case, fix the implementation unless the spec is changing too. Test case numbers are never reused.

### Index

| Test case | What it checks |
|---|---|
| matching/001–006 | The roadmap's worked-examples table: $189 + $18, $189 + $5 and $189 + unknown shipping, on both bases (7.25% tax displayed by the site) |
| matching/007 | Unknown tax under `item+shipping+tax` |
| matching/010 | A total exactly equal to the cap meets it: the cap is inclusive |
| matching/012 | An offer not priced in USD |
| matching/013 | The previous generation (XM4 for an XM5 target) |
| matching/014 | A listing that is only an accessory |
| matching/015 | A bundle that includes the product |
| matching/016 | A known marketplace fee under `item+shipping` |
| matching/017 | A used grade below the target's minimum |
| matching/022 | A target with no `max_price` |
| matching/023 | Model-number normalization (`wh1000xm5/B` with a matching GTIN) |
| matching/024 | A model number that conflicts with a matching GTIN |
| read-failures/021 | Every read outcome that does not succeed, and an unknown shipping read |
| tax-estimate/008 | An estimated-tax upper bound that crosses the cap |
| tax-estimate/009 | Estimated tax that meets the cap |
| tax-estimate/011 | A state with no sales tax (Oregon) |
| tax-estimate/025 | The $189 + $5 worked example with estimated tax (half-up rounding) |
| notify-once/018 | 199 → 201 → 199.50 → 199 fires once |
| notify-once/019 | The re-arm margin boundary |
| notify-once/020 | Re-arming after the cooldown, with a blocked read in between |
| notify-once/026 | A confirmed removal starts the cooldown |
| notify-once/027 | Reads more than 24 h apart still re-arm |
