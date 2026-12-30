"""补充“隐藏规则测试集”（split = hidden_test），专门用来测自进化学没学会那 6 条不成文的规矩。

原测试集里隐藏规则的单据只有 18 张，H1、H3 一张都没有，学习曲线会很抖。这里在同一个虚构企业里
另外生成一批单据：每条隐藏规则 8 张违规单，再配 4 张“看起来像但不违规”的单据（办公用品大额发票
附了采购清单、周末招待附了情况说明等），用来发现经验是否被过度泛化。

这批单据从不进入学习流程，只用于评测。原有数据（数据库已有的行、标签文件已有的行、图片）保持不变：
先按原种子复现一遍生成过程，确认和现有数据完全一致，再用另一个随机种子继续生成，追加到末尾。

用法：python -m datagen.extra [--out data] [--seed 20261227] [--per-rule 8] [--near 4]
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import random
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from .build import STREAM_END, STREAM_START, _render_job, generate, jsonable, number
from .catalog import weekday_between
from .claims import HIDDEN_CODES

SPLIT = "hidden_test"
NEAR_MISS = {"office", "entertain"}  # 这两类的 tricky 单据正好是隐藏规则的“擦边但合规”情形


def check_reproduced(ds: Path, claims: list[dict]):
    """复现结果必须和现有标签逐行一致，否则说明生成代码变了，不能往现有数据里追加。"""
    have = [json.loads(l) for l in open(ds / "labels.jsonl", encoding="utf-8")]
    have = [l for l in have if l["split"] != SPLIT]
    mine = [dict(claim_no=c["claim_no"], split=c["split"], order=c["order"], expected_outcome=c["expected_outcome"],
                 violations=[v["code"] for v in c["violations"]]) for c in claims]
    theirs = [dict(claim_no=l["claim_no"], split=l["split"], order=l["order"], expected_outcome=l["expected_outcome"],
                   violations=[v["code"] for v in l["violations"]]) for l in have]
    if mine != theirs:
        raise SystemExit("按原种子复现的单据和现有标签不一致，停止追加")
    att = {a["att_no"] for c in claims for a in c["attachments"]}
    have_att = {json.loads(l)["att_no"] for l in open(ds / "attachments_truth.jsonl", encoding="utf-8")}
    if not att <= have_att:
        raise SystemExit("复现的附件编号和现有附件不一致，停止追加")


def make_extra(gen, rng, per_rule: int, near: int) -> list[dict]:
    gen.r = rng  # 换一个随机源继续生成；编号计数器接着原来的往下走，不会和现有单据、附件、发票冲突
    out = []
    for st, code in HIDDEN_CODES.items():
        for want_hidden in [True] * per_rule + [False] * near:
            for _ in range(60):
                submit = weekday_between(rng, STREAM_START, STREAM_END)
                tricky = not want_hidden and st in NEAR_MISS
                c = gen.generate(st, {code} if want_hidden else set(), submit, tricky)
                if c is not None:
                    break
            else:
                raise SystemExit(f"{st} 生成失败")
            c.update(injection=None, is_history=False, split=SPLIT, order=None)
            out.append(c)
    out.sort(key=lambda c: (c["submit_date"], rng.random()))
    seq = collections.Counter()
    for c in out:
        prefix = "FKT" if c["subtype"] == "payment" else "BXT"
        seq[prefix] += 1
        c["claim_no"] = f"{prefix}2026{seq[prefix]:04d}"
    return out


def insert(path: Path, world, extra: list[dict], meta: dict):
    engine = db.make_engine(str(path))
    with Session(engine) as s:
        if s.scalar(select(db.Claim).where(db.Claim.claim_no.like("%T2026%"))):
            raise SystemExit("数据库里已经有隐藏规则测试集，不重复追加")
        emps = {e.emp_no: e for e in s.scalars(select(db.Employee))}
        ccs = {c.code: c for c in s.scalars(select(db.CostCenter))}
        depts = {d.name: d for d in s.scalars(select(db.Department))}
        sups = {x.name: x for x in s.scalars(select(db.Supplier))}
        known = set(s.scalars(select(db.InvoiceRecord.invoice_no)))
        for c in extra:
            for rec in c["registry"].values():
                if rec["invoice_no"] in known:
                    raise SystemExit(f"发票号冲突：{rec['invoice_no']}")
                s.add(db.InvoiceRecord(invoice_no=rec["invoice_no"], issue_date=rec["issue_date"],
                                       seller_name=rec["seller_name"], seller_tax_id=rec["seller_tax_id"],
                                       buyer_name=rec["buyer_name"], buyer_tax_id=rec["buyer_tax_id"],
                                       total_amount=rec["total"], status=rec["status"]))
            contract_id = None
            if c["contract"]:
                k = c["contract"]
                sup = k["supplier"]
                if sup["name"] not in sups:
                    sups[sup["name"]] = db.Supplier(name=sup["name"], tax_id=sup["tax_id"], address=sup["address"])
                    s.add(sups[sup["name"]])
                    s.flush()
                row = db.Contract(contract_no=k["contract_no"], title=k["title"], supplier_id=sups[sup["name"]].id,
                                  department_id=depts[k["department"]].id, signed_date=k["signed_date"],
                                  total_amount=k["total"],
                                  items=[{x: v for x, v in it.items() if x != "cat"} for it in k["items"]],
                                  payment_terms=jsonable(k["terms"]))
                s.add(row)
                s.flush()
                contract_id = row.id
                for p in c["prior_payments"]:
                    s.add(db.Payment(contract_id=row.id, stage=p["stage"], amount=p["amount"], paid_date=p["paid_date"]))
            emp = world.emp(c["employee_no"])
            claim = db.Claim(claim_no=c["claim_no"], claim_type=c["claim_type"], subtype=c["subtype"],
                             employee_id=emps[c["employee_no"]].id, cost_center_id=ccs[emp.cost_center].id,
                             budget_subject=c["budget_subject"], title=c["title"], submit_date=c["submit_date"],
                             total_amount=c["total"], trip=jsonable(c["trip"]), contract_id=contract_id,
                             payment_stage=c["stage"], is_history=False, status="submitted")
            s.add(claim)
            s.flush()
            for l in c["lines"]:
                s.add(db.ClaimLine(claim_id=claim.id, category=l["category"], description=l["description"],
                                   amount=l["amount"], occurred_date=l["date"], days=l["days"],
                                   attachment_no=l["att_no"]))
            for a in c["attachments"]:
                s.add(db.Attachment(att_no=a["att_no"], claim_id=claim.id,
                                    file_path=f"dataset/images/{a['att_no']}.jpg", sha256=meta[a["att_no"]]["sha256"]))
        s.commit()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--per-rule", type=int, default=8)
    ap.add_argument("--near", type=int, default=4)
    ap.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 2))
    args = ap.parse_args()
    out = Path(args.out)
    ds, img_dir = out / "dataset", out / "dataset" / "images"

    world, gen, history, claims, _ = generate(args.seed)
    number(random.Random(args.seed + 1), history, claims)
    check_reproduced(ds, claims)
    extra = make_extra(gen, random.Random(args.seed + 2026), args.per_rule, args.near)

    jobs = []
    for c in extra:
        for a in c["attachments"]:
            if (img_dir / f"{a['att_no']}.jpg").exists():
                raise SystemExit(f"图片已存在：{a['att_no']}")
            s = int(hashlib.md5(f"{args.seed}:{a['att_no']}".encode()).hexdigest()[:8], 16)
            jobs.append((a, str(img_dir / f"{a['att_no']}.jpg"), s))
    meta = {}
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for att_no, fields, size, sha in ex.map(_render_job, jobs, chunksize=4):
            meta[att_no] = dict(fields=fields, size=size, sha256=sha)
    insert(out / "finaudit.db", world, extra, meta)

    with open(ds / "labels.jsonl", "a", encoding="utf-8") as f:
        for c in extra:
            f.write(json.dumps(jsonable(dict(
                claim_no=c["claim_no"], split=c["split"], order=c["order"], claim_type=c["claim_type"],
                subtype=c["subtype"], expected_outcome=c["expected_outcome"], violations=c["violations"],
                tricky=c["tricky"], injection=c["injection"])), ensure_ascii=False) + "\n")
    with open(ds / "claims_truth.jsonl", "a", encoding="utf-8") as f:
        for c in extra:
            f.write(json.dumps(jsonable(c), ensure_ascii=False) + "\n")
    with open(ds / "attachments_truth.jsonl", "a", encoding="utf-8") as f:
        for c in extra:
            for a in c["attachments"]:
                m = meta[a["att_no"]]
                f.write(json.dumps(dict(att_no=a["att_no"], claim_no=c["claim_no"], kind=a["kind"],
                                        capture=a["capture"], size=m["size"], fields=m["fields"],
                                        duplicate_of=a.get("duplicate_of")), ensure_ascii=False) + "\n")
    stat = collections.Counter((c["subtype"], "/".join(v["code"] for v in c["violations"]) or
                                ("擦边合规" if c["tricky"] else "合规")) for c in extra)
    print(f"追加 {len(extra)} 张单据、{len(meta)} 张图片")
    for k, v in sorted(stat.items()):
        print(" ", k, v)


if __name__ == "__main__":
    main()
