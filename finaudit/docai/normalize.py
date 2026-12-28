"""字段值归一化，用于比对。"""
from __future__ import annotations

import difflib
import re
import unicodedata

_DATE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})")
_NUM = re.compile(r"-?\d+(?:\.\d+)?")


def text(v) -> str:
    if v is None:
        return ""
    s = unicodedata.normalize("NFKC", str(v))
    s = re.sub(r"\s+", "", s).replace("*", "")
    return s.strip("：:;；,，。.")


# OCR 常见的形近字混淆，只用于“OCR 与模型读数是否一致”的比对，不改动抽取值
_CONFUSABLE = str.maketrans({"O": "0", "o": "0", "D": "0", "Q": "0", "I": "1", "l": "1", "|": "1",
                             "Z": "2", "S": "5", "B": "8", "G": "6"})


def ocr_key(v) -> str:
    return text(v).translate(_CONFUSABLE)


def date(v) -> str | None:
    if v is None:
        return None
    m = _DATE.search(unicodedata.normalize("NFKC", str(v)))
    return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" if m else None


def money(v) -> str | None:
    if v is None:
        return None
    s = unicodedata.normalize("NFKC", str(v)).replace(",", "").replace("¥", "").replace("元", "")
    m = _NUM.search(s)
    return f"{float(m[0]):.2f}" if m else None


def integer(v) -> str | None:
    if v is None:
        return None
    m = _NUM.search(unicodedata.normalize("NFKC", str(v)))
    if not m:
        return None
    x = float(m[0])
    return str(int(x)) if x == int(x) else None


def ratio(v) -> str | None:
    if v is None:
        return None
    s = unicodedata.normalize("NFKC", str(v))
    m = _NUM.search(s)
    if not m:
        return None
    x = float(m[0])
    if "%" in s or x > 1:
        x /= 100
    return f"{x:.2f}"


def boolean(v) -> str | None:
    if v is None:
        return None
    if isinstance(v, bool):
        return "有" if v else "无"
    s = text(v).lower()
    if s in ("有", "是", "true", "yes", "已盖章", "盖章"):
        return "有"
    if s in ("无", "否", "没有", "false", "no", "未盖章"):
        return "无"
    return None


NORMALIZERS = {"text": text, "longtext": text, "date": date, "money": money, "int": integer, "ratio": ratio,
               "bool": boolean}


def norm(kind: str, v):
    return NORMALIZERS[kind](v)


def equal(kind: str, pred, gold) -> bool:
    p, g = norm(kind, pred), norm(kind, gold)
    if kind == "longtext":
        if not g:
            return not p
        return difflib.SequenceMatcher(None, p or "", g).ratio() >= 0.9
    if kind == "text":
        return (p or "") == (g or "")
    return p is not None and p == g


def values_in_text(kind: str, s: str) -> set[str]:
    """从一段 OCR 文字里提取某类型的所有候选值，用于交叉校验。"""
    s = unicodedata.normalize("NFKC", s)
    if kind == "date":
        return {f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3]):02d}" for m in _DATE.finditer(s)}
    if kind in ("money", "int", "ratio"):
        out = set()
        for m in _NUM.finditer(s.replace(",", "")):
            v = norm(kind, m[0] + ("%" if kind == "ratio" and s[m.end():m.end() + 1] == "%" else ""))
            if v is not None:
                out.add(v)
        return out
    return set()
