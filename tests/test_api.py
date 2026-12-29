"""审单工作台接口：用“仅规则”模式走通 审核 → SSE 进度 → 状态流转 → 人工复核 → 重置。不调用大模型。"""
import json
import os
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
pytestmark = pytest.mark.skipif(not (DATA / "finaudit.db").exists() or not (DATA / "cache" / "d1").exists(),
                                reason="需要数据集和单据解析缓存")


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ["FINAUDIT_NO_WARMUP"] = "1"
    os.environ["FINAUDIT_APP_DB"] = str(tmp_path_factory.mktemp("api") / "app.db")
    from fastapi.testclient import TestClient
    from finaudit.api.app import app
    with TestClient(app) as c:
        yield c


def labels():
    return {l["claim_no"]: l for l in map(json.loads, open(DATA / "dataset" / "labels.jsonl", encoding="utf-8"))}


def run_review(client, claim_no, mode="rules"):
    r = client.post(f"/api/claims/{claim_no}/review", json={"mode": mode})
    assert r.status_code == 200, r.text
    events = []
    with client.stream("GET", f"/api/jobs/{r.json()['job_id']}/events") as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


def test_list_and_detail(client):
    r = client.get("/api/claims", params={"size": 5}).json()
    assert r["total"] >= 100 and len(r["items"]) == 5
    assert all(i["reviewable"] and i["status"] == "submitted" for i in r["items"])
    d = client.get(f"/api/claims/{r['items'][0]['claim_no']}").json()
    assert d["attachments"] and d["attachments"][0]["fields"]
    f = d["attachments"][0]["fields"][0]
    assert {"name", "label", "value", "bbox", "conf"} <= set(f)
    img = client.get(d["attachments"][0]["url"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    assert client.get("/api/claims/NOPE").status_code == 404


def test_review_flow_and_feedback(client):
    lab = labels()
    no = next(n for n, l in sorted(lab.items()) if l["split"] == "test" and l["expected_outcome"] == "reject"
              and not any(v["hidden"] for v in l["violations"]))
    events = run_review(client, no)
    stages = [e["name"] for e in events if e["type"] == "stage"]
    assert stages[:4] == ["parse", "parse_done", "rules", "rules_done"]
    assert events[-1]["type"] == "done" and events[-1]["decision"] == "reject"
    d = client.get(f"/api/claims/{no}").json()
    assert d["status"] == "rejected" and len(d["reviews"]) == 1
    assert [l["to"] for l in d["audit_logs"]] == ["in_review", "rejected"]
    # 已有结论：不能再次审核；人工意见只记录，不改变状态
    assert client.post(f"/api/claims/{no}/review", json={"mode": "rules"}).status_code == 409
    r = client.post(f"/api/claims/{no}/human", json={"decision": "reject", "comment": "确认驳回", "reviewer": "张审核"})
    assert r.json() == {"ok": True, "changed_status": False, "status": "rejected"}
    # 演示重置后可以重新审核
    assert client.post(f"/api/claims/{no}/reset").json()["status"] == "submitted"
    assert run_review(client, no)[-1]["decision"] == "reject"


def test_escalated_claim_needs_human(client):
    # 这张单据的机票票号被视觉模型漏读一位，规则模式无法确认，转人工
    no = "BX202600067"
    events = run_review(client, no)
    assert events[-1]["decision"] == "escalate"
    assert client.get(f"/api/claims/{no}").json()["status"] == "pending_human"
    bad = client.post(f"/api/claims/{no}/human", json={"decision": "approve", "comment": "x"})
    assert bad.status_code == 422  # 意见太短
    r = client.post(f"/api/claims/{no}/human", json={"decision": "approve", "comment": "票号为漏读，查验一致，同意"})
    assert r.json()["changed_status"] is True and r.json()["status"] == "approved"
    d = client.get(f"/api/claims/{no}").json()
    assert d["human_reviews"][0]["agent_decision"] == "escalate"
    assert d["audit_logs"][-1]["actor_type"] == "human"
