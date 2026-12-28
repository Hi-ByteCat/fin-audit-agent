"""单据理解评测：D0 / D1 / D2 的分类准确率、字段准确率、证据定位和置信度分层。

用法：
  python -m evaluation.docai --split test --methods d0,d0l,d1,d2 [--limit 50] [--workers 8] [--given-kind]
模型输出缓存在 data/cache/，重跑只重算指标。
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from finaudit.docai import normalize as N
from finaudit.docai.extract import Extractor, base_name
from finaudit.docai.ocr import OCR
from finaudit.docai.schemas import KEY_FIELDS, field_types
from finaudit.docai.vlm import VLM

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"


def jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(x) for x in f]


def load_gt(split: str) -> list[dict]:
    ds = DATA / "dataset"
    labels = {l["claim_no"]: l for l in jsonl(ds / "labels.jsonl")}
    truth_atts = {}
    for c in jsonl(ds / "claims_truth.jsonl"):
        for a in c["attachments"]:
            truth_atts[a["att_no"]] = a
    out = []
    for a in jsonl(ds / "attachments_truth.jsonl"):
        lab = labels.get(a["claim_no"])
        if lab is None or (split != "all" and lab["split"] != split):
            continue
        kind = a["kind"]
        types = field_types(kind)
        tf = truth_atts[a["att_no"]]["fields"]
        gt = {}
        for name, f in a["fields"].items():
            if base_name(name) in types:
                gt[name] = {"value": f["value"], "bbox": f["bbox"]}
        if kind == "vat_invoice":
            gt["invoice_type"] = {"value": tf["invoice_type"], "bbox": None}
            gt.setdefault("remark", {"value": "", "bbox": None})
        if kind == "approval_form":
            gt["form_type"] = {"value": tf["form_type"], "bbox": None}
        if kind == "contract":
            for side in ("stamp_a", "stamp_b"):
                gt[side] = {"value": "有" if tf[side] else "无", "bbox": a["fields"].get(side, {}).get("bbox")}
            for i, t in enumerate(tf["terms"]):
                box = a["fields"].get(f"terms.{i}", {}).get("bbox")
                gt[f"terms.{i}.stage"] = {"value": t["stage"], "bbox": box}
                gt[f"terms.{i}.ratio"] = {"value": str(t["ratio"]), "bbox": box}
        out.append(dict(att_no=a["att_no"], claim_no=a["claim_no"], kind=kind, capture=a["capture"],
                        path=str(ds / "images" / f"{a['att_no']}.jpg"), gt=gt))
    return out


def iou(a, b) -> float:
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    inter = max(0, x1 - x0) * max(0, y1 - y0)
    union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
    return inter / union if union > 0 else 0.0


def center_hit(pred, gold, max_area_ratio: float = 3.0) -> bool:
    """预测框包含标准框中心，且面积不超过标准框的若干倍：证据指向了这个值，而不是框住一大片。"""
    cx, cy = (gold[0] + gold[2]) / 2, (gold[1] + gold[3]) / 2
    if not (pred[0] <= cx <= pred[2] and pred[1] <= cy <= pred[3]):
        return False
    area = lambda b: max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return area(pred) <= max_area_ratio * area(gold)


def score(item: dict, pred: dict) -> list[dict]:
    """逐字段比对，返回每个字段一条记录。分类错时用预测类型的字段，大多数字段会对不上。"""
    kind = item["kind"]
    types = field_types(kind)
    rows = []
    for name, g in item["gt"].items():
        t = types[base_name(name)]
        p = pred["fields"].get(name, {"value": None, "bbox": None}) if pred["kind"] == kind else {"value": None,
                                                                                                    "bbox": None}
        ok = N.equal(t, p.get("value"), g["value"])
        hit = chit = None
        if g["bbox"] and ok and t != "longtext":
            hit = bool(p.get("bbox")) and iou(p["bbox"], g["bbox"]) >= 0.5
            chit = bool(p.get("bbox")) and center_hit(p["bbox"], g["bbox"])
        rows.append(dict(att_no=item["att_no"], kind=kind, capture=item["capture"], field=name, base=base_name(name),
                         type=t, key=base_name(name) in KEY_FIELDS[kind], ok=ok, hit=hit, chit=chit, conf=p.get("conf"),
                         pred=p.get("value"), gold=g["value"]))
    return rows


def rate(rows, cond=lambda r: True, attr="ok"):
    sel = [r for r in rows if cond(r) and r[attr] is not None]
    return (round(sum(bool(r[attr]) for r in sel) / len(sel), 4), len(sel)) if sel else (None, 0)


def summarize(method: str, items: list[dict], preds: dict, rows: list[dict]) -> dict:
    kind_acc = sum(preds[i["att_no"]]["kind"] == i["kind"] for i in items) / len(items)
    s = {"method": method, "attachments": len(items), "kind_accuracy": round(kind_acc, 4),
         "field_accuracy": rate(rows), "key_field_accuracy": rate(rows, lambda r: r["key"]),
         "grounding_iou50": rate(rows, attr="hit"),
         "grounding_center": rate(rows, attr="chit"),
         "by_capture": {c: rate(rows, lambda r, c=c: r["capture"] == c) for c in ("clean", "photo_mild", "photo_hard")},
         "key_by_capture": {c: rate(rows, lambda r, c=c: r["key"] and r["capture"] == c)
                            for c in ("clean", "photo_mild", "photo_hard")},
         "by_kind": {k: rate(rows, lambda r, k=k: r["kind"] == k) for k in sorted({i["kind"] for i in items})},
         "by_type": {t: rate(rows, lambda r, t=t: r["type"] == t) for t in sorted({r["type"] for r in rows})}}
    tokens = [u.get("prompt_tokens", 0) + u.get("completion_tokens", 0) for p in preds.values() for u in p["usage"]]
    s["avg_tokens_per_attachment"] = round(sum(tokens) / len(items))
    if method == "d2":
        conf = {}
        for level in ("high", "medium", "low", "missing", "unverified"):
            sel = [r for r in rows if r["conf"] == level]
            conf[level] = {"share": round(len(sel) / len(rows), 4), "accuracy": rate(sel)[0], "n": len(sel)}
        s["confidence"] = conf
        key = [r for r in rows if r["key"]]
        wrong_key = [r for r in key if not r["ok"]]
        s["key_errors_flagged"] = round(sum(r["conf"] != "high" for r in wrong_key) / max(1, len(wrong_key)), 4)
        s["key_high_conf_error_rate"] = rate([r for r in key if r["conf"] == "high"], lambda r: True)[0]
        if s["key_high_conf_error_rate"] is not None:
            s["key_high_conf_error_rate"] = round(1 - s["key_high_conf_error_rate"], 4)
    return s


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test")
    ap.add_argument("--methods", default="d0,d1,d2")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--given-kind", action="store_true", help="跳过分类，直接告诉模型单据类型")
    args = ap.parse_args()

    items = load_gt(args.split)
    if args.limit:
        items = items[:args.limit]
    ocr = OCR(DATA / "cache" / "ocr")
    ex = Extractor(VLM(), ocr, DATA / "cache")
    print(f"{len(items)} 个附件，预先跑 OCR…", flush=True)
    for it in items:
        ocr.lines(it["path"])

    results = {}
    all_rows = {}
    for m in args.methods.split(","):
        def run(it, m=m):
            k = it["kind"] if args.given_kind else None
            if m in ("d0", "d0l"):
                return ex.d0(it["path"], k, layout=m == "d0l")
            if m == "d1":
                return ex.d1(it["path"], k)
            return ex.d2(it["path"], k)

        with ThreadPoolExecutor(args.workers) as pool:
            preds = dict(zip((i["att_no"] for i in items), pool.map(run, items)))
        rows = [r for it in items for r in score(it, preds[it["att_no"]])]
        results[m] = summarize(m, items, preds, rows)
        all_rows[m] = rows
        print(json.dumps(results[m], ensure_ascii=False), flush=True)

    out = DATA / "eval"
    out.mkdir(parents=True, exist_ok=True)
    tag = f"docai-{args.split}{'-givenkind' if args.given_kind else ''}-{dt.datetime.now():%m%d-%H%M}"
    (out / f"{tag}.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    with open(out / f"{tag}-rows.jsonl", "w", encoding="utf-8") as f:
        for m, rows in all_rows.items():
            for r in rows:
                f.write(json.dumps(dict(r, method=m), ensure_ascii=False) + "\n")
    print(f"结果写入 {out / tag}.json")


if __name__ == "__main__":
    main()
