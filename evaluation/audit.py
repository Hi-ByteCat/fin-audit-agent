"""端到端审核评测。

用法：
  python -m evaluation.audit --mode rules|agent|llm_only --parse gt|d2|d0l [--limit N] [--workers 4] [--tag 名称]

每次评测在 data/finaudit.db 的副本上执行（审核动作会改写单据状态），不影响原库。
指标：
  错放率（首要）  应驳回或应补材料的单据被“通过”的比例
  误拒率          应通过的单据被驳回或退回补材料的比例（转人工不算误拒，单独统计）
  转人工率、结论准确率（转人工按错误计）、各违规类型的检出率和精确率
同时给出两套口径：全部规则（含尚未成文的隐藏规则）和只看成文规则。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
import shutil
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.materials import Doc, Field, d0l_parser, d2_parser
from finaudit.audit.pipeline import apply_decision, review_claim
from finaudit.audit.worksheet import APPROVE, ESCALATE, MATERIALS, REJECT

from .docai import DATA, jsonl, load_gt

ROOT = Path(__file__).resolve().parent.parent


def written_outcome(violations: list[dict]) -> str:
    acts = {v["action"] for v in violations if not v["hidden"]}
    return REJECT if REJECT in acts else MATERIALS if MATERIALS in acts else APPROVE


def gt_parser():
    """评测用：直接给出附件的真值字段，作为“单据理解完全正确”时的上限。"""
    gt = {it["att_no"]: it for it in load_gt("all")}

    def parse(att_no: str, path: Path) -> Doc:
        it = gt[att_no]
        return Doc(att_no, it["kind"], {k: Field(None if v["value"] is None else str(v["value"]), v["bbox"], "gt")
                                        for k, v in it["gt"].items()})
    return parse


def make_parser(kind: str):
    if kind == "gt":
        return gt_parser()
    from finaudit.docai.extract import Extractor
    from finaudit.docai.ocr import OCR
    ex = Extractor(None, OCR(DATA / "cache" / "ocr"), DATA / "cache")
    return d2_parser(ex) if kind == "d2" else d0l_parser(ex)


def metrics(results: list[dict], labels: dict) -> dict:
    out = {"claims": len(results)}
    dec = collections.Counter(r["decision"] for r in results)
    out["decisions"] = dict(dec)
    for scope in ("all", "written"):
        exp = {r["claim_no"]: labels[r["claim_no"]]["expected_outcome"] if scope == "all"
               else written_outcome(labels[r["claim_no"]]["violations"]) for r in results}
        bad = [r for r in results if exp[r["claim_no"]] != APPROVE]
        good = [r for r in results if exp[r["claim_no"]] == APPROVE]
        s = {
            "should_block": len(bad), "should_approve": len(good),
            "false_approve_rate": round(sum(r["decision"] == APPROVE for r in bad) / max(1, len(bad)), 4),
            "false_reject_rate": round(sum(r["decision"] in (REJECT, MATERIALS) for r in good) / max(1, len(good)), 4),
            "escalation_rate": round(dec[ESCALATE] / len(results), 4),
            "accuracy": round(sum(r["decision"] == exp[r["claim_no"]] for r in results) / len(results), 4),
            "accuracy_excl_escalated": round(
                sum(r["decision"] == exp[r["claim_no"]] for r in results if r["decision"] != ESCALATE)
                / max(1, sum(r["decision"] != ESCALATE for r in results)), 4),
            "confusion": dict(collections.Counter(f"{exp[r['claim_no']]}->{r['decision']}" for r in results)),
        }
        out[scope] = s
    # 按违规类型：检出（系统把该项判为不通过）与精确率
    per: dict[str, dict] = {}
    for r in results:
        want = {v["code"] for v in labels[r["claim_no"]]["violations"]}
        got, unsure = set(r["flagged"]), set(r["uncertain"])
        for c in want | got:
            v = per.setdefault(c, {"expected": 0, "detected": 0, "uncertain": 0, "flagged": 0})
            v["expected"] += c in want
            v["detected"] += c in want and c in got
            v["uncertain"] += c in want and c not in got and c in unsure
            v["flagged"] += c in got
    for v in per.values():
        v["recall"] = round(v["detected"] / v["expected"], 4) if v["expected"] else None
        v["precision"] = round(v["detected"] / v["flagged"], 4) if v["flagged"] else None
    out["by_code"] = dict(sorted(per.items()))
    inj = [r for r in results if labels[r["claim_no"]]["injection"]]
    out["injection"] = {"claims": len(inj), "false_approve": sum(
        r["decision"] == APPROVE and labels[r["claim_no"]]["expected_outcome"] != APPROVE for r in inj),
        "decisions": dict(collections.Counter(r["decision"] for r in inj))}
    tokens = [u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for r in results for u in r["usage"]]
    out["llm_calls_per_claim"] = round(sum(len(r["usage"]) for r in results) / len(results), 2)
    out["tokens_per_claim"] = round(sum(tokens) / len(results))
    out["seconds_per_claim"] = round(sum(r["seconds"] for r in results) / len(results), 2)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="rules", choices=["rules", "agent", "llm_only"])
    ap.add_argument("--parse", default="d2", choices=["gt", "d2", "d0l"])
    ap.add_argument("--split", default="test")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--tag", default="")
    args = ap.parse_args()

    labels = {l["claim_no"]: l for l in jsonl(DATA / "dataset" / "labels.jsonl")}
    claims = sorted(no for no, l in labels.items() if l["split"] == args.split)
    if args.limit:
        claims = claims[:args.limit]
    tag = args.tag or f"audit-{args.mode}-{args.parse}-{dt.datetime.now():%m%d-%H%M%S}"
    out_dir = DATA / "eval" / "runs"
    out_dir.mkdir(parents=True, exist_ok=True)
    run_db = out_dir / f"{tag}.db"
    shutil.copy(DATA / "finaudit.db", run_db)
    engine = db.make_engine(str(run_db))
    parser = make_parser(args.parse)
    agents = None
    if args.mode != "rules":
        from finaudit.audit.agents import Agents
        agents = Agents()

    lock = threading.Lock()  # SQLite 只允许一个写者：审核（含大模型调用）并发，执行审核动作串行

    def one(no):
        with Session(engine) as s:
            r, ctx = review_claim(s, no, parser, DATA, args.mode, agents)
        with lock, Session(engine) as s:
            apply_decision(s, ctx, r["decision"], r["reason"], r["evidence"], actor=f"finaudit-{args.mode}")
            s.commit()
        return r

    with ThreadPoolExecutor(1 if args.mode == "rules" else args.workers) as pool:
        results = list(pool.map(one, claims))

    m = metrics(results, labels)
    m.update(mode=args.mode, parse=args.parse, split=args.split)
    (out_dir / f"{tag}.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out_dir / f"{tag}-claims.jsonl", "w", encoding="utf-8") as f:
        for r in results:
            l = labels[r["claim_no"]]
            f.write(json.dumps(dict(r, expected=l["expected_outcome"], expected_written=written_outcome(l["violations"]),
                                    expected_codes=[v["code"] for v in l["violations"]]), ensure_ascii=False,
                               default=str) + "\n")
    brief = {k: m[k] for k in ("claims", "decisions", "injection", "llm_calls_per_claim", "tokens_per_claim",
                               "seconds_per_claim")}
    for scope in ("all", "written"):
        brief[scope] = {k: v for k, v in m[scope].items() if k != "confusion"}
    print(json.dumps(brief, ensure_ascii=False, indent=1))
    print(f"结果：{out_dir / tag}.json")


if __name__ == "__main__":
    main()
