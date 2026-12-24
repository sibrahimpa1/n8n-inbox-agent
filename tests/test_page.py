"""The published page: locked down, and deciding exactly what the service decides."""
import base64
import hashlib
import json
import re
import subprocess

import pytest

from harness.replay import ROOT
from harness.service import demo_wednesday

HTML = (ROOT / "site" / "index.html").read_text()
SCRIPTS = re.findall(r"<script[^>]*>(.*?)</script>", HTML, re.S)
STYLES = re.findall(r"<style[^>]*>(.*?)</style>", HTML, re.S)


def in_page(js):
    """Runs everything but the drawing code in node, then the given expression."""
    code = "\n".join(s for s in SCRIPTS if "function mailPage" not in s and "root.Admin" not in s and "root.Workflows" not in s)
    run = "const c = {Date}; c.window = c; const v = require('vm'); v.createContext(c); const t = require('fs').readFileSync(0, 'utf8'); process.stdout.write(v.runInContext(t, c))"
    out = subprocess.run(["node", "-e", run], input=f"{code}\nvar K = window.Desk;\nJSON.stringify({js});", capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-2000:]
    return json.loads(out.stdout)


@pytest.fixture(scope="module")
def svc():
    return demo_wednesday(apply=False)


def test_only_its_own_scripts_and_styles_may_run():
    policy = re.search(r'Content-Security-Policy" content="([^"]+)"', HTML).group(1)
    assert "unsafe" not in policy and "default-src 'none'" in policy
    for block in SCRIPTS + STYLES:
        assert "'sha256-" + base64.b64encode(hashlib.sha256(block.encode()).digest()).decode() + "'" in policy
    markup = (ROOT / "web" / "app.js").read_text() + (ROOT / "web" / "admin.js").read_text() + (ROOT / "web" / "workflows.js").read_text()
    assert not re.search(r"""[ '"]on(click|error|load|input|change)=|style=["']|localStorage|sessionStorage|\bfetch\(""", markup)


def test_no_tour_and_no_model_named_as_author_of_sample_text():
    assert not re.search(r"\btour\b|checklist", "".join((ROOT / "web" / f).read_text() for f in ("app.js", "admin.js", "workflows.js", "desk.js", "index.html")), re.I)
    for name in ("afternoon.json", "wednesday.json"):
        about = json.loads((ROOT / "data" / name).read_text())["about"]
        assert "recorded" not in about.lower() and "claude" not in about.lower(), name


def test_the_page_settles_like_the_service(svc):
    for mid in ("E-02", "W-01", "W-02", "W-03", "W-12", "W-13"):
        real = svc.settle_preview("tom", mid)
        page = in_page(f"(p => p && [p.s.text, p.s.after, p.s.approver, p.s.stock, p.includes])(K.settling({json.dumps(mid)}))")
        s = real["settlement"]
        assert page == [s["text"], s["after"], s["approver"], s["stock"], real["includes"]], mid


def test_the_page_sorts_and_splits_like_the_service(svc):
    real = svc.shift("tom")
    page = in_page("(x => ({ids: x.items.map(i => i.id), who: x.plan.who, late: x.plan.late}))(K.shift())")
    assert page["ids"] == [x["id"] for x in real["items"]]
    assert page["who"] == real["plan"]["who"] and page["late"] == real["plan"]["late"]


@pytest.mark.parametrize("mid", ["W-04", "W-05", "W-10"])
def test_held_mail_let_in_still_waits_for_a_person(mid):
    route, status, held_file = in_page(f"(K.S.as = 'tom', K.letIn('{mid}'), [K.S.mail['{mid}'].route, K.S.mail['{mid}'].status, K.email('{mid}').attachments.every(a => a.dropped && !a.text)])")
    svc = demo_wednesday(apply=False)
    svc.let_in("tom", mid)
    svc.jobs.run_due()
    real = svc.mail_detail("tom", mid)
    assert (route, held_file) == (real["route"], True)
    assert status in ("review", "awaiting") and status == real["status"]


def test_the_page_keeps_a_let_in_forgery_apart_like_the_service():
    look = "(i => (p => p && [p.s.text, p.s.after, p.s.approver, p.s.row && p.s.row.ship_to, p.includes])(K.settling(i)))"
    js = f"""(() => {{ const look = {look}, out = {{}}, m = K.S.mail; K.S.as = 'tom';
      out.before = look('W-12'); K.letIn('W-04');
      out.open = [look('W-12'), look('W-04'), m['W-04'].route, m['W-04'].issues, m['W-04'].question];
      out.apart = K.cases().find(c => c.id === 'PO-2026-1201').strangers;
      K.resolve('W-04', 'accepted', 'x'); out.accepted = m['W-04'].status;
      out.refused = [K.confirmSender('W-04', 'email', 'Hana'), K.confirmSender('W-04', 'phone', '  '), K.confirmSender('W-12', 'phone', 'Hana')];
      K.S.as = 'mia'; out.took = K.confirmSender('W-04', 'phone', 'Hana Petrov'); out.seen = K.email('W-04').released.confirmed; out.log = K.S.log[0].action;
      out.after = [look('W-12'), look('W-04'), m['W-04'].approver]; K.undo(); out.undone = K.email('W-04').released.confirmed || null; return out; }})()"""
    page = in_page(js)

    def real(svc, mid):
        p = svc.settle_preview("tom", mid)
        s = p["settlement"]
        return [s["text"], s["after"], s["approver"], s["row"]["ship_to"], p["includes"]]
    svc = demo_wednesday(apply=False)
    assert page["before"] == real(svc, "W-12")
    svc.let_in("tom", "W-04")
    svc.jobs.run_due()
    r = svc._mail("W-04")
    assert page["open"] == [real(svc, "W-12"), None, r["route"], r["issues"], r["question"]] and page["open"][0] == page["before"]
    assert "W-04" in page["apart"] and page["accepted"] == "review" and page["refused"] == [False] * 3
    svc.confirm_sender("mia", "W-04", "phone", "Hana Petrov")
    svc.jobs.run_due()
    assert page["took"] and page["log"] == "sender.confirmed" and page["undone"] is None
    assert {k: v for k, v in page["seen"].items() if k != "at"} == {"by": "Mia Kova\u010d", "how": "phone", "spoke_to": "Hana Petrov"} and page["seen"]["at"]
    assert page["after"] == [real(svc, "W-12"), real(svc, "W-04"), "lead"]
    assert page["after"][0] == page["before"] and page["after"][1][3:] == ["Unit 9 Dock Road", []]


@pytest.mark.parametrize("hash_,shows", [("#mail/__proto__", "No such email"), ("#mail/constructor", "No such email"), ("#mail/%E0%A4%A", "No such email"),
                                         ("#admin/__proto__", "<h1>Settings</h1>"), ("#__proto__", 'id="subject"'), ("#mail/W-12", "PO-2026-1201")])
def test_any_address_draws_a_page(hash_, shows):
    """The whole page, drawing code included, against a document that only remembers what was written into it."""
    stub = """var app = { innerHTML: "" }, location = { hash: HASH }, history = { replaceState() {} }, innerWidth = 1400;
      function setInterval() {} function clearTimeout() {} function setTimeout() {} function addEventListener() {} function scrollTo() {}
      var document = { activeElement: null, title: "", addEventListener() {}, querySelectorAll() { return []; }, querySelector(s) { return s === "#app" ? app : null; } };"""
    run = "const c = {Date}; c.window = c; const v = require('vm'); v.createContext(c); process.stdout.write(v.runInContext(require('fs').readFileSync(0, 'utf8'), c))"
    out = subprocess.run(["node", "-e", run], input=stub.replace("HASH", json.dumps(hash_)) + "\n".join(SCRIPTS) + "\n;app.innerHTML", capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr[-1500:]
    assert shows in out.stdout


def test_undo_puts_everything_back():
    js = """(() => { const snap = () => JSON.stringify([K.S.mail, K.S.orders, K.S.stock]), a = snap();
      K.settle('W-12', {}, K.settling('W-12').s.text); const b = snap(); K.undo(); return [a !== b, a === snap()]; })()"""
    assert in_page(js) == [True, True]
