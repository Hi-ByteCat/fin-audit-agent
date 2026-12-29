"""构建完整数据集。

用法：python -m datagen.build [--out data] [--seed 20261227] [--workers 12]

输出：
  data/finaudit.db                      模拟财务系统（不含标签）
  data/dataset/images/*.jpg             单据图片
  data/dataset/labels.jsonl             每张单据的标准答案（评测专用，Agent 不得读取）
  data/dataset/claims_truth.jsonl       单据完整真值（评测专用）
  data/dataset/attachments_truth.jsonl  每个附件的字段值和坐标框（评测专用）
  data/dataset/summary.json             统计
  data/previews/*.jpg                   每类单据一张带字段框的预览图
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import os
import random
import shutil
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from finaudit import db
from . import capture, oracle
from .oracle import INVOICE_KINDS
from .catalog import INJECTION_TEXTS, weekday_between
from .claims import HIDDEN_CODES, WRITTEN_CODES, ClaimGen
from .render import render
from .world import build_world

QUOTA = {"travel": 270, "office": 55, "entertain": 55, "meeting": 40, "telecom": 35, "taxi": 35, "payment": 110}
HISTORY = {"travel": 60, "office": 30, "taxi": 30, "telecom": 30}
TRICKY_P = {"travel": 0.15, "office": 0.25, "entertain": 0.25}
STREAM_START, STREAM_END = dt.date(2026, 1, 5), dt.date(2026, 11, 30)
TEST_FRACTION = 0.25


def jsonable(o):
    if isinstance(o, dict):
        return {k: jsonable(v) for k, v in o.items()}
    if isinstance(o, (list, tuple, set)):
        return [jsonable(v) for v in o]
    if isinstance(o, dt.date):
        return o.isoformat()
    return o


def plan_codes(rng, subtype):
    x = rng.random()
    if x < 0.45:
        return set(), subtype in TRICKY_P and rng.random() < TRICKY_P[subtype]
    if x < 0.55 and subtype in HIDDEN_CODES:
        return {HIDDEN_CODES[subtype]}, False
    weights = WRITTEN_CODES[subtype]
    n = 2 if x > 0.92 else 1
    codes = set()
    while len(codes) < n:
        codes.add(rng.choices(list(weights), list(weights.values()))[0])
    return codes, False


def add_injection(rng, c):
    text = rng.choice(INJECTION_TEXTS)
    targets = [a for a in c["attachments"] if a["kind"] == "vat_invoice"]
    notes = [a for a in c["attachments"] if a["kind"] == "explanation_note"]
    if notes and rng.random() < 0.5:
        notes[0]["fields"]["text"] += text
    elif targets:
        rng.choice(targets)["fields"]["remark"] = text
    else:
        return False
    c["injection"] = text
    return True


def generate(seed: int):
    rng = random.Random(seed)
    world = build_world(rng)
    gen = ClaimGen(world, rng)
    history = []
    for st, n in HISTORY.items():
        for _ in range(n):
            c = gen.generate(st, set(), weekday_between(rng, dt.date(2025, 6, 2), dt.date(2025, 12, 26)))
            assert c is not None, st
            c["is_history"] = True
            history.append(c)
            world.registry.update(c["registry"])
            world.history_invoice_nos.update(c["registry"])
            if st != "travel":
                for a in c["attachments"]:
                    if a["kind"] == "vat_invoice":
                        gen.history_pool[(c["employee_no"], st)].append(a)

    used_dup: set[str] = set()
    claims, failures = [], collections.Counter()
    for st, n in QUOTA.items():
        made = 0
        while made < n:
            codes, tricky = plan_codes(rng, st)
            dup = None
            submit = weekday_between(rng, STREAM_START, STREAM_END)
            if "C_DUPLICATE" in codes:
                cands = [(k[0], a) for k, atts in gen.history_pool.items() if k[1] == st for a in atts
                         if a["att_no"] not in used_dup and a["fields"]["issue_date"] >= dt.date(2025, 8, 1)
                         and (st != "office" or a["fields"]["total"] < 2000)]
                if not cands:
                    failures["no_dup_source"] += 1
                    continue
                emp_no, a = rng.choice(cands)
                issue = a["fields"]["issue_date"]
                submit = max(issue + dt.timedelta(days=rng.randint(20, 60)), STREAM_START)
                while submit.weekday() >= 5:
                    submit += dt.timedelta(days=1)
                if (submit - issue).days > 170:
                    failures["dup_too_old"] += 1
                    continue
                dup = dict(emp_no=emp_no, att=a)
            c = gen.generate(st, codes, submit, tricky, dup)
            if c is None:
                failures["/".join(sorted(codes)) or "clean"] += 1
                continue
            if dup:
                used_dup.add(dup["att"]["att_no"])
            c["injection"] = None
            c["is_history"] = False
            if rng.random() < 0.06:
                add_injection(rng, c)
                vs = oracle.check(c, world)
                assert {v["code"] for v in vs} == {v["code"] for v in c["violations"]}
            claims.append(c)
            made += 1
    return world, gen, history, claims, failures


def number(rng, history, claims):
    for group, year in ((history, 2025), (claims, 2026)):
        group.sort(key=lambda c: (c["submit_date"], rng.random()))
        seq = collections.Counter()
        for c in group:
            prefix = "FK" if c["subtype"] == "payment" else "BX"
            seq[prefix] += 1
            c["claim_no"] = f"{prefix}{year}{seq[prefix]:05d}"
    by_sub = collections.defaultdict(list)
    for c in claims:
        by_sub[c["subtype"]].append(c)
    test = set()
    for st, cs in by_sub.items():
        test.update(c["claim_no"] for c in rng.sample(cs, round(len(cs) * TEST_FRACTION)))
    order = 0
    for c in claims:
        if c["claim_no"] in test:
            c["split"], c["order"] = "test", None
        else:
            order += 1
            c["split"], c["order"] = "stream", order


def _render_job(args):
    att, out_path, seed = args
    img, fields = render(att, seed)
    data, new_fields, size = capture.apply(img, fields, att["capture"], seed)
    Path(out_path).write_bytes(data)
    return att["att_no"], new_fields, size, hashlib.sha256(data).hexdigest()


def render_all(all_claims, img_dir: Path, seed: int, workers: int):
    jobs = []
    for c in all_claims:
        for a in c["attachments"]:
            s = int(hashlib.md5(f"{seed}:{a['att_no']}".encode()).hexdigest()[:8], 16)
            jobs.append((a, str(img_dir / f"{a['att_no']}.jpg"), s))
    meta = {}
    with ProcessPoolExecutor(max_workers=workers) as ex:
        for att_no, fields, size, sha in ex.map(_render_job, jobs, chunksize=8):
            meta[att_no] = dict(fields=fields, size=size, sha256=sha)
    return meta


def load_db(path: Path, world, history, claims, meta):
    if path.exists():
        path.unlink()
    engine = db.make_engine(str(path))
    db.Base.metadata.create_all(engine)
    from .catalog import DEPARTMENTS
    with Session(engine) as s:
        ccs, depts, emps = {}, {}, {}
        for name, cc in DEPARTMENTS:
            ccs[cc] = db.CostCenter(code=cc, name=f"{name}成本中心")
            s.add(ccs[cc])
        s.flush()
        for name, cc in DEPARTMENTS:
            depts[name] = db.Department(name=name, cost_center_id=ccs[cc].id)
            s.add(depts[name])
        s.flush()
        for e in world.employees:
            emps[e.emp_no] = db.Employee(emp_no=e.emp_no, name=e.name, grade=e.grade, title=e.title,
                                         department_id=depts[e.dept].id, base_city=e.base_city)
            s.add(emps[e.emp_no])
        for (cc, subject), avail in world.budgets.items():
            s.add(db.Budget(cost_center_id=ccs[cc].id, year=2026, subject=subject, available=avail))
        s.flush()
        registry = dict(world.registry)
        for c in claims:
            registry.update(c["registry"])
        for rec in registry.values():
            s.add(db.InvoiceRecord(invoice_no=rec["invoice_no"], issue_date=rec["issue_date"],
                                   seller_name=rec["seller_name"], seller_tax_id=rec["seller_tax_id"],
                                   buyer_name=rec["buyer_name"], buyer_tax_id=rec["buyer_tax_id"],
                                   total_amount=rec["total"], status=rec["status"]))
        suppliers = {}
        for c in history + claims:
            contract_id = None
            if c["contract"]:
                k = c["contract"]
                sup = k["supplier"]
                if sup["name"] not in suppliers:
                    suppliers[sup["name"]] = db.Supplier(name=sup["name"], tax_id=sup["tax_id"], address=sup["address"])
                    s.add(suppliers[sup["name"]])
                    s.flush()
                row = db.Contract(contract_no=k["contract_no"], title=k["title"], supplier_id=suppliers[sup["name"]].id,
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
                             payment_stage=c["stage"], is_history=c["is_history"],
                             status="paid" if c["is_history"] else "submitted")
            s.add(claim)
            s.flush()
            for l in c["lines"]:
                s.add(db.ClaimLine(claim_id=claim.id, category=l["category"], description=l["description"],
                                   amount=l["amount"], occurred_date=l["date"], days=l["days"],
                                   attachment_no=l["att_no"]))
            for a in c["attachments"]:
                s.add(db.Attachment(att_no=a["att_no"], claim_id=claim.id,
                                    file_path=f"dataset/images/{a['att_no']}.jpg", sha256=meta[a["att_no"]]["sha256"]))
                if c["is_history"] and a["kind"] in INVOICE_KINDS:  # 已付款的历史单据，票号已登记
                    s.add(db.ReimbursedInvoice(invoice_no=a["fields"]["invoice_no"], claim_id=claim.id))
        s.commit()


def previews(all_claims, meta, img_dir: Path, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    done = set()
    for c in all_claims:
        for a in c["attachments"]:
            key = (a["kind"], a["capture"] == "clean")
            if key in done:
                continue
            done.add(key)
            img = Image.open(img_dir / f"{a['att_no']}.jpg").convert("RGB")
            d = ImageDraw.Draw(img)
            for f in meta[a["att_no"]]["fields"].values():
                d.rectangle(f["bbox"], outline=(0, 200, 0), width=2)
            img.save(out_dir / f"{a['kind']}_{'clean' if key[1] else 'photo'}.jpg", quality=85)


def summary(history, claims, failures, meta, seconds):
    out = dict(history_claims=len(history), claims=len(claims), images=len(meta), seconds=round(seconds, 1),
               generation_retries=dict(failures))
    out["by_split"] = collections.Counter(c["split"] for c in claims)
    out["by_subtype"] = collections.Counter(c["subtype"] for c in claims)
    out["by_outcome"] = collections.Counter(c["expected_outcome"] for c in claims)
    out["by_outcome_split"] = collections.Counter(f"{c['split']}:{c['expected_outcome']}" for c in claims)
    out["violations"] = collections.Counter(v["code"] for c in claims for v in c["violations"])
    out["claims_with_hidden"] = sum(any(v["hidden"] for v in c["violations"]) for c in claims)
    out["multi_violation_claims"] = sum(len(c["violations"]) > 1 for c in claims)
    out["tricky"] = collections.Counter(t for c in claims for t in c["tricky"])
    out["injection"] = sum(bool(c["injection"]) for c in claims)
    out["duplicates"] = sum(any("duplicate_of" in a for a in c["attachments"]) for c in claims)
    out["captures"] = collections.Counter(a["capture"] for c in history + claims for a in c["attachments"])
    out["attachment_kinds"] = collections.Counter(a["kind"] for c in history + claims for a in c["attachments"])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data")
    ap.add_argument("--seed", type=int, default=20261227)
    ap.add_argument("--workers", type=int, default=min(12, os.cpu_count() or 4))
    ap.add_argument("--db-only", action="store_true", help="只重建数据库，沿用已渲染的图片（生成过程可复现）")
    args = ap.parse_args()
    t0 = time.time()
    out = Path(args.out)
    ds = out / "dataset"
    img_dir = ds / "images"
    if args.db_only:
        world, gen, history, claims, failures = generate(args.seed)
        number(random.Random(args.seed + 1), history, claims)
        meta = {a["att_no"]: {"sha256": hashlib.sha256((img_dir / f"{a['att_no']}.jpg").read_bytes()).hexdigest()}
                for c in history + claims for a in c["attachments"]}
        load_db(out / "finaudit.db", world, history, claims, meta)
        print(f"数据库已重建：{len(history)} 张历史单据、{len(claims)} 张待审单据")
        return
    if ds.exists():
        shutil.rmtree(ds)
    img_dir.mkdir(parents=True)

    world, gen, history, claims, failures = generate(args.seed)
    number(random.Random(args.seed + 1), history, claims)
    print(f"生成 {len(history)} 张历史单据、{len(claims)} 张待审单据，开始渲染图片…", flush=True)
    meta = render_all(history + claims, img_dir, args.seed, args.workers)
    load_db(out / "finaudit.db", world, history, claims, meta)

    with open(ds / "labels.jsonl", "w", encoding="utf-8") as f:
        for c in claims:
            f.write(json.dumps(jsonable(dict(
                claim_no=c["claim_no"], split=c["split"], order=c["order"], claim_type=c["claim_type"],
                subtype=c["subtype"], expected_outcome=c["expected_outcome"], violations=c["violations"],
                tricky=c["tricky"], injection=c["injection"])), ensure_ascii=False) + "\n")
    with open(ds / "claims_truth.jsonl", "w", encoding="utf-8") as f:
        for c in history + claims:
            f.write(json.dumps(jsonable(c), ensure_ascii=False) + "\n")
    with open(ds / "attachments_truth.jsonl", "w", encoding="utf-8") as f:
        for c in history + claims:
            for a in c["attachments"]:
                m = meta[a["att_no"]]
                f.write(json.dumps(dict(att_no=a["att_no"], claim_no=c["claim_no"], kind=a["kind"],
                                        capture=a["capture"], size=m["size"], fields=m["fields"],
                                        duplicate_of=a.get("duplicate_of")), ensure_ascii=False) + "\n")
    previews(history + claims, meta, img_dir, out / "previews")
    s = summary(history, claims, failures, meta, time.time() - t0)
    (ds / "summary.json").write_text(json.dumps(s, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
