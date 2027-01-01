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


def read_job(client, job_id):
    events = []
    with client.stream("GET", f"/api/jobs/{job_id}/events") as resp:
        for line in resp.iter_lines():
            if line.startswith("data: "):
                events.append(json.loads(line[6:]))
    return events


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
    assert all(i["status"] == "submitted" and not i["uploaded"] for i in r["items"])
    d = client.get(f"/api/claims/{r['items'][0]['claim_no']}").json()
    assert d["attachments"] and d["attachments"][0]["fields"]
    f = d["attachments"][0]["fields"][0]
    assert {"name", "label", "value", "bbox", "conf", "conf_zh"} <= set(f)
    assert not any("_" in x["label"] for a in d["attachments"] for x in a["fields"])  # 页面上不出现字段英文名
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
    assert all("zh" in e for e in events)
    assert events[-1]["status"] == "pending_confirm"
    d = client.get(f"/api/claims/{no}").json()
    assert d["status"] == "pending_confirm" and len(d["reviews"]) == 1  # 初审只给建议，等审核员确认
    rv = d["reviews"][0]
    assert all(i["title_zh"] and i["status_zh"] in ("符合", "不符合", "待确认") for i in rv["worksheet"]["items"])
    assert "_" not in rv["reason_zh"] and "#" not in rv["reason_zh"]
    assert [l["to"] for l in d["audit_logs"]] == ["in_review", "pending_confirm"]
    assert client.post(f"/api/claims/{no}/review", json={"mode": "rules"}).status_code == 409
    # 结论与建议不同必须写理由；同意建议可以不写
    assert client.post(f"/api/claims/{no}/human", json={"decision": "approve"}).status_code == 422
    j = client.post(f"/api/claims/{no}/human", json={"decision": "reject", "reviewer": "张审核"}).json()
    assert (j["ok"], j["changed_status"], j["status"]) == (True, True, "rejected")
    ev = read_job(client, j["learn_job"])  # 与初审建议一致：只加入回放样本，不调用大模型
    assert ev[-1]["type"] == "evolve_done" and ev[-1]["consistent"] and ev[0]["zh"]["title"] == "复核结论与初审建议一致"
    d = client.get(f"/api/claims/{no}").json()
    assert d["human_reviews"][0]["comment"] == "同意初审建议" and d["audit_logs"][-1]["actor_type"] == "human"
    # 已有结论：意见只记录，不改变状态；选择不交给系统学习时不归因、不提炼
    j = client.post(f"/api/claims/{no}/human", json={"decision": "approve", "comment": "个案特批，同意", "learn": False}).json()
    assert (j["changed_status"], j["status"]) == (False, "rejected")
    ev = read_job(client, j["learn_job"])
    assert ev[-1]["type"] == "evolve_done" and ev[-1]["attribution"] == "other"
    assert client.post(f"/api/claims/{no}/human", json={"decision": "reject", "comment": "x理由", "tag": "bad"}).status_code == 422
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
    ev = read_job(client, r.json()["learn_job"])  # 转人工后确认无误：归因为识别不确定，不提炼经验
    assert ev[-1]["type"] == "evolve_done" and ev[-1]["attribution"] == "misread"
    d = client.get(f"/api/claims/{no}").json()
    assert d["human_reviews"][0]["agent_decision"] == "escalate"
    assert d["audit_logs"][-1]["actor_type"] == "human"


def test_home_groups_and_batch_confirm(client):
    lab = labels()
    nos = [n for n, l in sorted(lab.items()) if l["split"] == "test" and l["expected_outcome"] == "approve"
           and not l.get("tricky")][:6]
    jobs = client.post("/api/review-queue", json={"mode": "rules", "n": 2}).json()["jobs"]
    assert len(jobs) == 2
    for j in jobs.values():
        read_job(client, j)
    for no in nos:
        if client.get(f"/api/claims/{no}").json()["status"] == "submitted":
            run_review(client, no)
    home = client.get("/api/home").json()
    group = home["groups"]["approve"]
    assert group and all(i["reason"] and i["risk"] in ("low", "medium", "high") for i in group)
    ok = [i["claim_no"] for i in group if i["risk"] != "high"]
    high = [i["claim_no"] for i in group if i["risk"] == "high"]
    r = client.post("/api/claims/confirm", json={"claim_nos": [i["claim_no"] for i in group]}).json()
    assert r["confirmed"] == ok  # 高风险单据不能批量通过
    assert all(client.get(f"/api/claims/{n}").json()["status"] == "approved" for n in ok)
    assert [i["claim_no"] for i in client.get("/api/home").json()["groups"]["approve"]] == high
    # 运营看板、排序、按部门筛选
    o = client.get("/api/ops").json()
    assert o["confirmed"] >= len(ok) and o["adoption"] == 1.0 and o["approved_amount"] > 0
    rows = client.get("/api/claims", params={"sort": "amount_desc", "size": 10}).json()["items"]
    assert [x["total"] for x in rows] == sorted((x["total"] for x in rows), reverse=True)
    dept = rows[0]["department"]
    assert all(x["department"] == dept for x in client.get("/api/claims", params={"dept": dept}).json()["items"])


def test_humanize():
    from finaudit.api import humanize as H
    t = H.text("核验项 P_CONTRACT_UNSTAMPED（CG-01）为 uncertain：ATT003219.stamp_a 无读数（None），已于单据 #7 报销",
               claim_no_of=lambda i: f"BX{i:03d}")
    assert t == "「合同双方已盖章」（CG-01）为待确认：ATT003219 的甲方盖章无读数（未识别出），已于报销单 BX007 报销"
    assert H.field_label("total", "train_ticket") == "票价" and H.field_label("total", "vat_invoice") != "票价"
    z = H.narrate({"type": "tool", "name": "approve", "args": {"reason": "x"}, "result": {"ok": False, "error": "仍有 C_DUPLICATE"}})
    assert z["kind"] == "blocked" and "「票据未重复报销」" in z["text"]


def test_quick_checks():
    """票据快检：用真值字段构造票据，检查查重和时限；票号读错一位时给出查验平台中的候选。"""
    import datetime as dt
    from sqlalchemy.orm import Session
    from evaluation.audit import gt_parser
    from finaudit import db
    from finaudit.api.intake import quick_checks
    from finaudit.audit.materials import Field
    lab = labels()
    dup = next(v["evidence"][0] for l in lab.values() if l["split"] == "test" for v in l["violations"]
               if v["code"] == "C_DUPLICATE")
    d = gt_parser()(dup, Path("."))
    with Session(db.make_engine(str(DATA / "finaudit.db"))) as s:
        issued = dt.date.fromisoformat(d.text("issue_date"))
        r = {c["title"]: c for c in quick_checks(s, d, issued + dt.timedelta(days=10))}
        assert r["未重复报销"]["status"] == "fail" and r["发票查验"]["status"] == "pass"
        assert r["在报销时限内"]["status"] == "pass"
        assert {c["title"]: c for c in quick_checks(s, d, issued + dt.timedelta(days=200))}["在报销时限内"]["status"] == "fail"
        no = d.text("invoice_no")
        d.fields["invoice_no"] = Field(no[:-1] + ("0" if no[-1] != "0" else "1"), None, "high")  # 读错最后一位
        r = {c["title"]: c for c in quick_checks(s, d, issued)}
        assert r["发票查验"]["status"] == "uncertain" and r["发票查验"]["suggest"] == no


def test_evolution_library(client):
    lib = client.get("/api/evolution").json()
    assert lib["version"] >= 1 and lib["cases"] >= 448
    if lib["experiences"]:  # 载入了离线学到的经验库
        e = lib["experiences"][0]
        assert e["status"] == "active" and e["action_zh"] and e["source_cases"][0]["title"]
        code = e["code"]
        assert client.post(f"/api/evolution/experiences/{code}/status", json={"status": "retired"}).json()["ok"]
        after = client.get("/api/evolution").json()
        assert next(x for x in after["experiences"] if x["code"] == code)["status"] == "retired"
        assert client.post(f"/api/evolution/rollback/{lib['version']}").json()["ok"]
        back = client.get("/api/evolution").json()
        assert next(x for x in back["experiences"] if x["code"] == code)["status"] == "active"
    assert client.post("/api/evolution/preset/empty").json()["ok"]
    empty = client.get("/api/evolution").json()
    assert empty["experiences"] == [] and empty["cases"] == 448
