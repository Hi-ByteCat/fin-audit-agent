"""上传票据：保存、识别、票据快检。

识别方式：
- 本地视觉模型服务在线时用 D2（视觉模型 + OCR 交叉校验，字段带置信度）；
- 否则用 D0-L（OCR 在本机 CPU 上运行，OCR 文字交给文本大模型抽字段）。抽出的值能在 OCR 文字中找到位置的记为
  high，找不到的记为 low（可能是模型补写的），后续核验会把依赖它的项记为“待确认”。
注意：D0-L 会把 OCR 文字发送给文本大模型服务（.env 中配置，默认 DeepSeek）。
"""
from __future__ import annotations

import hashlib
import json
import shutil
import threading
import time
from functools import lru_cache
from pathlib import Path

import httpx
from PIL import Image, ImageOps
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.agents import KIND_ZH, levenshtein
from finaudit.audit.materials import INVOICE_KINDS, Doc, Field
from finaudit.audit.rules import EPS
from finaudit.docai import normalize as N
from finaudit.docai.extract import Extractor
from finaudit.docai.ocr import OCR
from finaudit.docai.vlm import BASE_URL as VLM_URL, VLM
from finaudit.llm import LLM
from finaudit.standards import load_standards

MAX_SIDE = 2400
# 统一社会信用代码（GB 32100）不使用 I、O、Z、S、V；OCR 常把数字认成这几个形近字母
TAX_ID_FIX = str.maketrans({"O": "0", "I": "1", "Z": "2", "S": "5"})
MAX_BYTES = 12 * 1024 * 1024


class TextLLMReader:
    """让文本大模型提供和 VLM 相同的 chat_json 接口，供 D0-L 使用。"""

    def __init__(self):
        self.llm = LLM()

    def chat_json(self, messages: list, schema: dict | None = None, max_tokens: int = 3000):
        msgs = [dict(m) for m in messages]
        if schema is not None:
            msgs[-1]["content"] += ("\n\n只输出一个 JSON 对象，不要输出其他内容。JSON 须符合下面的 JSON Schema：\n"
                                    + json.dumps(schema, ensure_ascii=False))
        r = self.llm.chat(msgs, max_tokens=max_tokens, json_mode=True)
        text = (r["message"].get("content") or "").strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        res = {"usage": r["usage"], "finish_reason": "stop"}
        try:
            return json.loads(text), res
        except json.JSONDecodeError:
            return None, res


def vlm_online() -> bool:
    try:
        return httpx.get(VLM_URL.rstrip("/") + "/models", timeout=1.5).status_code == 200
    except httpx.HTTPError:
        return False


class Intake:
    def __init__(self, data: Path):
        self.dir = data / "uploads"
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cache = data / "cache" / "upload"
        self.ocr = OCR(self.cache / "ocr")
        self.lock = threading.Lock()
        self._reader = None

    # ── 保存 ──
    def next_no(self) -> str:
        with self.lock:
            nums = [int(p.stem[2:]) for p in self.dir.glob("UP*.jpg") if p.stem[2:].isdigit()]
            no = f"UP{(max(nums) + 1 if nums else 1):06d}"
            (self.dir / f"{no}.jpg").touch()  # 占位，防止并发上传取到同一个号
            return no

    def save(self, raw: bytes) -> tuple[str, Path, str]:
        if len(raw) > MAX_BYTES:
            raise ValueError("文件太大（上限 12 MB）")
        try:
            from io import BytesIO
            im = Image.open(BytesIO(raw))
            im = ImageOps.exif_transpose(im).convert("RGB")
        except Exception:
            raise ValueError("无法读取图片，请上传 JPG 或 PNG 格式的票据照片或截图")
        if max(im.size) > MAX_SIDE:
            im.thumbnail((MAX_SIDE, MAX_SIDE))
        no = self.next_no()
        path = self.dir / f"{no}.jpg"
        im.save(path, "JPEG", quality=92)
        return no, path, hashlib.sha256(path.read_bytes()).hexdigest()

    def path(self, no: str) -> Path | None:
        p = self.dir / f"{no}.jpg"
        return p if no.startswith("UP") and p.exists() and p.stat().st_size > 0 else None

    # ── 识别 ──
    def reader(self):
        if self._reader is None:
            self._reader = TextLLMReader()
        return self._reader

    def parse(self, no: str) -> dict:
        """识别一张上传的票据，结果存到 uploads/<no>.parsed.json。"""
        out = self.dir / f"{no}.parsed.json"
        if out.exists():
            return json.loads(out.read_text(encoding="utf-8"))
        src = self.dir / f"{no}.jpg"
        # 识别缓存按图片内容的哈希存（不按上传编号），同一张图重复上传可复用，编号重用也不会串
        path = self.cache / "img" / f"{hashlib.sha256(src.read_bytes()).hexdigest()[:32]}.jpg"
        if not path.exists():
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(src, path)
        t0 = time.time()
        if vlm_online():
            ex = Extractor(VLM(), self.ocr, self.cache)
            r = ex.d2(path)
            method = "视觉模型 + OCR 交叉校验"
            fields = {k: {"value": v["value"], "bbox": v["bbox"], "conf": v.get("conf", "high")} for k, v in r["fields"].items()}
        else:
            ex = Extractor(self.reader(), self.ocr, self.cache)
            r = ex.d0(path, layout=True)
            method = "OCR + 文本大模型"
            fields = {k: {"value": v["value"], "bbox": v["bbox"],
                          "conf": "missing" if v["value"] in (None, "") else "high" if v["bbox"] else "low"}
                      for k, v in r["fields"].items()}
        for k, f in fields.items():
            if k.endswith("tax_id") and isinstance(f["value"], str):
                f["value"] = f["value"].upper().translate(TAX_ID_FIX)
        with Image.open(path) as im:
            w, h = im.size
        res = {"att_no": no, "kind": r["kind"], "method": method, "fields": fields, "width": w, "height": h,
               "seconds": round(time.time() - t0, 1)}
        out.write_text(json.dumps(res, ensure_ascii=False), encoding="utf-8")
        return res

    def doc(self, no: str) -> Doc | None:
        p = self.dir / f"{no}.parsed.json"
        if not p.exists():
            return None
        r = json.loads(p.read_text(encoding="utf-8"))
        return Doc(no, r["kind"], {k: Field(v["value"], v["bbox"], v["conf"]) for k, v in r["fields"].items()})

    def parsed(self, no: str) -> bool:
        return (self.dir / f"{no}.parsed.json").exists()


@lru_cache(maxsize=1)
def standards() -> dict:
    return load_standards()


def quick_checks(s: Session, d: Doc, today) -> list[dict]:
    """票据快检：抬头、查验、查重、报销时限。只针对发票类票据。"""
    if d.kind not in INVOICE_KINDS:
        return []
    company = standards()["company"]
    out = []

    def add(title, status, detail, fix=None):
        out.append({"title": title, "status": status, "detail": detail, **({"suggest": fix} if fix else {})})

    buyer, tax = d.text("buyer_name"), d.text("buyer_tax_id")
    if not (d.f("buyer_name").ok and d.f("buyer_tax_id").ok):
        add("发票抬头为本公司", "uncertain", f"购买方识别不确定：{buyer or '未识别出'} / {tax or '未识别出'}，请核对原票")
    elif buyer == company["name"] and tax == company["tax_id"]:
        add("发票抬头为本公司", "pass", f"购买方 {buyer}，税号一致")
    else:
        add("发票抬头为本公司", "fail", f"购买方为 {buyer} / {tax}，本公司为 {company['name']} / {company['tax_id']}")

    no, total, issued = d.text("invoice_no"), d.money("total"), d.date("issue_date")
    rec = s.scalar(select(db.InvoiceRecord).where(db.InvoiceRecord.invoice_no == no)) if no else None
    if not no:
        add("发票查验", "uncertain", "未识别出发票号码")
    elif rec is None:
        fix = None
        if issued and total is not None:  # 可能是识别错了一两位：按开票日期和金额找候选
            cands = [r for r in s.scalars(select(db.InvoiceRecord).where(db.InvoiceRecord.issue_date == issued))
                     if abs(r.total_amount - total) <= EPS and levenshtein(no, r.invoice_no) <= 2]
            if len(cands) == 1:
                rec, fix = cands[0], cands[0].invoice_no
        if fix:
            add("发票查验", "uncertain",
                f"按识别的号码 {no} 查无此票；查验平台中同开票日期、同金额的发票 {fix} 与它只差一两位，"
                f"很可能是识别错误，请对照原票确认", fix)
            no = fix
        else:
            add("发票查验", "fail", f"查验平台中查无此票（号码 {no}）。注意：演示环境只能查验本系统模拟的发票")
            rec = None
    elif rec.status != "正常":
        add("发票查验", "fail", f"发票 {no} 状态为“{rec.status}”，不能报销")
    elif total is None or issued is None:
        add("发票查验", "uncertain", "票面金额或开票日期未识别出，无法比对")
    elif abs(rec.total_amount - total) > EPS or rec.issue_date != issued:
        add("发票查验", "fail", f"查验平台记录为 {rec.total_amount:.2f} 元 / {rec.issue_date}，票面为 {total:.2f} 元 / {issued}")
    else:
        add("发票查验", "pass", "查验一致：" + "，".join(x for x in (rec.seller_name, f"{rec.total_amount:.2f} 元",
                                                                  str(rec.issue_date)) if x))

    if no:
        dup = s.scalar(select(db.ReimbursedInvoice).where(db.ReimbursedInvoice.invoice_no == no))
        if dup:
            c = s.get(db.Claim, dup.claim_id)
            add("未重复报销", "fail", f"这张发票已在报销单 {c.claim_no if c else dup.claim_id}（{c.title if c else ''}）中报销过")
        else:
            add("未重复报销", "pass", "没有报销记录")

    limit = standards()["invoice_max_age_days"]
    if issued is None:
        add("在报销时限内", "uncertain", "未识别出开票日期")
    elif issued > today:
        add("在报销时限内", "uncertain", f"开票日期 {issued} 晚于报销日期 {today}，请核对开票日期或报销日期")
    else:
        age = (today - issued).days
        add("在报销时限内", "pass" if age <= limit else "fail",
            f"开票 {issued}，距报销日期 {today} 已 {age} 天（时限 {limit} 天）")
    return out


def suggest_line(d: Doc, subtype: str) -> dict | None:
    """按票据类型给出一行费用明细的建议（报销人可修改）。非票据类附件不生成明细。"""
    if d.kind not in INVOICE_KINDS:
        return None
    total, day = d.money("total"), d.date("issue_date")
    if d.kind in ("train_ticket", "flight_itinerary"):
        day = d.date("depart_date") or day
        cat = "交通费"
        desc = "火车票" if d.kind == "train_ticket" else "机票"
        a, b = ("from_station", "to_station") if d.kind == "train_ticket" else ("from_city", "to_city")
        route = "—".join(x for x in (d.text(a), d.text(b)) if x)
        desc = f"{desc} {route}".strip()
    else:
        seller = d.text("seller_name")
        if subtype == "travel":
            cat = "住宿费" if any(k in seller for k in ("酒店", "宾馆", "旅馆", "饭店", "民宿")) else "市内交通费"
        else:
            cat = {"office": "办公费", "entertain": "业务招待费", "meeting": "会议费", "telecom": "通讯费",
                   "taxi": "交通费"}.get(subtype, "其他")
        desc = seller or KIND_ZH.get(d.kind, "")
    return {"category": cat, "description": desc[:60], "amount": total, "date": str(day) if day else None,
            "attachment_no": d.att_no}
