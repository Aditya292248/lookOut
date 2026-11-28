# /// script
# requires-python = ">=3.11"
# dependencies = ["jsonschema[format-nongpl]>=4.23"]
# ///
"""Validate Lookout's contract schemas and the worked example.

Usage:
    uv run scripts/validate_contracts.py [--extra-schemas DIR ...]

Checks, in order:
  1. every contracts/schemas/*.schema.json is a valid draft 2020-12 schema;
  2. every $ref in every schema resolves;
  3. every step in contracts/examples/*/manifest.json validates against the
     schema it names, and every schema is exercised by the example;
  4. cross-field rules JSON Schema cannot express;
  5. negative cases are rejected (for example, a discovery candidate that
     carries a price).

--extra-schemas adds schema files from another directory. It exists so the
contracts can be checked against a stand-in pricing.schema.json before PR 02
lands; it never overrides a file in contracts/schemas.

Exits non-zero on any failure.
"""

from __future__ import annotations

import argparse
import copy
import json
import sys
from pathlib import Path
from typing import Any, Iterator

from jsonschema import Draft202012Validator
from jsonschema.exceptions import ValidationError
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_DIR = ROOT / "contracts" / "schemas"
EXAMPLES_DIR = ROOT / "contracts" / "examples"
# Virtual base so relative refs such as "common.schema.json#/$defs/X" resolve
# without touching the network or the filesystem layout.
BASE = "https://lookout.invalid/contracts/schemas/"

failures: list[str] = []


def ok(msg: str) -> None:
    print(f"ok    {msg}")


def fail(msg: str) -> None:
    failures.append(msg)
    print(f"FAIL  {msg}")


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_schemas(extra_dirs: list[Path]) -> dict[str, Any]:
    schemas = {p.name: load_json(p) for p in sorted(SCHEMA_DIR.glob("*.schema.json"))}
    for d in extra_dirs:
        for p in sorted(d.glob("*.schema.json")):
            if p.name in schemas:
                fail(f"--extra-schemas {p} would shadow contracts/schemas/{p.name}")
                continue
            schemas[p.name] = load_json(p)
            print(f"note  using extra schema {p}")
    return schemas


def iter_refs(node: Any) -> Iterator[str]:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str):
            yield ref
        for value in node.values():
            yield from iter_refs(value)
    elif isinstance(node, list):
        for value in node:
            yield from iter_refs(value)


def ref_file(ref: str, current: str) -> str:
    path = ref.split("#", 1)[0]
    return path or current


def make_validator(registry: Registry, ref: str) -> Draft202012Validator:
    return Draft202012Validator(
        {"$schema": "https://json-schema.org/draft/2020-12/schema", "$id": BASE + "_root", "$ref": ref},
        registry=registry,
        format_checker=Draft202012Validator.FORMAT_CHECKER,
    )


def errors_for(registry: Registry, ref: str, payload: Any) -> list[ValidationError]:
    return sorted(make_validator(registry, ref).iter_errors(payload), key=lambda e: list(e.absolute_path))


def instance_path(err: ValidationError, root: Any) -> str:
    """Slash-joined path of the offending value.

    jsonschema reports an error from a `false` subschema (for example
    `"properties": {"offer": false}`) at the parent object, without the
    property name. Recover it by finding the property whose value is the
    rejected instance.
    """
    parts = [str(p) for p in err.absolute_path]
    if err.validator is None and err.parent is None:
        node = root
        for p in err.absolute_path:
            node = node[p]
        if isinstance(node, dict):
            keys = [k for k, v in node.items() if v is err.instance]
            if len(keys) == 1:
                parts.append(keys[0])
    return "/".join(parts)


def describe(err: ValidationError, root: Any) -> str:
    where = instance_path(err, root) or "(root)"
    message = err.message if len(err.message) <= 200 else f"{err.message[:80]} ... {err.message[-110:]}"
    return f"{where}: {message}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--extra-schemas", type=Path, action="append", default=[], metavar="DIR")
    args = parser.parse_args()

    schemas = load_schemas(args.extra_schemas)

    # 1. Meta-validation.
    for name, schema in schemas.items():
        try:
            Draft202012Validator.check_schema(schema)
            ok(f"schema {name}")
        except Exception as exc:  # noqa: BLE001 - report every schema error
            fail(f"schema {name}: {exc}")

    registry = Registry().with_resources(
        (BASE + name, Resource.from_contents(schema, default_specification=DRAFT202012))
        for name, schema in schemas.items()
    )

    # 2. Every $ref resolves.
    graph: dict[str, set[str]] = {}
    for name, schema in schemas.items():
        graph[name] = set()
        resolver = registry.resolver(base_uri=BASE + name)
        bad = 0
        for ref in sorted(set(iter_refs(schema))):
            graph[name].add(ref_file(ref, name))
            try:
                resolver.lookup(ref)
            except Exception:  # noqa: BLE001
                bad += 1
                hint = " (PR 02 owns pricing.schema.json; pass --extra-schemas DIR)" if ref.startswith("pricing.") else ""
                fail(f"unresolved $ref {ref!r} in {name}{hint}")
        if not bad:
            ok(f"refs  {name}")

    # 3. Worked examples.
    reached: set[str] = set()
    payloads: dict[str, Any] = {}
    manifests = sorted(EXAMPLES_DIR.glob("*/manifest.json"))
    if not manifests:
        fail("no contracts/examples/*/manifest.json found")
    for manifest_path in manifests:
        example_dir = manifest_path.parent
        listed = set()
        for step in load_json(manifest_path)["steps"]:
            path = example_dir / step["file"]
            listed.add(step["file"])
            payload = load_json(path)
            payloads[f"{example_dir.name}/{step['file']}"] = payload
            reached.add(ref_file(step["schema"], ""))
            errs = errors_for(registry, step["schema"], payload)
            label = f"{example_dir.name}/{step['file']} against {step['schema']}"
            if errs:
                fail(label)
                for err in errs:
                    print(f"        {describe(err, payload)}")
            else:
                ok(label)
        unlisted = {p.name for p in example_dir.glob("*.json")} - listed - {"manifest.json"}
        for name in sorted(unlisted):
            fail(f"{example_dir.name}/{name} is not listed in manifest.json")

    # Every schema file is exercised, directly or through $refs.
    frontier = list(reached)
    while frontier:
        for nxt in graph.get(frontier.pop(), ()):
            if nxt not in reached:
                reached.add(nxt)
                frontier.append(nxt)
    missing = sorted(n for n in schemas if (SCHEMA_DIR / n).exists() and n not in reached)
    for name in missing:
        fail(f"schema {name} is not exercised by any example")
    if not missing:
        ok("coverage: every schema in contracts/schemas is exercised by the example")

    # 4. Cross-field rules.
    for key, payload in payloads.items():
        if isinstance(payload, dict) and "channel_type" in payload and "event" in payload:
            if payload["event_id"] == payload["event"]["event_id"]:
                ok(f"cross {key}: notification event_id equals event.event_id")
            else:
                fail(f"cross {key}: notification event_id differs from event.event_id")

    # 5. Negative cases: each mutation must be rejected.
    def find(suffix: str) -> Any:
        for key, payload in payloads.items():
            if key.endswith(suffix):
                return copy.deepcopy(payload)
        raise SystemExit(f"example ending in {suffix!r} not found")

    # Each case names the path where the error must be reported, so a case
    # cannot pass because some unrelated part of the payload is invalid.
    negatives: list[tuple[str, str, Any, str]] = []

    resp = find("_discovery_response.json")
    resp["candidates"][0]["price"] = {"amount_cents": 18900, "currency": "USD"}
    negatives.append(("discovery Response candidate with a price field", "discovery_provider.schema.json#/$defs/Response", resp, "candidates/0"))

    resp = find("_discovery_response.json")
    resp["candidates"][0]["claimed_identity"]["shipping"] = "5.00"
    negatives.append(("discovery candidate smuggling shipping in claimed_identity", "discovery_provider.schema.json#/$defs/Response", resp, "candidates/0/claimed_identity"))

    agent_out = {"candidates": [dict(find("_discovery_response.json")["candidates"][0], in_stock=True)]}
    negatives.append(("agent output candidate with in_stock", "discovery_provider.schema.json#/$defs/AgentOutput", agent_out, "candidates/0"))

    req = find("_discovery_request.json")
    req["lessons"] = [{"text": "prefer marketplace.example"}]
    negatives.append(("discovery Request with lessons before the Reflexion phase", "discovery_provider.schema.json#/$defs/Request", req, "lessons"))

    open_in = find("open_listing.input.json")
    open_in["action"] = "click"
    negatives.append(("source-tools open_listing with a click action", "source_tools.schema.json#/$defs/OpenListingInput", open_in, ""))

    track = find("_track_target.input.json")
    del track["idempotency_key"]
    negatives.append(("track_target without idempotency_key", "track_target.schema.json#/$defs/Input", track, ""))

    track = find("_track_target.input.json")
    track["constraints"]["max_price"] = {"amount": "200.00", "currency": "USD"}
    negatives.append(("track_target max_price as a decimal string instead of cents", "track_target.schema.json#/$defs/Input", track, "constraints/max_price"))

    obs = find("_observation_189_plus_18.json")
    obs["outcome"] = "blocked"
    negatives.append(("blocked observation carrying listing data (price, availability)", "offer.schema.json#/$defs/Observation", obs, "offer"))

    evt = find("_event_constraint_met.json")
    evt["data"]["evaluation"] = find("_get_matches.output.json")["matches"][0]["evaluation"]
    negatives.append(("constraint_met event whose evaluation is not eligible", "event.schema.json#/$defs/Event", evt, "data/evaluation/eligible"))

    for label, ref, payload, expected_path in negatives:
        errs = errors_for(registry, ref, payload)
        paths = [instance_path(e, payload) for e in errs]
        if not errs:
            fail(f"accepted {label}")
        elif expected_path not in paths or not all(p.startswith(expected_path) for p in paths):
            fail(f"rejected {label}, but not (only) at /{expected_path}")
            for err in errs:
                print(f"        {describe(err, payload)}")
        else:
            ok(f"rejects {label}")
            for err in errs[:3]:
                print(f"        {describe(err, payload)}")

    print()
    if failures:
        print(f"{len(failures)} failure(s)")
        return 1
    print("all contract checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
