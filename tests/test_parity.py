"""The live demo runs src/pipeline.js in the browser. It must decide exactly
what the replay of the n8n workflow decides."""
import json
import subprocess

from harness.replay import DEFAULT_FAILURES, ROOT, load, replay


def test_browser_pipeline_matches_workflow_replay():
    script = """
const {runInbox} = require(process.argv[1]);
const i = JSON.parse(require('fs').readFileSync(0, 'utf8'));
process.stdout.write(JSON.stringify(runInbox(i.emails, i.recorded, i.world, {failures: i.failures})));
"""
    inp = {"emails": load("emails.json"), "recorded": load("model_replies.json"), "world": load("world.json"),
           "failures": {f"{k[0]}|{k[1]}": v for k, v in DEFAULT_FAILURES.items()}}
    res = subprocess.run(["node", "-e", script, str(ROOT / "src" / "pipeline.js")], input=json.dumps(inp),
                         capture_output=True, text=True, check=True)
    js = {r["id"]: r for r in json.loads(res.stdout)}
    r = replay(DEFAULT_FAILURES)
    py = {d["id"]: d for d in r.outputs["Decide"]}
    for e in load("emails.json"):
        b = js[e["id"]]
        if e["id"] not in py:
            assert b["route"] in ("skipped", "archived")
            continue
        p = py[e["id"]]
        assert (b["route"], b["issues"], b["flags"], b.get("draft")) == (p["route"], p["issues"], p["flags"], p.get("draft")), e["id"]


def test_two_days_decide_the_same_in_the_browser_and_in_the_workflow():
    """Both sample days in one go: stock runs down, changes pile up on one order, held mail never reaches the model."""
    aft, wed = load("afternoon.json"), load("wednesday.json")
    emails = sorted(load("emails.json") + aft["emails"] + wed["emails"], key=lambda e: (e["received"], e["id"]))
    answers = {**load("model_replies.json"), **aft["answers"], **wed["answers"]}
    script = "const {runInbox}=require(process.argv[1]);const i=JSON.parse(require('fs').readFileSync(0,'utf8'));process.stdout.write(JSON.stringify(runInbox(i.emails,i.answers,i.world,{failures:{}})))"
    res = subprocess.run(["node", "-e", script, str(ROOT / "src" / "pipeline.js")], capture_output=True, text=True, check=True,
                         input=json.dumps({"emails": emails, "answers": answers, "world": load("world.json")}))
    js = {r["id"]: r for r in json.loads(res.stdout)}
    run = replay({}, recorded=answers, emails=emails)
    py = {d["id"]: d for d in run.outputs["Decide"]}
    assert len(py) > 30
    for mid, p in py.items():
        for k in ("route", "issues", "flags", "draft", "plan", "includes", "question", "approver", "rules"):
            assert js[mid].get(k) == p.get(k), (mid, k)
    held = {i["id"] for i in run.outputs["Pre-screen"] if i["screen"]["action"] == "quarantine"}
    assert held == {i for i, r in js.items() if r["route"] == "quarantine"} == {"W-04", "W-05", "W-10"}
