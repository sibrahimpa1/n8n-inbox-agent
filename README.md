# Mailroom: workflow automation with n8n, Make and Zapier, with shared rules and a run API

A library of importable workflows for n8n, Make and Zapier, one set of validation rules they all call, and a run API with retries, idempotency and an error queue. The lead workflow is an n8n agent for a shared inbox like orders@. Claude reads every email: purchase orders and their PDFs, quote requests, complaints, "where is my order" and supplier invoices. It extracts the fields, and code checks them against the price list, the PO total, known customers and the Orders sheet. The workflow then writes to Google Sheets, HubSpot or the helpdesk. Every reply is saved as a Gmail draft for a person to approve; there is no send node. Lookalike senders, bank-detail changes, prices that don't match and anything Claude is unsure about go to a person. Every external call retries, and whatever still fails lands in an error queue instead of disappearing.

**Live demo: https://sibrahimpa1.github.io/n8n-inbox-agent/**

The demo replays a Monday at orders@ for a made-up dental supply distributor. A short tour starts on the first visit. Mail is sorted into a rack of slots by route. You can sign in as an agent or as the operations lead, approve drafts one by one or in bulk with a preview and an undo window, and settle the review queue. Accept two orders from a practice the workflow doesn't know, and Mailroom suggests adding the customer, with a what-if over the mail it already saw. The Ops page shows the same day run through the service: the signed webhook from n8n, the complaint watch that spotted three damaged deliveries on one carrier, outgoing webhooks, API keys and exports. The workflow library and its n8n, Make and Zapier exports are there too.

![Inbox with the path each email took through the workflow](docs/screenshots/inbox.png)

## What it does

| Email | What happens |
|---|---|
| Purchase order (PDF attached) | Lines checked against the price list and the stated total. The PO is upserted into the Orders sheet by PO number, so a resent PO stays one row with one confirmation. A confirmation is drafted. |
| Quote request | Prices come from the price list, not the model. A HubSpot deal is created and a quote reply drafted. Quotes over a set amount need the operations lead. |
| Complaint or question | A helpdesk ticket is opened, with high priority for damaged or wrong items, and an apology is drafted. Automated senders get a ticket but no reply. |
| "Where is my order?" | The PO is looked up in the Orders sheet and a reply with the carrier and tracking is drafted. An unknown PO goes to a person. |
| Supplier invoice | Appended to the accounts payable sheet. |
| Out-of-office, newsletters, duplicates | Stopped before any model call: no reply loops, no double processing when the trigger fires twice. |
| Lookalike domain, bank-detail change | Held for a person and flagged as possible phishing. They can never be approved in the workflow. |

Card numbers (Luhn-checked) and IBANs are removed before the model or any sheet sees the text.

## The workflow library

Each workflow is written once as a spec in `workflow/library.py` and exported to `workflow/library/`: an n8n workflow to import, a Make scenario blueprint and the Zapier step list (Zapier has no import format). The steps that decide something call the shared rules in `workflow/rules.py` through the run API, so a lead, an invoice or an order is judged the same way in every tool.

| Workflow | What the rules decide |
|---|---|
| Website lead to HubSpot | Clean email and phone (E.164), refuse throwaway addresses and leads without consent, score with reasons; hot leads alert sales, the rest join nurture. Upsert by email, so a form sent twice is one contact. |
| Supplier invoice to a QuickBooks bill | Known vendor, lines add up, invoice number is new, due after the invoice date, bank account unchanged. A changed account is held as possible fraud. The invoice number is the idempotency key. |
| Shopify orders to the Orders sheet | Known SKUs, enough stock, reorder points; low stock alerts purchasing. Keyed by order id. |
| Monday KPI report | KPIs computed by code; any number in Claude's summary that isn't a KPI drops the summary for a template. |

Every export is checked before it ships: one trigger, every node reachable, every outside call retries three times and has an error path into the error queue, credentials referenced by name only, and no keys or tokens in the file. CI fails if an export is out of date.

![The workflow library: steps, exports and checks](docs/screenshots/library.png)

## The run API

`harness/service.py` and `harness/api.py` (FastAPI): `POST /api/validate/{flow}` for an HTTP step in any tool, `POST /api/runs/{flow}` to run the whole workflow, and the error queue with retry and drop. Runs are background jobs keyed by the trigger's idempotency key, outside calls are idempotent on run and step, people and the tools' service accounts have roles, and every action goes into a hash-chained audit log. Storage is SQLite (Postgres-ready); integrations sit behind adapters with mocks for the demo.

```bash
docker compose up -d                                              # http://localhost:8000/docs
KEY=$(docker compose exec runs python -m harness key make demo)    # printed once
curl -X POST localhost:8000/api/validate/lead-capture -H "X-API-Key: $KEY" -H 'content-type: application/json' -d '{"email":"a@mailinator.com","consent":true}'
```

![The run API: runs from n8n, Make and Zapier, with what the rules found](docs/screenshots/runs.png)

## The inbox in the service

The run API also works the shared inbox itself, with the same `src/core.js` the n8n Code nodes run (called through node), so the service and the workflow cannot drift. CI runs the recorded Monday through the service and fails if any email takes a different route than in the n8n replay.

| | |
|---|---|
| Intake | `POST /api/hooks/inbox` from n8n: HMAC over timestamp and body, an age window, and each n8n execution handled once. `POST /api/inbox/messages` for a direct post. A background job decides each email; a model outage retries and then parks in the error queue. |
| Drafts | Edit a draft and code checks it again: a discount, a guarantee or a delivery promise is refused, a number not in the order data moves approval to the lead. Approving queues the send after an undo window (30 s by default); undo takes it back. `If-Match` on every change. |
| Bulk approve | `POST /api/drafts/bulk/preview` lists what will be approved and what is skipped, with the reason (needs the lead, an edit that fails the checks, a lookalike sender). `POST /api/drafts/bulk` takes the preview's token and refuses if anything changed since. A whole batch can be undone. |
| Review outcomes | Handled, accepted, blocked or not for us, kept with who decided. A lookalike sender or a bank-detail change can never be accepted. |
| Learned from reviewers | When people accept purchase orders from the same unknown domain twice, Mailroom suggests adding the customer. The what-if re-decides past mail with the change; only the operations lead applies it, and mail already decided stays as people decided it. |
| Watches | Drafts waiting past the approval target alert the right Slack channel once. Damaged-goods or wrong-item complaints that cluster within a day are matched to the carrier in the Orders sheet and posted once to #operations. |
| Platform | API keys for everyone (hashed, shown once), a rate limit per caller and per refused address, roles (agent, operations lead, viewer, the tools' service accounts), settings checked against ranges, signed outgoing webhooks with retries (public https addresses only), CSV exports, schema migrations and a worker. |

```bash
python -m harness service-demo     # run the recorded Monday through the service
python -m harness worker --once    # one worker tick: jobs that are due, then the watches
```

## Model drafts, code decides

Claude returns JSON in a fixed schema: type, confidence, fields and a reply draft. It never chooses where an email goes. `src/core.js` decides the route, and it checks the reply draft before saving it. Any number or date that isn't in the order data, any discount, any guarantee and any delivery promise sends the draft back to a template built only from checked data. In the fixtures, Claude offers 20% off to an annoyed customer and promises a delivery day it can't know. Code catches both.

## Run it

```bash
python -m harness demo     # replay the inbox through the workflow, print what happened
python -m harness eval     # score the workflow and the service
python -m harness build    # regenerate workflow/inbox-agent.json from src/core.js
python -m harness site     # rebuild the live demo
pip install -r requirements.txt && python -m pytest -q
```

You need Python 3.9+ and Node.js 18+. No API key is needed: the answers to the sample emails are sample text written by hand in `data/`, so the evals measure the workflow and the code around the model, not the model.

**In n8n:** import `workflow/inbox-agent.json`. Connect Gmail (OAuth2), Google Sheets (OAuth2), HubSpot and an HTTP header credential with your Anthropic key (`x-api-key`). Set the sheet ID, and edit the customers and price list in the Decide node, or swap them for a CRM lookup. Then activate. The helpdesk node is a plain HTTP request: point it at Zendesk, Freshdesk or your own API.

## How it works

- **`workflow/inbox-agent.json`** is the n8n workflow: Gmail Trigger → read Orders sheet → Normalize → Pre-screen → IF → Claude (HTTP Request, 3 retries, error output) → Decide → Switch → Sheets / HubSpot / helpdesk / review / error queue → IF has draft → Gmail draft. `workflow/build.py` generates it and pastes `src/core.js` into every Code node, so the tested code is the code n8n runs.
- **`harness/replay.py`** executes that JSON the way n8n does. Code nodes run their JavaScript under node, with `$input`, `$('Node').itemMatching()` and workflow static data. IF and Switch evaluate their real conditions. Gmail, Sheets, HubSpot, the helpdesk and the Claude API are fakes that record every call and can fail on purpose: a 429 from Sheets that a retry recovers, and a model API that stays down.
- **`harness/evals.py`** scores the replay. It checks that each email took its expected route and got a draft only when it should. It also checks that nothing was sent, no PO was confirmed twice, both lookalike senders were held, no card or bank number reached the model, and both unsafe drafts were caught.
- **`src/pipeline.js`** runs the same steps in the browser for the live demo. `tests/test_parity.py` checks it against the workflow replay.

## Design choices

- **Drafts, never sends.** Most inbox automations break trust the first time they send something wrong. Here a person approves every reply, and money-related replies above a threshold need the lead.
- **Rules before the model.** Loops, duplicates, bulk mail and spoofed domains are cheap to catch in code and costly to get wrong, so they never reach Claude.
- **Upsert by business key.** PO numbers, not message IDs, decide whether an order is new. Customers resend, forward and reply-all.
- **Failures are visible.** Every write retries. Anything that still fails becomes a row someone will see, with the reason.
- **A way back.** Approvals wait out a short undo window before anything leaves Gmail, singly or in bulk, so a fast approver can still catch a mistake.
- **Learn, but ask.** Patterns in what reviewers decide become suggestions with a what-if, never silent rule changes.
- **A mailroom, not a dashboard.** The demo is built around the inbox people already work in: a sorting rack of routes, the path each email took through the workflow, the n8n canvas with live counts, and approvals.

## Screenshots

| | |
|---|---|
| ![Workflow canvas with counts](docs/screenshots/workflow.png) | ![Drafts waiting for approval](docs/screenshots/approvals.png) |
| ![Bulk approve with a preview](docs/screenshots/bulk.png) | ![A suggestion learned from reviewers, with a what-if](docs/screenshots/suggestion.png) |
| ![Ops: the complaint watch, Slack and webhooks](docs/screenshots/ops.png) | ![Evals, including the service against the workflow](docs/screenshots/evals.png) |

## License

MIT, see [LICENSE](LICENSE). All data is synthetic.
