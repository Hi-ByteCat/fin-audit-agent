"""自进化：可执行检查的沙箱、回放验证的准入、误判修订、监控下线、回滚。大模型用预先写好的回答代替。"""
import json
import shutil
from pathlib import Path

import pytest
from sqlalchemy import select

from finaudit import db
from finaudit.audit.materials import load_context
from finaudit.audit.rules import RuleEngine
from finaudit.evolve import library as L
from finaudit.evolve.engine import Evolver
from finaudit.evolve.expr import ExprError, evaluate, validate

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
pytestmark = pytest.mark.skipif(not (DATA / "finaudit.db").exists(), reason="需要先运行 python -m datagen.build")

H6 = ('any(not d.text("seller_address").startswith(claim.destination) '
      'for d in docs("vat_invoice", category="住宿费"))')


def test_validate_rejects_unsafe():
    for bad in ['().__class__', '__import__("os")', 'open("x")', 'claim.__dict__', 'lambda: 1',
                'claim.claim_no == "x"', 'any(d.text("invoice_no") == "YP2500000033981780" for d in docs())',
                'f"{claim}"', 'x + 1']:
        with pytest.raises(ExprError):
            validate(bad)
    validate(H6)


class FakeLLM:
    """按顺序返回预先写好的 JSON 回答。"""

    def __init__(self, answers):
        self.answers = list(answers)
        self.prompts = []

    def chat(self, messages, **kw):
        self.prompts.append(messages[-1]["content"])
        return {"message": {"content": json.dumps(self.answers.pop(0), ensure_ascii=False)},
                "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


@pytest.fixture()
def env(tmp_path):
    path = tmp_path / "e.db"
    shutil.copy(DATA / "finaudit.db", path)
    engine = db.make_engine(str(path))
    db.Base.metadata.create_all(engine)
    s = db.make_session_factory(engine)()
    from evaluation.audit import gt_parser
    parser = gt_parser()
    labels = {l["claim_no"]: l for l in map(json.loads, open(DATA / "dataset" / "labels.jsonl", encoding="utf-8"))}
    cache = {}

    def loader(no):
        if no not in cache:
            ctx = load_context(s, no, parser, DATA)
            cache[no] = (ctx, RuleEngine(s).run(ctx).items)
        return cache[no]
    yield s, loader, labels
    s.close()


def pick(labels, subtype, hidden=None, n=1, outcome="approve"):
    out = []
    for no, l in sorted(labels.items(), key=lambda x: (x[1]["order"] or 0)):
        if l["split"] != "stream" or l["subtype"] != subtype:
            continue
        codes = {v["code"] for v in l["violations"]}
        if (hidden and codes == {hidden}) or (not hidden and l["expected_outcome"] == outcome and not codes):
            out.append(no)
    return out[:n]


def feed(ev, s, loader, no, final, comment=""):
    ctx, base = loader(no)
    dec, ws = Evolver.decide(ctx, base, L.load(s))
    r = ev.on_feedback(s, no, {"decision": dec, "reason": "", "worksheet": ws.to_dict()}, final, comment)
    s.flush()
    return r


def test_evaluate_h6(env):
    s, loader, labels = env
    bad, good = pick(labels, "travel", "H6_HOTEL_CITY")[0], pick(labels, "travel")[0]
    assert evaluate(H6, loader(bad)[0])[0] is True
    assert evaluate(H6, loader(good)[0])[0] is False
    assert evaluate('any(d.text("no_such_field") for d in docs("vat_invoice"))', loader(good)[0])[0] is None


def test_learn_gate_revise_retire_rollback(env):
    s, loader, labels = env
    goods = pick(labels, "travel", n=6)
    bad = pick(labels, "travel", "H6_HOTEL_CITY", n=2)
    L.snapshot(s, "初始", 0)
    llm = FakeLLM([])
    ev = Evolver(llm, loader)
    for no in goods[:5]:  # 先有几张确认通过的单据作为回放样本
        assert feed(ev, s, loader, no, "approve").outcome == "结论一致"

    # 1. 归因为缺少经验 → 第一次提炼写得太宽（所有住宿都退回），回放时让通过的单据变错，被拦下；第二次写对，生效
    too_wide = {"revise": None, "title": "住宿", "condition": "有住宿", "action": "reject", "subtypes": ["travel"],
                "check": 'len(docs("vat_invoice", category="住宿费")) > 0'}
    right = {"revise": None, "title": "酒店在出差城市", "condition": "酒店所在城市与出差目的地不一致", "action": "reject",
             "subtypes": ["travel"], "check": H6}
    llm.answers += [{"category": "missing_experience", "explanation": "制度里没有"}, too_wide, right]
    r = feed(ev, s, loader, bad[0], "reject", "酒店所在城市与出差目的地不一致")
    assert r.attribution == "missing_experience" and "新增 EXP-001" in r.outcome, r.outcome
    assert "原本判对" in llm.prompts[2]  # 第二次提炼时收到了回放失败的反馈
    e = s.scalar(select(db.Experience).where(db.Experience.code == "EXP-001"))
    assert e.status == "active" and e.replay["broken"] == [] and bad[0] in e.replay["fixed"]

    # 2. 下一张同类违规单据：经验直接拦下，记一次“帮对”，不再调用大模型
    n = len(llm.prompts)
    r = feed(ev, s, loader, bad[1], "reject", "")
    assert r.outcome == "结论一致" and r.fired == ["EXP-001"] and len(llm.prompts) == n
    s.refresh(e)
    assert (e.applied, e.helped, e.hurt) == (1, 1, 0)

    # 3. 经验误判（审核员认为应通过）→ 修订；修订失败时累计帮倒忙，达到阈值自动下线
    e.check = 'len(docs("vat_invoice", category="住宿费")) > 0'  # 人为改坏，模拟一条有问题的经验
    s.flush()
    llm.answers += [{"title": "x", "condition": "x", "check": None}]
    r = feed(ev, s, loader, goods[5], "approve", "酒店就在出差城市，没有问题")
    assert r.attribution == "experience_wrong" and "未能修订" in r.outcome
    s.refresh(e)
    assert e.hurt == 1 and e.status == "active"
    llm.answers += [{"title": "x", "condition": "x", "check": None}]
    feed(ev, s, loader, goods[0], "approve", "没有问题")
    s.refresh(e)
    assert e.hurt == 2 and e.status == "retired"

    # 4. 回滚到 EXP-001 刚生效的那一版：恢复生效，内容恢复，版本号加 1
    v = next(x for x in s.scalars(select(db.LibraryVersion)) if "新增 EXP-001" in x.note)
    L.rollback(s, v.id)
    s.refresh(e)
    assert e.status == "active" and e.check == H6 and e.version == 2
