# Mailroom

An n8n agent for a shared inbox such as orders@, with the desk where people finish what it can't. A model reads each email and drafts a reply. Code checks the sender, the prices, the stock and the order, decides where the email goes, and sends nothing until a person approves it.

**Live demo: https://sibrahimpa1.github.io/n8n-inbox-agent/** (made-up dental supplier, sample emails)

![The inbox: folders, the mail sorted by when it is due, and a price conflict to settle](docs/screenshots/inbox.png)

## What it does

- **Reads and routes.** Orders and their PDFs, order changes, quotes, complaints, tracking questions and supplier invoices go to Google Sheets, HubSpot, the helpdesk or accounts. Resent orders stay one row.
- **Settles order changes.** A change is worked out against the logged order, the price list and the free stock: what can ship now, what follows and when, the new total, and who has to approve it. The reply is written from the choice you make. Two emails about the same change get one answer.
- **Follows a late delivery.** Give a delivery from your supplier a new day and see every order that waits for it, who gets it after the day they asked for, and the reply each customer will get. One click moves the stock and the orders and queues the replies, with an undo until they leave. Orders that another delivery covers stay as they are.
- **Holds doubtful mail.** Failed sender checks, lookalike domains and files that can run code are held before the model sees them. Only the lead lets them in, and the files stay out. A let-in email can be answered, but it changes no order until somebody has spoken to the sender by phone or in person, and it is never merged with the customer's own request. A new address or bank account from it also needs the lead.
- **Shares out the shift.** One person has an email at a time. Mail is sorted by when the answer is due in opening hours, split between the people working, and the desk shows what will be late if someone leaves.
- **Learns by asking.** The team writes routing rules, tries them on past mail and runs them on trial first. After two accepted orders from an unknown practice, it suggests adding the customer and shows what would change.

![An order with everything that happened to it, and the forged email kept apart](docs/screenshots/orders.png)

![A delivery moved by a week: the order that waits for it and the reply to the customer](docs/screenshots/deliveries.png)

| | |
|---|---|
| ![The shift split between three people, with the late mail marked](docs/screenshots/shift.png) | ![The n8n workflow with the number of emails through each step](docs/screenshots/workflow.png) |

The repo also holds four smaller workflows (website leads, supplier invoices, Shopify orders, a weekly report), each written once and exported for n8n and Make, with a step list for Zapier.

## Run it

Python 3.9+ and Node.js 18+. No API key is needed.

```bash
pip install -r requirements.txt
python -m pytest -q
python -m harness demo           # the sample inbox through the n8n workflow
python -m harness service-demo   # the same mail through the service
python -m harness build          # regenerate the workflow files from src/ and workflow/
python -m harness site           # rebuild the live demo
```

The service, with a worker and API docs on http://localhost:8000/docs:

```bash
docker compose up -d
docker compose exec runs python -m harness key make demo   # prints an API key once
```

**In n8n:** import `workflow/inbox-agent.json`, connect Gmail, Google Sheets, HubSpot and a header credential for the Anthropic API, set the sheet ID, and replace the customers and price list in the Decide node.

## How it is built

`src/core.js` holds every decision. It is pasted into the n8n Code nodes, called by the Python service and loaded by the demo page, and tests compare the three on the same mail.

```
Gmail → orders and stock → clean up → screen the sender and files ─┬─ held
                                                                   └─ model reads → code decides → sheet, CRM or helpdesk → draft
```

- **The model never decides.** It returns a type, fields and a draft. A draft with a number, a date, a discount, a refund, a link or a promise that isn't in the order data is replaced by a template.
- **Drafts, not sends.** The n8n workflow has no send node. In the service an approved reply waits out an undo window first.
- **Settling is all or nothing.** The order, the stock, the emails it answers and the reply change in one transaction, and only if nothing moved since the preview.
- **Failures stay visible.** Outside calls retry, then land in an error queue. Jobs are leased, so a crashed worker's job is picked up again and a finished send isn't repeated.
- **Access.** Roles and hashed API keys, signed webhooks in and out, a rate limit and a hash-chained audit log. The demo page allows only its own scripts.

## Limits

- The model's answers in the demo are sample text written by hand. `python -m harness eval` therefore checks the workflow and the code around the model, not how well a model reads.
- Gmail, Sheets, HubSpot and the others are stand-ins here. The workflow runs in a replay harness, not yet in a live n8n.
- Text from PDF attachments needs an extraction step in front of Normalize in n8n.
- Settling, the shift, rules and releasing held mail live in the service. n8n alone routes, drafts and holds.
- The shift split is a good one, not a proven best.
- Delivery days are moved by a person. Reading them from a supplier's email, or from a purchasing system, is not built.
- Sender checks compare the last two parts of a domain, so `.co.uk` and similar need a public suffix list.

MIT licence. All data is synthetic.
