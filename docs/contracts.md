# Lookout contracts

This is the human guide to the JSON Schemas in [`contracts/schemas/`](../contracts/schemas/). The schemas are the source of truth. If this page disagrees with them, the schemas win.

All schemas use JSON Schema draft 2020-12. Objects are closed (`additionalProperties: false`), required fields are listed explicitly, and IDs are prefixed strings (`tgt_…`, `run_…`, `off_…`, `obs_…`, `mat_…`, `evt_…`, `fbk_…`, `ch_…`). Schemas refer to each other by relative filename, for example `common.schema.json#/$defs/TargetId`.

## Two MCP servers, two auth domains

| Server | Who calls it | Credential | Tools |
|---|---|---|---|
| **Public** | Assistants (Claude, ChatGPT, agent frameworks) | Long-lived per-tenant credential (PR 06). Every call is scoped to the tenant that credential resolves to. | `track_target`, `update_target`, `list_targets`, `stop_tracking`, `get_matches`, `get_events`, `report_feedback` |
| **Source tools** | Discovery agents only | Per-run bearer token, bound to one run and that run's source allowlist, expiring with the run (PR 16). | `list_sources`, `search_source`, `open_listing` |

The source-tools server is the security boundary. On the OpenAI Agents API, subagents cannot use function tools and tools cannot be restricted per subagent, so access policy (PR 10) is enforced by this server and never by a prompt. Its tools are read-only. No tool takes a click, a keystroke, a form field or a free navigation target, and `additionalProperties: false` rejects any attempt to add one.

The run token is never part of a serialized contract. `discovery_provider.schema.json` carries only the server URL and the token's expiry. The token itself reaches the adapter out of band, so it cannot leak into logs or traces.

## Agents return URLs, never prices

A discovery agent's output is a list of `{url, claimed_identity, rationale}` and nothing else (`discovery_provider.schema.json#/$defs/Candidate`). Both `Candidate` and `ProductIdentity` are closed, so a candidate that carries `price`, `shipping` or `in_stock` makes the whole response invalid. Lookout does not strip the field and continue. The source tools also omit price and stock from what they show the agent, so the agent has nothing to repeat back.

Price, shipping, tax and availability enter the system in exactly one place: an `Observation` (`offer.schema.json`) produced by Lookout's deterministic reader or a source adapter. Only an observation with `outcome: ok` may carry them. A blocked, login-walled or failed read carries no price and can never become a stock or removal event.

## Idempotency and concurrency

- **`track_target`** requires an `idempotency_key`. A retry with the same key returns the original target with `created: false`. It never creates a second target or a second discovery run.
- **`update_target`** requires `expected_revision`. A stale revision is rejected. Retrying an update that was already applied returns the current target with `changed: false`.
- **`stop_tracking`** is terminal and idempotent. Stopping a stopped target returns it with `changed: false`.
- **`report_feedback`** deduplicates on target, revision, match (or URL) and kind. A duplicate returns the original `feedback_id` with `duplicate: true`.
- **Events** have stable `event_id`s. Every delivery and every retry of an event, on every channel, carries the same ID. Receivers deduplicate on it.

## Cursors

Cursors are opaque, URL-safe strings. Clients store them and send them back unchanged, and never parse them.

- **`get_events`** reads the tenant's ordered event log. Omitting `cursor` starts at the oldest retained event. `next_cursor` is **always** returned, even on an empty page, so an assistant can poll with the last cursor it saw and resume exactly after the last event it read. `has_more` says whether more events are already waiting.
- **`list_targets` and `get_matches`** page through a listing. `next_cursor` is `null` on the last page. Match pages are a snapshot, not a log. Use `get_events` to follow changes.

## Clarify before paying

If `track_target` gets an ambiguous spec, for example a model that could be XM4 or XM5, the target starts in `lifecycle: needs_clarification` with `discovery.status: waiting_for_clarification`, and no paid discovery runs. The assistant answers by calling `update_target` with a user-supplied attribute. Attributes keep `source: user` apart from `source: inferred`, which always carries a confidence.

## Notifications

Channels (`webhook`, `email`, `ntfy`, `telegram`) are registered and verified per tenant, and targets refer to them by `channel_id`. An assistant therefore cannot point deliveries at an arbitrary URL. A `Notification` is one delivery attempt of one event. Its `message` is what a person reads. For webhooks it is also the signed request body, with the full event attached.

## Pricing references

Money and price breakdowns belong to PR 02, in `contracts/schemas/pricing.schema.json`. These contracts reference it and do not redefine it:

| Reference | Used by |
|---|---|
| `pricing.schema.json#/$defs/Money` | target `max_price` |
| `pricing.schema.json#/$defs/CapBasis` | target `cap_basis` |
| `pricing.schema.json#/$defs/DeliveredPrice` | observation, match and event prices |
| `pricing.schema.json#/$defs/CapEvaluation` | match and event cap checks |

`PriceComponent` is reached through `DeliveredPrice` and `CapEvaluation`.

## Worked example

[`contracts/examples/target_to_alert/`](../contracts/examples/target_to_alert/) is the roadmap story as 24 payloads. `manifest.json` names the schema each payload must validate against.

1. **Create and clarify (steps 01–04).** `track_target` asks for Sony WH-1000X headphones under $200 `item+shipping`, ship to 10001. The model is ambiguous, so the assistant clarifies with `update_target`.
2. **Discovery (steps 05–10).** The discovery request goes out, the agent makes source-tool calls, and the discovery response comes back with one candidate URL. The provider session is deleted.
3. **First read (steps 11–13).** Lookout's reader sees $189 + $18 shipping = $207, which fails the cap. `get_matches` shows the match as ineligible.
4. **The change (steps 14–15).** A scheduled read sees shipping drop to $5, for $194. One `constraint_met` event is emitted.
5. **Delivery (steps 16–18).** The assistant reads the event through `get_events`. The webhook body carries the same `event_id`.
6. **Wrap-up (steps 19–24).** `report_feedback`, `list_targets`, `stop_tracking`.

## Validating

```sh
uv run scripts/validate_contracts.py
```

The script checks every schema against the draft 2020-12 metaschema and resolves every `$ref`. It validates every example step and confirms that every schema is exercised by the example. It also checks cross-field rules and confirms that negative cases are rejected, for example a discovery candidate with a `price` field.

Until PR 02 lands, pass a stand-in pricing schema kept outside `contracts/schemas/`. It is used only where no committed file has the same name:

```sh
uv run scripts/validate_contracts.py --extra-schemas path/to/pricing-stub/
```

To check a single payload with a generic validator, point a wrapper schema containing `{"$ref": "<file>.schema.json#/$defs/<Name>"}` at the schemas directory and run `uvx check-jsonschema --schemafile wrapper.json payload.json`.

## Schema-to-PR map

| Schema | Defines | Built in |
|---|---|---|
| `common.schema.json` | IDs, timestamps, cursors, ship-to, condition, evidence | shared |
| `target.schema.json` | Spec, constraints, `ship_to`, `cap_basis`, revision, lifecycle, discovery state | 07, 08, 19 |
| `track_target` / `update_target` / `list_targets` / `stop_tracking` | Target lifecycle tools | 08 (text specs: 19) |
| `offer.schema.json` | Offer, seller, observation and read outcomes | 11, 12, 13 |
| `match.schema.json` | Match, eligibility checks, freshness | 14, 22 |
| `get_matches.schema.json` | Matches tool | 14 |
| `event.schema.json` | Five event types, stable IDs | 15, 24 |
| `get_events.schema.json` | Event log tool, cursor | 15 |
| `source_tools.schema.json` | Read-only source-tools MCP server | 16 (policy: 10) |
| `discovery_provider.schema.json` | DiscoveryProvider request and response, budget, agent output contract | 18, 20 (lessons: Reflexion phase) |
| `notification_channel.schema.json` | Channels and delivery payload | 25 |
| `report_feedback.schema.json` | Feedback tool | 26 |
| `pricing.schema.json` | Delivered price, components, cap basis | 02, 23 |
