# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema[format-nongpl]>=4.23"]
# ///
"""Validate Lookout's contract schemas and the worked example.

    uv run scripts/validate_contracts.py [--extra-schemas DIR]

1. Every contracts/schemas/*.schema.json is valid draft 2020-12 and all its
   $refs resolve.
2. Every step in contracts/examples/*/manifest.json validates against the
   schema it names.
3. A few payloads that break core rules are rejected.

--extra-schemas adds *.schema.json files from another directory (for example
PR 02's pricing.schema.json before it is merged). It never overrides a file in
contracts/schemas. Exits non-zero on any failure.
"""

import argparse
import copy
import json
import sys
from pathlib import Path

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

ROOT = Path(__file__).resolve().parent.parent
SCHEMAS = ROOT / "contracts" / "schemas"
EXAMPLE = ROOT / "contracts" / "examples" / "target_to_alert"
BASE = "https://lookout.invalid/schemas/"  # virtual base for relative $refs


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def iter_refs(node):
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            yield node["$ref"]
        for value in node.values():
            yield from iter_refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from iter_refs(value)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--extra-schemas", type=Path, action="append", default=[])
    args = parser.parse_args()

    schemas = {p.name: load(p) for p in SCHEMAS.glob("*.schema.json")}
    for d in args.extra_schemas:
        for p in d.glob("*.schema.json"):
            schemas.setdefault(p.name, load(p))

    registry = Registry().with_resources(
        (BASE + name, Resource.from_contents(s, default_specification=DRAFT202012))
        for name, s in schemas.items()
    )
    failures = []

    def check(label, ok, detail=""):
        print(f"{'ok  ' if ok else 'FAIL'}  {label}{detail}")
        if not ok:
            failures.append(label)

    def errors(ref, payload):
        validator = Draft202012Validator(
            {"$id": BASE + "_root", "$ref": ref},
            registry=registry,
            format_checker=Draft202012Validator.FORMAT_CHECKER,
        )
        return list(validator.iter_errors(payload))

    # 1. Schemas and refs.
    for name, schema in sorted(schemas.items()):
        Draft202012Validator.check_schema(schema)
        resolver = registry.resolver(base_uri=BASE + name)
        bad = []
        for ref in set(iter_refs(schema)):
            try:
                resolver.lookup(ref)
            except Exception:
                bad.append(ref)
        check(f"schema {name}", not bad, f": unresolved {sorted(bad)}" if bad else "")

    # 2. Worked example.
    steps = load(EXAMPLE / "manifest.json")["steps"]
    payloads = {}
    for step in steps:
        payload = payloads[step["file"]] = load(EXAMPLE / step["file"])
        errs = errors(step["schema"], payload)
        check(
            f"{step['file']} against {step['schema']}",
            not errs,
            "".join(f"\n        {e.json_path}: {e.message[:200]}" for e in errs),
        )

    # 3. Core rules: each payload below must be rejected.
    def mutate(file, change):
        payload = copy.deepcopy(payloads[file])
        change(payload)
        return payload

    def candidate(p):
        return p["candidates"][0]

    negatives = [
        (
            "discovery candidate with a price",
            "discovery_provider.schema.json#/$defs/Response",
            mutate(
                "10_discovery_response.json",
                lambda p: candidate(p).update(price={"amount_cents": 18900, "currency": "USD"}),
            ),
        ),
        (
            "discovery candidate with in_stock",
            "discovery_provider.schema.json#/$defs/Response",
            mutate("10_discovery_response.json", lambda p: candidate(p).update(in_stock=True)),
        ),
        (
            "open_listing with a click action",
            "source_tools.schema.json#/$defs/OpenListingInput",
            mutate("08_source_tools.open_listing.input.json", lambda p: p.update(action="click")),
        ),
        (
            "track_target without idempotency_key",
            "track_target.schema.json#/$defs/Input",
            mutate("01_track_target.input.json", lambda p: p.pop("idempotency_key")),
        ),
        (
            "GTIN with letters",
            "track_target.schema.json#/$defs/Input",
            mutate(
                "01_track_target.input.json", lambda p: p["spec"].update(gtins=["01234567890A"])
            ),
        ),
        (
            "blocked observation carrying listing data",
            "offer.schema.json#/$defs/Observation",
            mutate("11_observation_189_plus_18.json", lambda p: p.update(outcome="blocked")),
        ),
    ]
    for label, ref, payload in negatives:
        errs = errors(ref, payload)
        check(f"rejects {label}", bool(errs), f"\n        {errs[0].message[:200]}" if errs else "")

    print(f"\n{len(failures)} failure(s)" if failures else "\nall contract checks passed")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
