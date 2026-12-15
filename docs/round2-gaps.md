# Round 2 audit: gaps against the serious-system bar

Audit of 2026-12-15. Tests, evals, the offline demo and the run API all work. The gaps:

## The demo does more than the API
- **The shared inbox lives only in the replay and the browser.** The run API knows the four library flows, but not the inbox the product is named after. There is no endpoint to take in an email, no stored decision, no draft, no review queue and no approval. Approving a draft, settling a review item and changing the threshold happen only in the browser.
- The inbox settings (how sure the model must be, lead approval amount, archive newsletters) exist only in `world.json` and the browser. The service has no inbox settings, and no ranges for any setting.
- Known customers can't be changed without editing code.

## Platform
- Auth is the `X-User` header only: no API keys and no rate limits.
- There are no incoming signed webhooks (a Gmail push or an n8n HTTP node) and no outgoing webhooks. Slack alerts are only posted as steps inside library runs.
- `seen_invoices` (the duplicate invoice check) is kept in memory, so after a restart a resent invoice posts twice.
- The schema is one list written once, with no ordered migrations.
- Runs have no paging, search or filters, and there are no CSV exports.
- There is no worker process: jobs only run inside a request or the demo.
- There is no If-Match on anything a person edits.

## Missing smart features a client would pay for
- Nothing learns from reviewers. When people keep accepting POs from a domain the workflow doesn't know, nobody is told to add it.
- Nothing watches the queue: no alert when drafts wait too long and no alert when complaints cluster (a carrier breaking boxes).
- Agents approve one draft at a time, with no bulk approve, no preview and no undo.

## UI
- A teal top bar with ten tabs, like the round 1 shell of the other demos. Nothing guides a first visit.
- The new service parts (alerts, suggestions, keys, webhooks, exports) have no view.

## Plan for tonight
1. Ordered migrations, API keys, rate limits, signed incoming webhooks handled once, signed outgoing webhooks, persisted duplicate-invoice check, settings with ranges.
2. The inbox in the service: emails in through a signed webhook or the API, then processing jobs running the same `src/core.js` through node. Side effects go through idempotent adapters. The API covers mail list, search, filters and paging, mail detail, draft edit with re-check, approve and discard with If-Match and approver rules, and review resolve with an outcome.
3. Bulk approve with a preview and an undo window: approval queues a delayed send job that undo cancels.
4. Sender suggestions learned from review outcomes, with a what-if over past mail and a versioned apply.
5. Watches: approval SLA escalation and complaint clusters, each alerting once on Slack and through an outgoing webhook. CSV exports and a worker command, plus a worker in Docker Compose.
6. A new shell (sorting-rack rail instead of the top tabs), bulk approve with undo, suggestions with a live what-if, an Ops view, and a first-run tour.
