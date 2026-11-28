# Lookout

Lookout is a product-watching service for AI assistants. You tell your assistant what you want — "Sony WH-1000XM5, used is fine, under $200 delivered" — and the assistant hands it to Lookout over MCP. Lookout finds matching offers, watches them, and reports back with evidence when one qualifies. Purchasing always stays with you.

**Status: pre-alpha, design phase.** There is no runnable code yet. The plan lives in [docs/roadmap.md](docs/roadmap.md).

## How it works

- **MCP server.** Any MCP-capable assistant can create, update and stop watches, and read matches and events.
- **Agent discovery.** An LLM agent decides where to look and returns candidate listing URLs. It never reports prices.
- **Deterministic watching.** Prices, shipping, tax and stock come from structured page data, source APIs, and read-only browser reads built on [browser-use](https://github.com/browser-use/browser-use). Refreshing a known offer makes zero LLM calls.
- **Evidence-first events.** Every alert names the exact offer, what changed, and when Lookout last verified it.

## Discovery providers

Lookout works with the OpenAI Agents API (beta). You bring your own API key. A local discovery adapter running on other LLM providers is planned, so the OpenAI integration stays optional.

v1 targets US retailers, USD, US shipping addresses and US sales tax.

## License

[Apache-2.0](LICENSE)
