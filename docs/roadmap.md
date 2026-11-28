# Lookout roadmap

This is a 30-PR plan from an empty repository to an invite-only production release. Learning from mistakes (Reflexion-style lessons) is a separate phase after PR 30.

## What the finished product does

A user tells their assistant: "Find these Sony headphones under $200 including shipping. Used is fine."

1. The assistant calls `track_target`. Lookout normalizes the request into an editable spec. If the model is ambiguous (XM4 vs XM5), the assistant clarifies **before** any paid discovery runs.
2. Lookout starts a discovery run. A coordinator agent and its subagents search retailers and resale marketplaces using Lookout's read-only source tools. They return candidate **URLs**.
3. Lookout reads each candidate itself. It finds $189 + $18 shipping = $207, which doesn't qualify under a $200 `item+shipping` cap. Lookout keeps watching.
4. Days later, a scheduled worker sees shipping drop to $5. The total is $194. Lookout emits one `constraint_met` event. No model call is involved.
5. The user hears about it through a direct notification (email / ntfy / Telegram), the assistant's next `get_events` call, or a signed webhook for agent frameworks that host a receiver.

## Design decisions

1. **Two MCP servers.**
   - The **public server** exposes seven tools to assistants: `track_target`, `update_target`, `list_targets`, `stop_tracking`, `get_matches`, `get_events`, `report_feedback`.
   - The **source-tools server** is called only by discovery agents. It has per-run scoped bearer tokens and an allowlist bound to the target, and access policy is enforced server-side, never in a prompt.
   - Managed agent platforms call tools over MCP. On the OpenAI Agents API, subagents cannot use function tools and tools cannot be restricted per subagent, so this boundary is the security boundary.
   - The source tools are built on browser-use's `BrowserSession` and actor `Page` API. They are **not** browser-use's general MCP server, which exposes clicking, typing and free navigation.
2. **Agents return URLs, never prices.** Discovery output is `{url, claimed_identity, rationale}`. Price, shipping, tax and stock always come from Lookout's deterministic reader or a source adapter. This keeps search-snippet hallucinations and prompt-injected listing pages from ever producing an alert.
3. **A pluggable `DiscoveryProvider`.**
   - The OpenAI Agents API adapter is the primary provider.
   - A local adapter, running a tool loop on any supported LLM provider, keeps Lookout usable without beta access, outside OpenAI-supported regions, or under stricter privacy requirements.
4. **Direct notifications are first class.** Consumer assistants cannot receive webhooks, and MCP notifications don't reach a closed chat. Webhooks are for developer integrations.
5. **Intent before paid create.**
   - Persist the discovery-run row first.
   - Create the provider session tagged with the run ID.
   - Record the provider session ID.
   - On restart, list provider sessions and reconcile or delete orphans before starting new paid work.
6. **Bounded-overrun budgets.** Provider usage is best effort and there is no cancel endpoint, so Lookout:
   - sets the provider spend control on create;
   - enforces its own wall-clock and turn caps, and deletes the session on breach;
   - reconciles usage per turn afterwards.

   The promise is a bounded overrun, not an exact ceiling.
7. **Fail closed, notify once.**
   - An unknown cost component never qualifies an offer under a cap that includes it.
   - Re-notification uses hysteresis, so a price flapping 199 ↔ 201 fires once.
   - A blocked or failed read never becomes a stock or removal event.
8. **Tenant isolation from the first migration.** Every row carries `tenant_id`, enforced with Postgres row-level security.

### OpenAI Agents API notes (verified against the beta, Nov 2026)

- **Request shape.** Endpoints live under `/v1/agents/sessions` and need the `OpenAI-Beta: agents=v1` header. Creation is asynchronous (`in_progress` → `idle`), so judge success by the **turn** status.
- **Usage.** It is reported on turns (`GET /v1/agents/sessions/{id}/turns`). Session-level `usage` may stay `null`.
- **Fixed overhead.** Expect about 6.7k input tokens of harness overhead per turn, paid by the coordinator and by every subagent. Size budgets as `overhead × (1 + subagents) × turns` plus real work. Default to 2–3 concurrent subagents until measurements justify more (the platform default is 6).
- **Deletion.** `DELETE /v1/agents/sessions/{id}` works, and cleanup is asynchronous on the provider side. Session state is retained until deleted. The API is not eligible for zero data retention, and processing is US-only. Lookout deletes each session after hand-off.
- **Hung calls.** A hung client call can leave an orphaned session. Listing sessions finds it. See decision 5.

## Pricing model

- **Delivered price.** `delivered_price = item + shipping + tax + known_fees`.
- **Provenance.** Each component carries provenance: `observed` > `estimated` > `unknown`.
- **Cap basis.** Each target sets `cap_basis`: `item`, `item+shipping` (default) or `item+shipping+tax`. It also sets a `ship_to` US ZIP code, because shipping and tax depend on the destination.
- **Observed tax.** The site displays tax for the ship-to ZIP. This is rare before checkout.
- **Estimated tax (PR 23).**
  - Rate: ZIP → state + local combined rate × a category taxability flag.
  - Cap check: uses the **upper bound** of the estimate (the state's maximum combined rate when the local rate is uncertain). Events say "qualifies with estimated tax ≤ $X".
  - States without a statewide sales tax (OR, MT, NH, DE; AK has local taxes only) resolve exactly.
  - Marketplace-facilitator laws mean marketplaces collect tax on used and private-seller listings too.
- **Rate data.**
  - State base rates are a checked-in table with source and date.
  - Local rates come from state-published files where their terms allow, otherwise from a user-supplied override.
  - Commercial rate APIs are optional adapters.
- **Worked examples** (cap $200):

| Offer | `item+shipping` | `item+shipping+tax` (7.25%) |
|---|---|---|
| $189 + $18 shipping | $207 → fails | $222.01 → fails |
| $189 + $5 shipping | $194 → **meets** | $208.07 → fails |
| $189 + unknown shipping | unknown → does not qualify, surfaced as "shipping unknown" | same |

## Milestone 1 — Product contract

| PR | Deliverable | Acceptance check |
|---|---|---|
| 01 | MCP and discovery contracts | Schemas for the seven public tools, the source-tools MCP surface, `DiscoveryProvider` request/response (URLs, claimed identity, rationale; no prices) and notification channels. One complete target-to-alert example validates against every schema. |
| 02 | Matching and pricing rules | Spec covering product identity, condition, currency, `cap_basis`, `ship_to`, tax provenance, fail-closed and hysteresis. The worked-examples table above is encoded as test vectors. |
| 03 | Source qualification | First category is US consumer headphones. One live source and one fallback are verified. Each records how it supports discovery, refresh, price and stock, and its access basis (API terms, ToS, robots). |
| 04 | Repository and CI | Python MCP server and worker skeletons, migrations with `tenant_id` + RLS, minimal OpenTelemetry spans keyed by `target_id`/`run_id`, container builds, CONTRIBUTING. A clean checkout passes the same checks as CI. |
| 05 | Evaluation baseline | About 30 labeled targets: genuine matches, accessories, wrong variants and independently found missed offers, each with **archived page snapshots** (HTML + structured data) so later evaluations run on frozen inputs. A held-out split is reserved before any tuning. |

## Milestone 2 — One reliable watch

| PR | Deliverable | Acceptance check |
|---|---|---|
| 06 | MCP authentication | A real client connects over Streamable HTTP. Each credential resolves to a tenant. Revoked credentials stop working. |
| 07 | Target ownership and revisions | Target specs, constraints, lifecycle and revision history persist. Two tenants track the same item without seeing each other's watches. |
| 08 | Target lifecycle tools | URL-based `track_target`, `update_target`, `list_targets`, `stop_tracking`. A retried create returns the original target. A stopped watch emits nothing further. |
| 09 | Durable jobs and discovery runs | Leases, retries, cancellation and a discovery-run record holding the provider session ID, written before the paid create. A restarted worker reconciles existing runs (including orphaned provider sessions) before starting new paid work. |
| 10 | Source access policy | Source permissions, robots rules, domain limits and destination checks apply to HTTP and browser access. Denied and login-required routes produce recorded outcomes. |
| 11 | Structured product-page reader | Extracts the selected offer from embedded product data (JSON-LD, microdata). A crossed-out price, a different variant or a recommended accessory cannot replace the actual offer price. |
| 12 | First live source adapter | Find offers and refresh one offer against the first source, returning evidence. Blocked request, missing price and confirmed removal are distinct outcomes. |
| 13 | Offer identity and history | Stable seller-offer IDs. Observed price, shipping, tax, availability and timestamp are stored. The last successful observation survives a failed check. |
| 14 | Basic matching and `get_matches` | Compact matches with identity confidence, eligibility and freshness. Delivered price uses observed-or-unknown tax. Every hard constraint is evaluated against a single offer. |
| 15 | Event log and `get_events` | Transitions and events commit atomically. Replaying $219 → blocked → $189 → $189 under a $200 cap yields one qualifying event, zero false removals, and a cursor that resumes correctly. |

**Checkpoint:** a real assistant submits a URL, leaves, and later retrieves a verified change.

## Milestone 3 — Discovery

| PR | Deliverable | Acceptance check |
|---|---|---|
| 16 | Source-tools MCP server on browser-use | Narrow read-only tools: open a permitted public listing, return relevant evidence. Isolated `BrowserSession` per read, per-run scoped tokens, and the access policy from PR 10 enforced server-side. Verified on a JavaScript-rendered price and on two concurrent reads that don't mix pages. |
| 17 | Scheduling and backoff | Separate cadences and last-success timestamps for known-offer refresh and incremental new-listing search. Rate limits are coordinated across workers. A blocked source backs off without affecting healthy sources or turning stale observations into stock changes. |
| 18 | Discovery budgets and usage | Spend is reserved before session creation. Provider spend control is set, Lookout's own wall-clock and turn caps are enforced, and the session is deleted on breach. Usage is reconciled per turn. Budget exhaustion is exposed to the caller. Retried jobs never spend the same reservation twice. A periodic sweep finds orphaned provider sessions. |
| 19 | Text target normalization | Descriptions become editable specs that keep user-supplied and inferred attributes separate, so an assistant can correct the model or variant before discovery spends money. |
| 20 | Discovery providers | The OpenAI Agents API adapter creates a real session when `track_target` requests discovery. It supplies the normalized target, the source-tools MCP server, a JSON-schema output contract, the budget and subagents for independent source searches. It persists the session ID, validates returned candidates, hands verified offers to tracking workers, and deletes the session after hand-off. A local adapter implements the same interface. Rediscovery runs on its own cadence. |

**PR 20 acceptance test:**

1. Submit a target through MCP.
2. Inspect the trace and find the provider session ID, subagent searches, tool results, candidate evidence and recorded usage.
3. Confirm the session was deleted.
4. Show that a worker observes a later price change and emits an event without another model call.

## Milestone 4 — Shopping-agent experience

| PR | Deliverable | Acceptance check |
|---|---|---|
| 21 | Photo targets | Private photo uploads, vision normalization and provider disclosure, with **expiry and deletion shipped in this PR**. Shows both a successful identification and an ambiguous photo that requires clarification. Only the evidence needed for discovery leaves the deployment. |
| 22 | Offer grouping | Equivalent products are grouped across sites, keeping each seller's price, shipping, tax, condition and availability. Every alert names the exact qualifying offer. |
| 23 | Sales-tax estimation | ZIP-based rate tables with source and date, a category taxability flag, an upper-bound cap check and "estimated" labeling on events. Test vectors cover no-sales-tax states, a local-rate override and a tax-only cap crossing. |
| 24 | Complete event rules | `new_match`, `price_drop`, `restock`, `listing_removed`, `constraint_met`. Covers first observations, target edits, requalification, hysteresis, and shipping-only and tax-only changes that cross the cap. |
| 25 | Delivery: webhooks and direct notifications | Durable outbox, signatures, endpoint checks, retries and key rotation. If a receiver accepts a delivery but loses its acknowledgement, the retry carries the same event ID. Email / ntfy / Telegram channels use the same outbox and event IDs. |
| 26 | Feedback and failure evidence | `report_feedback` against a specific match and target revision, keeping reason and evidence. Duplicate reports count once. Each verified mistake records what Lookout observed and decided and how the mistake was verified. It is linked to the provider session and tool result, and classified as miss, wrong match, block or extraction error. This is the dataset the Reflexion phase consumes. |

## Milestone 5 — Operate and release

| PR | Deliverable | Acceptance check |
|---|---|---|
| 27 | Observability and privacy audit | One trace per target across MCP requests, provider sessions and subagents, browser reads, observations, spend and delivery. An operator can explain a missing alert. Deletion is tested end to end across photos, feedback, traces and provider-side sessions. |
| 28 | Self-hosting, backup and restore | Compose bundle with Lookout, Postgres, workers and the browser runtime. Documents provider credentials and exactly what data leaves the deployment for each discovery provider. A fresh install reaches its first agent-discovered watch. A restore into a fresh database resumes watches, cursors and pending deliveries without launching duplicate paid sessions. |
| 29 | Isolation, failure drills, load and cost | Two tenants run concurrently while browser workers, webhook dispatch and provider connections are interrupted. Isolation, recovery and stable event identity hold. Measures time to find a new listing, time to detect a change, delivery delay, discovery cost per run and cost per active target-day. |
| 30 | Invite-only canary and release | An invited cohort runs on the real OpenAI Agents API integration. Publishes the supported-source matrix, evaluation results, measured costs and an operator runbook after agreed reliability and privacy checks pass. |

## Release checkpoints

- **PR 15:** Lookout watches a known offer.
- **PR 20:** agent discovery finds an offer and hands it to a worker.
- **PR 30:** an outside developer can deploy and operate Lookout.

## After PR 30 — Reflexion phase

This phase builds on the failure evidence from PR 26, following Shinn et al., *Reflexion* (2023). Before starting it, grow the labeled set to roughly 200 cases. At n≈30 the 95% interval on precision is about ±14 percentage points, too wide to detect a realistic memory-on/off difference.

- **Candidate reflections.**
  - Versioned lessons with scope, evidence IDs, confidence and status.
  - Listing-page text can never activate a lesson directly.
  - Private target details stay tenant-scoped.
- **Lessons in discovery and matching.** Retrieve relevant lessons within a token budget, pass them to the next discovery run or matching decision, and record which version was used. Test cases: an accessory sold alone vs the same accessory bundled with the product.
- **Website-failure lessons.** Verified site lessons influence approved reading methods and polling cadence. A rendering lesson helps on a second listing. Repeated access denials produce zero false alerts.
- **Lesson lifecycle.**
  - Promotion, expiry, merge, demotion and rollback.
  - Independent evidence is required before a lesson's scope is broadened.
  - Operators can identify decisions affected by a harmful version.
- **Reflection evaluation.**
  - Memory on vs off, with frozen inputs and comparable budgets.
  - Report held-out precision and recall, site recovery, regressions and cost.
  - Report pass@k and pass^k over repeated runs, since discovery is stochastic.
- **Confidence scoring with embeddings.** Text and image similarity (pgvector) combined with verified attributes, calibrated on development data and tested on visually similar products from different generations.

## Mapping from the original 40-PR draft

| Original | Now |
|---|---|
| 01–10 | 01–10 (scope expanded per the design decisions) |
| 11 First live source adapter | 12 |
| 12 Offer identity and history | 13 |
| 13 Basic matching | 14 |
| 14 Event log | 15 |
| 15 Structured reader | 11 (moved earlier, because the adapter builds on it) |
| 16 Browser Use tools | 16 |
| 17 Scheduling + 18 Backoff | 17 (merged) |
| 19 Session budgets | 18 |
| 20 Agents API integration | 20 |
| 21 Text normalization | 19 (moved before discovery, which needs it) |
| 22 Photo targets | 21 |
| 23 Confidence scoring | Reflexion phase |
| 24 Offer grouping | 22 |
| — | 23 Sales-tax estimation (new) |
| 25 Event rules | 24 |
| 26 Signed webhooks | 25 (+ direct notifications) |
| 27 Feedback + 28 Failure evidence | 26 (merged) |
| 29–33 Reflections, lessons, lifecycle, evaluation | Reflexion phase |
| 34 Observability + 35 Privacy | 27 (merged; photo deletion moved to 21, session deletion to 20) |
| 36 Self-hosting + 37 Backup/restore | 28 (merged) |
| 38 Failure drills + 39 Load/cost | 29 (merged) |
| 40 Canary | 30 |
