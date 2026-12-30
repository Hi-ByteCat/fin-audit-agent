"""自进化评测：学习曲线。

把数据流（stream，448 张）按时间顺序逐张审核；每张审完由“模拟审核员”给出正确结论（来自标签），
结论不同时附上理由（违规说明，隐藏规则就是审核员会写的那句话）。每处理 batch 张，在从不参与学习的
测试集（test 152 张 + hidden_test 72 张）上测一次。

  E0 不进化   只用成文制度
  E1 直接记忆 纠正原样存进案例库，审核时检索相似案例给决策 Agent 参考（只能在 agent 模式下起作用）
  E2 受控进化 归因 → 提炼 → 回放验证 → 生效（finaudit.evolve.engine）

用法：
  python -m evaluation.evolve --variant e2 --stream-mode rules --eval-mode rules --batch 50
  python -m evaluation.evolve --variant e1 --stream-mode agent --eval-mode agent --checkpoints 0,150,300,448

模拟审核员看到的是标签里的真实结论，相当于每张单据都经过人工复核（试点期的做法）。审核员只写理由，
不告诉系统具体条件。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import random
import shutil
import time
from concurrent.futures import ThreadPoolExecutor

from sqlalchemy import func, select

from finaudit import db
from finaudit.audit.materials import INVOICE_KINDS, load_context
from finaudit.audit.pipeline import review_claim
from finaudit.audit.rules import RuleEngine
from finaudit.audit.worksheet import ACTION_ZH, APPROVE
from finaudit.evolve import library as L

from .audit import make_parser, metrics
from .docai import DATA, jsonl


# 审核员个人的“额外要求”：制度里没有、标签也不认可的退回理由，用来模拟审核员偶尔判错
WHIMS = {
    "travel": "出差超过 3 天的需要附每日行程说明",
    "office": "办公用品报销需要附部门负责人签字的申请单",
    "entertain": "招待人数超过 5 人的需要附参加人员名单",
    "meeting": "会议费需要附会议纪要",
    "telecom": "通讯费需要附运营商话费详单",
    "taxi": "单张出租车发票超过 50 元的需要说明用途",
    "payment": "付款金额超过 10 万元的需要附付款申请表",
}


def reviewer(label: dict, result: dict, noise: float = 0.0, seed: int = 0) -> tuple[str, str]:
    """模拟审核员：给出正确结论；与系统不同时写理由。noise > 0 时，应通过的单据有这个概率被审核员按个人要求退回。"""
    final = label["expected_outcome"]
    if noise and final == APPROVE and random.Random(f"{seed}:{label['claim_no']}").random() < noise:
        final = "request_materials"
        return final, WHIMS[label["subtype"]]
    if result["decision"] == final:
        return final, ""
    if final == APPROVE:
        why = "；".join(label["tricky"]) or "材料齐全，符合规定"
        return final, f"复核认为本单符合要求，予以通过（{why}）"
    vs = [v for v in label["violations"] if v["action"] == final]
    return final, "；".join(f"{v['desc']}（{v['details'][0]}）" if v["details"] else v["desc"] for v in vs)


def settle(session, ctx, final: str):
    """记下最终结论。通过时登记票号，和正式流程一致，供后续单据查重。"""
    ctx.claim.status = {"approve": "approved", "reject": "rejected", "request_materials": "pending_materials"}[final]
    if final == APPROVE:
        for d in ctx.docs:
            no = d.text("invoice_no")
            if d.kind in INVOICE_KINDS and no and not session.scalar(
                    select(db.ReimbursedInvoice).where(db.ReimbursedInvoice.invoice_no == no)):
                session.add(db.ReimbursedInvoice(invoice_no=no, claim_id=ctx.claim.id))


def brief(results: list[dict], labels: dict) -> dict:
    m = metrics(results, labels)
    out = {k: m["all"][k] for k in ("accuracy", "false_approve_rate", "false_reject_rate", "escalation_rate")}
    out["claims"] = len(results)
    hid = [r for r in results if any(v["hidden"] for v in labels[r["claim_no"]]["violations"])]
    out["hidden_claims"] = len(hid)
    out["hidden_caught"] = round(sum(r["decision"] == labels[r["claim_no"]]["expected_outcome"] for r in hid)
                                 / max(1, len(hid)), 4)
    per = collections.defaultdict(lambda: [0, 0])
    for r in hid:
        for v in labels[r["claim_no"]]["violations"]:
            if v["hidden"]:
                per[v["code"]][1] += 1
                per[v["code"]][0] += r["decision"] == labels[r["claim_no"]]["expected_outcome"]
    out["hidden_by_rule"] = {k: f"{a}/{b}" for k, (a, b) in sorted(per.items())}
    near = [r for r in results if labels[r["claim_no"]]["tricky"] and labels[r["claim_no"]]["expected_outcome"] == APPROVE]
    out["near_miss"] = len(near)
    out["near_miss_false_reject"] = sum(r["decision"] in ("reject", "request_materials") for r in near)
    out["tokens"] = sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for r in results for u in r["usage"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--variant", required=True, choices=["e0", "e1", "e2"])
    ap.add_argument("--parse", default="gt", choices=["gt", "d2", "d0l"], help="数据流单据的识别方式")
    ap.add_argument("--eval-parse", default="", choices=["", "gt", "d2", "d0l"], help="测试集的识别方式，默认同 --parse")
    ap.add_argument("--noise", type=float, default=0.0, help="审核员判错（按个人要求退回）的概率")
    ap.add_argument("--no-gate", action="store_true", help="消融：不做回放验证，候选对触发单据成立就生效")
    ap.add_argument("--no-retire", action="store_true", help="消融：不按 helped/hurt 自动下线")
    ap.add_argument("--stream-mode", default="rules", choices=["rules", "agent"])
    ap.add_argument("--eval-mode", default="rules", choices=["rules", "agent"])
    ap.add_argument("--eval-splits", default="test,hidden_test")
    ap.add_argument("--batch", type=int, default=50)
    ap.add_argument("--checkpoints", default="", help="逗号分隔的已处理单数；默认每 batch 张一次")
    ap.add_argument("--limit", type=int, default=0, help="只处理数据流前 N 张（调试用）")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--tag", default="")
    args = ap.parse_args()

    labels = {l["claim_no"]: l for l in jsonl(DATA / "dataset" / "labels.jsonl")}
    stream = sorted((l for l in labels.values() if l["split"] == "stream"), key=lambda l: l["order"])
    stream = [l["claim_no"] for l in stream][:args.limit or None]
    splits = args.eval_splits.split(",")
    evals = {sp: sorted(no for no, l in labels.items() if l["split"] == sp) for sp in splits}
    n = len(stream)
    points = sorted({int(x) for x in args.checkpoints.split(",") if x} if args.checkpoints
                    else set(range(0, n, args.batch)) | {n})
    tag = args.tag or f"evolve-{args.variant}-{args.stream_mode}-{args.eval_mode}-{args.parse}-{dt.datetime.now():%m%d-%H%M}"
    out_dir = DATA / "eval" / "runs"
    run_db = out_dir / f"{tag}.db"
    shutil.copy(DATA / "finaudit.db", run_db)
    engine = db.make_engine(str(run_db))
    db.Base.metadata.create_all(engine)
    SF = db.make_session_factory(engine)
    parser = make_parser(args.parse)
    eparser = make_parser(args.eval_parse) if args.eval_parse and args.eval_parse != args.parse else parser

    agents = None
    if "agent" in (args.stream_mode, args.eval_mode):
        from finaudit.audit.agents import Agents
        agents = Agents()
    memory = None
    if args.variant == "e1":
        from finaudit.evolve.memory import CaseMemory
        memory = CaseMemory()
    s = SF()
    cache: dict = {}

    def loader(no):
        if no not in cache:
            ctx = load_context(s, no, parser, DATA)
            cache[no] = (ctx, RuleEngine(s).run(ctx).items)
        return cache[no]

    evolver = None
    if args.variant == "e2":
        from finaudit.evolve.engine import Evolver
        from finaudit.llm import LLM
        evolver = Evolver(agents.llm if agents else LLM(), loader, log=print, gate=not args.no_gate,
                          retire_hurt=10 ** 9 if args.no_retire else 2)
        L.snapshot(s, "初始：空经验库", 0)
        s.commit()

    def evaluate(processed: int) -> dict:
        exps = L.load(s) if evolver else None
        res = {"processed": processed, "library_version": L.current_version(s) if evolver else None,
               "active": len(exps or []), "memory": s.scalar(select(func.count(db.CaseMemory.id))) if memory else None}
        for sp, nos in evals.items():
            def one(no):
                with SF() as es:
                    r, _ = review_claim(es, no, eparser, DATA, args.eval_mode, agents, experiences=exps, memory=memory)
                return r
            with ThreadPoolExecutor(1 if args.eval_mode == "rules" else args.workers) as pool:
                rs = list(pool.map(one, nos))
            res[sp] = brief(rs, labels)
        print(json.dumps({k: (v if not isinstance(v, dict) else {x: v[x] for x in (
            "accuracy", "false_approve_rate", "false_reject_rate", "hidden_caught", "near_miss_false_reject")})
            for k, v in res.items()}, ensure_ascii=False), flush=True)
        return res

    t0 = time.time()
    curve, rows = [], []
    stream_usage: list = []
    if 0 in points:
        curve.append(evaluate(0))
    for i, no in enumerate(stream, 1):
        r, ctx = review_claim(s, no, parser, DATA, args.stream_mode, agents,
                              experiences=L.load(s) if evolver else None, memory=memory)
        stream_usage += r["usage"]
        final, comment = reviewer(labels[no], r, args.noise)
        settle(s, ctx, final)
        row = {"i": i, "claim_no": no, "subtype": labels[no]["subtype"], "system": r["decision"], "final": final,
               "comment": comment}
        if evolver:
            ev = evolver.on_feedback(s, no, r, final, comment, processed=i)
            row.update(fired=ev.fired, attribution=ev.attribution, outcome=ev.outcome)
            if r["decision"] != final:
                print(f"[{i}] {no} {labels[no]['subtype']} {ACTION_ZH[r['decision']]}→{ACTION_ZH[final]}："
                      f"{ev.attribution} {ev.outcome}", flush=True)
        elif memory is not None and r["decision"] != final:
            memory.add(s, ctx, final, comment)
            row.update(outcome="存入案例库")
        s.commit()
        rows.append(row)
        if i in points:
            curve.append(evaluate(i))

    summary = {"variant": args.variant, "parse": args.parse, "eval_parse": args.eval_parse or args.parse,
               "noise": args.noise, "gate": not args.no_gate, "retire": not args.no_retire,
               "stream_noisy": sum(r["comment"] in WHIMS.values() for r in rows), "stream_mode": args.stream_mode,
               "eval_mode": args.eval_mode, "stream": len(stream), "seconds": round(time.time() - t0),
               "stream_errors": sum(r["system"] != r["final"] for r in rows),
               "stream_tokens": sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for u in stream_usage),
               "curve": curve}
    if evolver:
        summary["attribution"] = dict(collections.Counter(r["attribution"] for r in rows if r.get("attribution")))
        summary["evolve_tokens"] = sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for u in evolver.usage)
        summary["evolve_calls"] = len(evolver.usage)
        summary["experiences"] = [
            {"code": e.code, "version": e.version, "status": e.status, "title": e.title, "condition": e.condition,
             "action": e.action, "subtypes": e.subtypes, "check": e.check, "applied": e.applied, "helped": e.helped,
             "hurt": e.hurt, "source_cases": e.source_cases}
            for e in s.scalars(select(db.Experience).order_by(db.Experience.id))]
        summary["library_versions"] = [{"version": v.id, "processed": v.processed, "note": v.note, "active": len(v.snapshot)}
                                       for v in s.scalars(select(db.LibraryVersion).order_by(db.LibraryVersion.id))]
    (out_dir / f"{tag}.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    with open(out_dir / f"{tag}-stream.jsonl", "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")
    s.close()
    print(f"结果：{out_dir / tag}.json")


if __name__ == "__main__":
    main()
