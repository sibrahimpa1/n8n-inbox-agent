"""Validation and routing rules for the workflow library, shared by every platform.

n8n, Make and Zapier all call the same rules through the run API (POST /api/validate/<flow>), so a
lead, an invoice or an order is judged the same way whichever tool moves it. Each function takes the
trigger payload and returns the normalised data, every check with its result, and the route the
workflow takes next. Nothing here calls an outside service.
"""
import re

LIB = {
    "disposable": ["mailinator.com", "tempmail.example", "10minutemail.com", "guerrillamail.com"],
    "free_mail": ["gmail.com", "outlook.com", "yahoo.com", "icloud.com"],
    "target_countries": ["DE", "AT", "CH", "NL", "BE"],
    "vendors": {
        "medline-wholesale.example": {"name": "Medline Wholesale", "qbo_vendor": "V-201", "iban_last4": "4410", "terms_days": 30},
        "polar-logistics.example": {"name": "Polar Logistics", "qbo_vendor": "V-202", "iban_last4": "7781", "terms_days": 14},
        "brightpack.example": {"name": "BrightPack Packaging", "qbo_vendor": "V-203", "iban_last4": "0932", "terms_days": 30},
    },
    "inventory": {
        "GLV-NIT-M": {"stock": 420, "reorder_at": 150}, "GLV-NIT-L": {"stock": 160, "reorder_at": 150},
        "AUT-PCH-57": {"stock": 90, "reorder_at": 60}, "MSK-L2-50": {"stock": 300, "reorder_at": 80},
        "IMP-ALG-500": {"stock": 35, "reorder_at": 30}, "BIB-2PLY-500": {"stock": 210, "reorder_at": 50},
    },
    "lead_alert_score": 60,
}

EMAIL = re.compile(r"^[\w.+-]+@([\w-]+\.)+[a-z]{2,}$", re.I)


def check(cid, ok, detail, level="error"):
    return {"id": cid, "ok": bool(ok), "detail": detail, "level": level}


def phone_e164(raw, country):
    digits = re.sub(r"\D", "", raw or "")
    if not digits:
        return None
    if raw.strip().startswith("+"):
        return "+" + digits
    prefix = {"DE": "49", "AT": "43", "CH": "41", "NL": "31", "BE": "32"}.get(country, "")
    return "+" + prefix + digits.lstrip("0") if prefix else None


def lead(p, seen=None):
    email = (p.get("email") or "").strip().lower()
    domain = email.split("@")[-1] if "@" in email else ""
    country = (p.get("country") or "").upper()
    data = {"email": email, "name": " ".join((p.get("name") or "").split()).title(), "company": (p.get("company") or "").strip(),
            "country": country, "phone": phone_e164(p.get("phone"), country), "role": (p.get("role") or "").strip(),
            "seats": int(p.get("seats") or 0), "source": p.get("source", "website form")}
    checks = [check("email_valid", EMAIL.match(email), f"{email or 'no email'}"),
              check("not_disposable", domain not in LIB["disposable"], f"{domain} is a throwaway address" if domain in LIB["disposable"] else "real domain"),
              check("consent", p.get("consent") is True, "marketing consent ticked" if p.get("consent") else "no consent: can't be added to a list (GDPR)"),
              check("name", bool(data["name"]), data["name"] or "no name", "warn")]
    score = 0
    reasons = []
    if domain and domain not in LIB["free_mail"]:
        score += 25; reasons.append("company email +25")
    if country in LIB["target_countries"]:
        score += 20; reasons.append(f"{country} is a target market +20")
    if data["seats"] >= 5:
        score += 25; reasons.append(f"{data['seats']} chairs +25")
    if re.search(r"owner|director|manager|head|lead", data["role"], re.I):
        score += 20; reasons.append("decision maker +20")
    if data["phone"]:
        score += 10; reasons.append("phone given +10")
    data["score"], data["score_reasons"] = score, reasons
    bad = [c for c in checks if not c["ok"] and c["level"] == "error"]
    route = "reject" if bad else ("sales_alert" if score >= LIB["lead_alert_score"] else "nurture")
    return {"data": data, "checks": checks, "route": route, "key": f"lead:{email}"}


def invoice(p, seen=None):
    seen = seen if seen is not None else set()
    v = LIB["vendors"].get(p.get("sender_domain", ""))
    lines = p.get("lines") or []
    lines_sum = round(sum(l["qty"] * l["unit_price"] for l in lines), 2)
    total = round(float(p.get("total") or 0), 2)
    num = p.get("invoice_number", "")
    data = {"vendor": v["name"] if v else p.get("sender_domain"), "qbo_vendor": v and v["qbo_vendor"], "invoice_number": num,
            "date": p.get("date"), "due": p.get("due"), "total": total, "currency": p.get("currency", "EUR"), "lines": lines}
    checks = [check("known_vendor", v, (v or {}).get("name") or f"{p.get('sender_domain')} is not in the vendor file"),
              check("lines_add_up", abs(lines_sum - total) < 0.01, f"lines {lines_sum:.2f}, total {total:.2f}"),
              check("amounts_positive", total > 0 and all(l["qty"] > 0 and l["unit_price"] >= 0 for l in lines), "amounts are above zero" if total > 0 else f"total {total:.2f}"),
              check("not_duplicate", num not in seen, f"{num} already posted" if num in seen else f"{num} is new"),
              check("due_after_date", (p.get("due") or "") >= (p.get("date") or ""), f"{p.get('date')} → {p.get('due')}"),
              check("bank_unchanged", not v or not p.get("iban_last4") or p["iban_last4"] == v["iban_last4"],
                    f"pay-to account ends {p.get('iban_last4')}, vendor file says {v and v['iban_last4']}" if v and p.get("iban_last4") and p["iban_last4"] != v["iban_last4"] else "matches the vendor file")]
    bad = [c for c in checks if not c["ok"]]
    route = "hold" if any(c["id"] == "bank_unchanged" for c in bad) else ("skip" if any(c["id"] == "not_duplicate" for c in bad) else ("review" if bad else "post"))
    return {"data": data, "checks": checks, "route": route, "key": f"invoice:{p.get('sender_domain')}:{num}"}


def order(p, seen=None):
    inv = LIB["inventory"]
    items = p.get("line_items") or []
    unknown = [i["sku"] for i in items if i["sku"] not in inv]
    low = []
    for i in items:
        if i["sku"] in inv:
            left = inv[i["sku"]]["stock"] - i["quantity"]
            if left < inv[i["sku"]]["reorder_at"]:
                low.append({"sku": i["sku"], "left": left, "reorder_at": inv[i["sku"]]["reorder_at"]})
    short = [i["sku"] for i in items if i["sku"] in inv and i["quantity"] > inv[i["sku"]]["stock"]]
    data = {"order": p.get("name"), "customer": p.get("email"), "total": p.get("total_price"), "currency": p.get("currency"),
            "items": items, "low_stock": low}
    checks = [check("skus_known", not unknown, ", ".join(unknown) + " not in inventory" if unknown else "all SKUs known"),
              check("in_stock", not short, ", ".join(short) + " short" if short else "enough stock"),
              check("quantities", all(i["quantity"] >= 1 for i in items), "every line has a quantity"),
              check("paid", p.get("financial_status") == "paid", p.get("financial_status", "unknown"), "warn")]
    bad = [c for c in checks if not c["ok"] and c["level"] == "error"]
    route = "review" if bad else ("sync_and_alert" if low else "sync")
    return {"data": data, "checks": checks, "route": route, "key": f"order:{p.get('id')}"}


NUM = re.compile(r"\d[\d,.]*")


def report(p, seen=None):
    rows = p.get("orders") or []
    revenue = round(sum(r["total"] for r in rows), 2)
    kpis = {"orders": len(rows), "revenue": revenue, "average_order": round(revenue / len(rows), 2) if rows else 0,
            "new_leads": p.get("new_leads", 0), "open_tickets": p.get("open_tickets", 0)}
    summary = p.get("summary", "")
    allowed = {f"{v:.2f}" if isinstance(v, float) else str(v) for v in kpis.values()} | {f"{v:,.2f}" for v in kpis.values() if isinstance(v, float)}
    stray = [n.rstrip(".,") for n in NUM.findall(summary) if n.rstrip(".,") not in allowed]
    checks = [check("has_rows", bool(rows), f"{len(rows)} orders in the week"),
              check("summary_numbers", not stray, "every number is a KPI" if not stray else "not in the data: " + ", ".join(stray))]
    route = "post" if all(c["ok"] for c in checks) else "post_template"
    return {"data": {"kpis": kpis, "summary": summary if not stray else None, "week": p.get("week")}, "checks": checks, "route": route,
            "key": f"report:{p.get('week')}"}


RULES = {"lead-capture": lead, "invoice-to-accounting": invoice, "order-sync": order, "weekly-report": report}


def validate(flow, payload, seen=None):
    if flow not in RULES:
        raise KeyError(flow)
    return RULES[flow](payload, seen)
