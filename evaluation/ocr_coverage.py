"""OCR 可召回率：标准答案里的字段值能否在整页 OCR 文字中找到、能否在正确位置附近找到。

它给出两个上限：D0（只看 OCR 文字）最多能读对多少，D2 的交叉校验最多能核对多少。
用法：python -m evaluation.ocr_coverage --split test
"""
from __future__ import annotations

import argparse
import collections
import json

from finaudit.docai.extract import _matches, _overlap, base_name
from finaudit.docai.ocr import OCR
from finaudit.docai.schemas import field_types

from .docai import DATA, load_gt


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default="test")
    args = ap.parse_args()
    ocr = OCR(DATA / "cache" / "ocr")
    stats = collections.defaultdict(lambda: [0, 0, 0])  # 总数, 整页能找到, 正确位置能找到
    for it in load_gt(args.split):
        lines = ocr.lines(it["path"])
        types = field_types(it["kind"])
        for name, g in it["gt"].items():
            t = types[base_name(name)]
            if t == "bool" or g["value"] in (None, ""):
                continue
            page = _matches(t, g["value"], lines)
            local = False
            if g["bbox"]:
                x0, y0, x1, y1 = g["bbox"]
                near = [l for l in lines if _overlap(l["box"], [x0 - 15, y0 - 15, x1 + 15, y1 + 15]) >= 0.3]
                local = _matches(t, g["value"], near)
            for key in ("all", f"capture:{it['capture']}", f"type:{t}", f"kind:{it['kind']}"):
                s = stats[key]
                s[0] += 1
                s[1] += page
                s[2] += local
    out = {k: {"n": v[0], "page": round(v[1] / v[0], 4), "local": round(v[2] / v[0], 4)} for k, v in sorted(stats.items())}
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
