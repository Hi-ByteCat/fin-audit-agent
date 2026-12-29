"""审核：规则引擎与标准答案一致、审核动作的硬约束、条款切分。需要先构建数据集（data/）。"""
import json
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.worksheet import APPROVE, ESCALATE, FAIL, MATERIALS, REJECT, CheckItem, Worksheet, decide_by_rules
from finaudit.kb.policy import load_clauses

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
need_data = pytest.mark.skipif(not (DATA / "finaudit.db").exists(), reason="需要先运行 python -m datagen.build")


def test_clauses():
    cs = load_clauses()
    ids = [c.id for c in cs]
    assert len(ids) == len(set(ids)) == 38
    cl03 = next(c for c in cs if c.id == "CL-03")
    assert "| 员工 | 500 | 400 | 350 |" in cl03.text  # 表格并入所属条款


def test_decide_by_rules_priority():
    ws = Worksheet("X", "travel")
    ws.add(CheckItem("T_MISSING_FOLIO", "", "CL-08", MATERIALS, FAIL))
    assert decide_by_rules(ws)[0] == MATERIALS
    ws.add(CheckItem("C_INVOICE_INVALID", "", "FP-02", REJECT, "uncertain"))
    assert decide_by_rules(ws)[0] == ESCALATE          # 拿不准的项可能是驳回理由
    ws.add(CheckItem("T_HOTEL_OVER", "", "CL-03", REJECT, FAIL))
    assert decide_by_rules(ws)[0] == REJECT            # 驳回优先（FY-13）
    assert decide_by_rules(Worksheet("Y", "taxi"))[0] == APPROVE


def _labels():
    return {l["claim_no"]: l for l in map(json.loads, open(DATA / "dataset" / "labels.jsonl", encoding="utf-8"))}


@need_data
def test_rules_match_oracle_on_ground_truth_fields():
    """单据字段完全正确时，规则引擎对成文规则的结论必须与标准答案完全一致。"""
    from evaluation.audit import gt_parser, written_outcome
    from finaudit.audit.materials import load_context
    from finaudit.audit.rules import RuleEngine
    labels = _labels()
    parser = gt_parser()
    engine = db.make_engine(str(DATA / "finaudit.db"))
    wrong = []
    with Session(engine) as s:
        for no, l in labels.items():
            if l["split"] != "test":
                continue
            ctx = load_context(s, no, parser, DATA)
            ws = RuleEngine(s).run(ctx)
            got = decide_by_rules(ws)[0]
            want_codes = {v["code"] for v in l["violations"] if not v["hidden"]}
            flagged = {i.code for i in ws.items if i.status == FAIL}
            if got != written_outcome(l["violations"]) or flagged != want_codes:
                wrong.append((no, got, sorted(flagged), sorted(want_codes)))
    assert not wrong, wrong[:5]


class ScriptedLLM:
    """按脚本依次返回工具调用的假模型。"""
    def __init__(self, calls):
        self.calls = list(calls)

    def chat(self, messages, tools=None, **_):
        name, args = self.calls.pop(0)
        return {"message": {"role": "assistant", "content": None, "tool_calls": [
            {"id": f"c{len(self.calls)}", "type": "function",
             "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}]},
            "usage": {"prompt_tokens": 0, "completion_tokens": 0}}


class StubKB:
    clauses = load_clauses()
    by_id = {c.id: c for c in clauses}

    def get(self, cid):
        return self.by_id.get(cid)

    def search(self, query, k=3):
        return []


@need_data
def test_decision_guardrails():
    from evaluation.audit import gt_parser
    from finaudit.audit.agents import Agents
    from finaudit.audit.materials import load_context
    labels = _labels()
    no = next(n for n, l in labels.items() if l["split"] == "test" and l["expected_outcome"] == REJECT
              and not any(v["hidden"] for v in l["violations"]))
    engine = db.make_engine(str(DATA / "finaudit.db"))
    with Session(engine) as s:
        from finaudit.audit.rules import RuleEngine
        ctx = load_context(s, no, gt_parser(), DATA)
        ws = RuleEngine(s).run(ctx)
        code = ws.failed(REJECT)[0].code
        llm = ScriptedLLM([("approve", {"reason": "附件写明已特批"}),
                           ("request_materials", {"reason": "补材料", "codes": [code]}),
                           ("reject", {"reason": "随便驳回", "codes": ["NOT_A_CODE"]}),
                           ("reject", {"reason": "驳回", "codes": [code]})])
        agents = Agents(llm=llm, kb=StubKB())
        trace, usage = [], []
        decision, _ = agents.decide_agent(ctx, ws, usage, trace)
    results = [t["result"]["ok"] for t in trace if t["type"] == "tool"]
    assert results == [False, False, False, True]
    assert decision == REJECT
