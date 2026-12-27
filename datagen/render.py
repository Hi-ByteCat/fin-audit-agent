"""把单据真值渲染成图片，同时记录每个字段在图上的坐标框。

所有票据都加"仿真样例 · 非真实票据"水印，不复刻真实发票的防伪特征和监制章。
"""
from __future__ import annotations

import datetime as dt
import functools
import math
import random

from PIL import Image, ImageDraw, ImageFont

from .amounts import yuan_upper

FONT_FILES = {
    "sans": "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "sans_b": "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
    "serif": "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc",
    "serif_b": "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc",
}
INK = (25, 25, 30)
LABEL = (90, 70, 60)
BROWN = (150, 70, 40)
WATERMARK = "仿真样例 · 非真实票据"


@functools.lru_cache(None)
def _sc_index(path: str) -> int:
    for i in range(12):
        try:
            f = ImageFont.truetype(path, 12, index=i)
        except OSError:
            break
        family = f.getname()[0]
        if "SC" in family and "Mono" not in family:
            return i
    return 0


@functools.lru_cache(None)
def font(kind: str, size: int):
    path = FONT_FILES[kind]
    return ImageFont.truetype(path, size, index=_sc_index(path))


def cn_date(d: dt.date) -> str:
    return f"{d.year}年{d.month:02d}月{d.day:02d}日"


def money(x: float) -> str:
    return f"{x:,.2f}"


def qty_str(q) -> str:
    return "" if q is None else str(q)


class Canvas:
    def __init__(self, w: int, h: int, bg=(255, 255, 255), seed: int = 0):
        self.img = Image.new("RGB", (w, h), bg)
        self.d = ImageDraw.Draw(self.img)
        self.fields: dict[str, dict] = {}
        self.r = random.Random(seed)
        self.w, self.h = w, h

    def text(self, xy, s, size=24, kind="sans", fill=INK, field=None, value=None, anchor="la"):
        s = str(s)
        f = font(kind, size)
        self.d.text(xy, s, font=f, fill=fill, anchor=anchor)
        bb = self.d.textbbox(xy, s, font=f, anchor=anchor)
        if field:
            self.fields[field] = {"value": str(s if value is None else value), "bbox": [int(v) for v in bb]}
        return bb

    def kv(self, x, y, label, val, size=24, field=None, value=None, gap=4, kind="sans"):
        bb = self.text((x, y), f"{label}：", size, fill=LABEL)
        return self.text((bb[2] + gap, y), val, size, kind=kind, field=field, value=value)

    def wrap(self, x, y, s, width, size=24, line_gap=12, field=None, fill=INK):
        f = font("sans", size)
        lines, cur = [], ""
        for ch in s:
            if self.d.textlength(cur + ch, font=f) > width:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        if cur:
            lines.append(cur)
        boxes = []
        for i, ln in enumerate(lines):
            boxes.append(self.text((x, y + i * (size + line_gap)), ln, size, fill=fill))
        if field and boxes:
            self.fields[field] = {"value": s, "bbox": [min(b[0] for b in boxes), boxes[0][1],
                                                       max(b[2] for b in boxes), boxes[-1][3]]}
        return y + len(lines) * (size + line_gap)

    def rect(self, x0, y0, x1, y1, color=BROWN, width=2):
        self.d.rectangle([x0, y0, x1, y1], outline=color, width=width)

    def hline(self, x0, x1, y, color=BROWN, width=1):
        self.d.line([(x0, y), (x1, y)], fill=color, width=width)

    def vline(self, x, y0, y1, color=BROWN, width=1):
        self.d.line([(x, y0), (x, y1)], fill=color, width=width)

    def table(self, x, y, cols, rows, row_h=44, size=22, color=BROWN, prefix="items", keys=None, header_fill=LABEL):
        """cols: [(表头, 宽度, 对齐)]；rows: 每行若干字符串；keys: 每列对应的字段名（None 表示不记录）。"""
        total_w = sum(c[1] for c in cols)
        self.rect(x, y, x + total_w, y + row_h * (len(rows) + 1), color)
        cx = x
        for title, width, _ in cols:
            self.text((cx + width // 2, y + row_h // 2), title, size, fill=header_fill, anchor="mm")
            cx += width
            if cx < x + total_w:
                self.vline(cx, y, y + row_h * (len(rows) + 1), color)
        for i, row in enumerate(rows):
            ry = y + row_h * (i + 1)
            self.hline(x, x + total_w, ry, color)
            cx = x
            for j, (val, (_, width, align)) in enumerate(zip(row, cols)):
                key = f"{prefix}.{i}.{keys[j]}" if keys and keys[j] else None
                if val != "":
                    if align == "r":
                        self.text((cx + width - 10, ry + row_h // 2), val, size, anchor="rm", field=key)
                    elif align == "c":
                        self.text((cx + width // 2, ry + row_h // 2), val, size, anchor="mm", field=key)
                    else:
                        self.text((cx + 10, ry + row_h // 2), val, size, anchor="lm", field=key)
                cx += width
        return y + row_h * (len(rows) + 1)

    def stamp(self, cx, cy, ring: str, center: str, r=95, color=(205, 35, 45), field=None):
        size = 2 * r + 20
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        c = size // 2
        d.ellipse([c - r, c - r, c + r, c + r], outline=color + (235,), width=7)
        star_r = r * 0.22
        pts = []
        for k in range(10):
            ang = -math.pi / 2 + k * math.pi / 5
            rad = star_r if k % 2 == 0 else star_r * 0.42
            pts.append((c + rad * math.cos(ang), c - r * 0.05 + rad * math.sin(ang)))
        d.polygon(pts, fill=color + (235,))
        f = font("sans_b", int(r * 0.27))
        n = len(ring)
        span = min(250.0, 22.0 * n)
        for k, ch in enumerate(ring):
            ang = math.radians(-90 - span / 2 + span * (k + 0.5) / n)
            px, py = c + r * 0.74 * math.cos(ang), c + r * 0.74 * math.sin(ang)
            tile = Image.new("RGBA", (int(r * 0.4), int(r * 0.4)), (0, 0, 0, 0))
            ImageDraw.Draw(tile).text((tile.width // 2, tile.height // 2), ch, font=f, fill=color + (235,), anchor="mm")
            tile = tile.rotate(-math.degrees(ang) - 90, resample=Image.BICUBIC)
            layer.alpha_composite(tile, (int(px - tile.width / 2), int(py - tile.height / 2)))
        d.text((c, c + r * 0.45), center, font=font("sans_b", int(r * 0.2)), fill=color + (235,), anchor="mm")
        # 印泥不均匀
        px = layer.load()
        for yy in range(size):
            for xx in range(size):
                p = px[xx, yy]
                if p[3]:
                    px[xx, yy] = (p[0], p[1], p[2], int(p[3] * self.r.uniform(0.55, 1.0)))
        layer = layer.rotate(self.r.uniform(-20, 20), resample=Image.BICUBIC)
        x0, y0 = int(cx - size / 2), int(cy - size / 2)
        base = self.img.convert("RGBA")
        base.alpha_composite(layer, (x0, y0))
        self.img = base.convert("RGB")
        self.d = ImageDraw.Draw(self.img)
        if field:
            self.fields[field] = {"value": "有", "bbox": [cx - r, cy - r, cx + r, cy + r]}

    def signature(self, x, y, name, size=44, field=None):
        f = font("serif", size)
        tmp = Image.new("RGBA", (int(size * (len(name) + 1.5)), int(size * 1.8)), (0, 0, 0, 0))
        ImageDraw.Draw(tmp).text((size // 3, size // 4), name, font=f, fill=(30, 40, 110, 240))
        tmp = tmp.transform(tmp.size, Image.AFFINE, (1, 0.32, -size * 0.25, 0, 1, 0), resample=Image.BICUBIC)
        tmp = tmp.rotate(self.r.uniform(-6, 6), resample=Image.BICUBIC, expand=False)
        base = self.img.convert("RGBA")
        base.alpha_composite(tmp, (int(x), int(y)))
        self.img = base.convert("RGB")
        self.d = ImageDraw.Draw(self.img)
        bbox = tmp.getbbox()
        if field and bbox:
            self.fields[field] = {"value": name, "bbox": [int(x + bbox[0]), int(y + bbox[1]), int(x + bbox[2]),
                                                          int(y + bbox[3])]}

    def watermark(self, text=WATERMARK):
        layer = Image.new("RGBA", (self.w * 2, self.h * 2), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        f = font("sans", 46)
        for yy in range(0, self.h * 2, 260):
            for xx in range(0, self.w * 2, 700):
                d.text((xx + (yy // 260 % 2) * 350, yy), text, font=f, fill=(120, 120, 120, 34))
        layer = layer.rotate(25, resample=Image.BICUBIC).crop((self.w // 2, self.h // 2, self.w // 2 + self.w,
                                                                self.h // 2 + self.h))
        base = self.img.convert("RGBA")
        base.alpha_composite(layer)
        self.img = base.convert("RGB")
        self.d = ImageDraw.Draw(self.img)

    def result(self):
        return self.img, self.fields


# ── 各类单据 ──────────────────────────────────────────────────────────────────

def render_vat_invoice(f, seed):
    W, H = 1600, 1040
    c = Canvas(W, H, (255, 253, 247), seed)
    c.text((W // 2, 40), f["invoice_type"], 40, "serif_b", BROWN, anchor="ma")
    c.hline(560, 1040, 100, BROWN, 2)
    c.hline(560, 1040, 106, BROWN, 2)
    c.kv(1130, 46, "发票号码", f["invoice_no"], 22, "invoice_no")
    c.kv(1130, 86, "开票日期", cn_date(f["issue_date"]), 22, "issue_date", f["issue_date"].isoformat())
    x0, x1, y0 = 50, 1550, 150
    c.rect(x0, y0, x1, y0 + 170)
    c.vline(800, y0, y0 + 170)
    for i, ch in enumerate("购买方信息"):
        c.text((x0 + 22, y0 + 18 + i * 30), ch, 22, fill=BROWN, anchor="ma")
    for i, ch in enumerate("销售方信息"):
        c.text((822, y0 + 18 + i * 30), ch, 22, fill=BROWN, anchor="ma")
    c.vline(x0 + 44, y0, y0 + 170)
    c.vline(844, y0, y0 + 170)
    c.kv(x0 + 60, y0 + 30, "名称", f["buyer_name"], 24, "buyer_name")
    c.kv(x0 + 60, y0 + 95, "统一社会信用代码/纳税人识别号", f["buyer_tax_id"], 22, "buyer_tax_id")
    c.kv(860, y0 + 20, "名称", f["seller_name"], 24, "seller_name")
    c.kv(860, y0 + 70, "统一社会信用代码/纳税人识别号", f["seller_tax_id"], 22, "seller_tax_id")
    c.kv(860, y0 + 118, "地址", f["seller_address"], 20, "seller_address")
    cols = [("项目名称", 420, "l"), ("规格型号", 170, "c"), ("单位", 90, "c"), ("数量", 100, "r"), ("单价", 170, "r"),
            ("金额", 200, "r"), ("税率/征收率", 150, "c"), ("税额", 200, "r")]
    rows = [[x["name"], x["spec"], x["unit"], qty_str(x["qty"]), "" if x["price"] is None else f"{x['price']:.2f}",
             f"{x['amount']:.2f}", f"{int(round(x['tax_rate'] * 100))}%", f"{x['tax']:.2f}"] for x in f["items"]]
    rows += [[""] * 8] * (4 - len(rows)) if len(rows) < 4 else []
    y = c.table(x0, y0 + 170, cols, rows, keys=["name", "spec", None, "qty", "price", "amount", "tax_rate", "tax"],
                size=21)
    amt = sum(x["amount"] for x in f["items"])
    tax = sum(x["tax"] for x in f["items"])
    c.rect(x0, y, x1, y + 50)
    c.text((x0 + 20, y + 25), "合        计", 22, fill=LABEL, anchor="lm")
    c.text((x0 + 1150 - 10, y + 25), f"¥{amt:.2f}", 22, anchor="rm")
    c.text((x1 - 10, y + 25), f"¥{tax:.2f}", 22, anchor="rm")
    y += 50
    c.rect(x0, y, x1, y + 56)
    c.text((x0 + 20, y + 28), "价税合计（大写）", 22, fill=LABEL, anchor="lm")
    c.text((x0 + 230, y + 28), yuan_upper(f["total"]), 24, anchor="lm", field="total_upper",
           value=yuan_upper(f["total"]))
    c.text((x0 + 1060, y + 28), "（小写）", 22, fill=LABEL, anchor="lm")
    c.text((x0 + 1160, y + 28), f"¥{f['total']:.2f}", 26, "sans_b", anchor="lm", field="total",
           value=f"{f['total']:.2f}")
    y += 56
    c.rect(x0, y, x1, y + 120)
    for i, ch in enumerate("备注"):
        c.text((x0 + 22, y + 30 + i * 36), ch, 22, fill=BROWN, anchor="ma")
    c.vline(x0 + 44, y, y + 120)
    if f.get("remark"):
        c.wrap(x0 + 60, y + 16, f["remark"], 1400, 21, 10, field="remark")
    c.kv(x0 + 10, y + 140, "开票人", f["drawer"], 22, "drawer")
    c.watermark()
    return c.result()


def render_train_ticket(f, seed):
    W, H = 1300, 800
    c = Canvas(W, H, (232, 243, 250), seed)
    blue = (40, 90, 140)
    c.text((W // 2, 34), "电子发票（铁路电子客票）", 38, "serif_b", blue, anchor="ma")
    c.kv(60, 110, "发票号码", f["invoice_no"], 22, "invoice_no")
    c.kv(760, 110, "开票日期", cn_date(f["issue_date"]), 22, "issue_date", f["issue_date"].isoformat())
    c.text((260, 230), f["from_station"] + "站", 50, "sans_b", anchor="mm", field="from_station", value=f["from_station"])
    c.text((650, 200), f["train_no"], 34, "sans_b", anchor="mm", field="train_no")
    c.text((650, 250), "———————→", 30, fill=blue, anchor="mm")
    c.text((1040, 230), f["to_station"] + "站", 50, "sans_b", anchor="mm", field="to_station", value=f["to_station"])
    c.text((90, 320), f"{cn_date(f['depart_date'])}", 30, field="depart_date", value=f["depart_date"].isoformat())
    c.text((420, 320), f"{f['depart_time']}开", 30, field="depart_time", value=f["depart_time"])
    c.text((700, 320), f["car_seat"], 30, field="car_seat")
    c.text((1000, 320), f["seat_class"], 30, field="seat_class")
    c.kv(90, 390, "票价", f"¥{f['fare']:.2f}", 30, "total", f"{f['fare']:.2f}")
    c.text((90, 460), f["passenger_id"], 26, field="passenger_id")
    c.text((520, 460), f["passenger_name"], 30, "sans_b", field="passenger_name")
    c.kv(90, 530, "电子客票号", f["eticket_no"], 22, "eticket_no")
    c.hline(60, 1240, 590, blue, 2)
    c.kv(90, 620, "购买方名称", f["buyer_name"], 24, "buyer_name")
    c.kv(90, 670, "统一社会信用代码", f["buyer_tax_id"], 24, "buyer_tax_id")
    c.text((W - 60, 740), "仅供报销使用", 20, fill=blue, anchor="rm")
    c.watermark()
    return c.result()


def render_flight_itinerary(f, seed):
    W, H = 1600, 900
    c = Canvas(W, H, (255, 255, 252), seed)
    green = (40, 110, 90)
    c.text((W // 2, 34), "电子发票（航空运输电子客票行程单）", 38, "serif_b", green, anchor="ma")
    c.kv(1100, 110, "发票号码", f["invoice_no"], 22, "invoice_no")
    c.kv(1100, 150, "开票日期", cn_date(f["issue_date"]), 22, "issue_date", f["issue_date"].isoformat())
    c.kv(60, 130, "旅客姓名", f["passenger_name"], 26, "passenger_name")
    c.kv(500, 130, "有效身份证件号码", f["passenger_id"], 22, "passenger_id")
    cols = [("自 FROM", 220, "c"), ("至 TO", 220, "c"), ("承运人", 220, "c"), ("航班号", 180, "c"), ("座位等级", 180, "c"),
            ("日期", 230, "c"), ("时间", 140, "c")]
    rows = [[f["from_city"], f["to_city"], f["carrier"], f["flight_no"], f["seat_class"],
             f["depart_date"].isoformat(), f["depart_time"]]]
    c.table(60, 210, cols, rows, row_h=56, size=24, color=green,
            prefix="segment", keys=["from_city", "to_city", "carrier", "flight_no", "seat_class", "depart_date",
                                    "depart_time"])
    for name in ("seat_class", "depart_date", "flight_no", "from_city", "to_city"):
        c.fields[name] = c.fields.pop(f"segment.0.{name}")
    y = 380
    c.kv(60, y, "票价", f"{f['fare']:.2f}", 26, "fare")
    c.kv(380, y, "燃油附加费", f"{f['fuel']:.2f}", 26, "fuel")
    c.kv(760, y, "民航发展基金", f"{f['fund']:.2f}", 26, "fund")
    c.kv(1160, y, "合计", f"¥{f['total']:.2f}", 30, "total", f"{f['total']:.2f}")
    c.kv(60, 470, "电子客票号码", f["eticket_no"], 24, "eticket_no")
    c.hline(60, 1540, 540, green, 2)
    c.kv(60, 580, "购买方名称", f["buyer_name"], 24, "buyer_name")
    c.kv(60, 630, "统一社会信用代码", f["buyer_tax_id"], 24, "buyer_tax_id")
    c.watermark()
    return c.result()


def render_hotel_folio(f, seed):
    W, H = 1240, 1500
    c = Canvas(W, H, (255, 255, 255), seed)
    c.text((W // 2, 70), f["hotel_name"], 44, "serif_b", anchor="ma", field="hotel_name")
    c.text((W // 2, 140), "宾客账单  GUEST FOLIO", 28, fill=LABEL, anchor="ma")
    c.kv(90, 230, "客人姓名", f["guest_name"], 28, "guest_name")
    c.kv(700, 230, "房号", f["room_no"], 28, "room_no")
    c.kv(90, 290, "入住日期", f["checkin"].isoformat(), 28, "checkin")
    c.kv(700, 290, "离店日期", f["checkout"].isoformat(), 28, "checkout")
    c.kv(90, 350, "房价（元/晚）", f"{f['rate']:.2f}", 28, "rate", f"{f['rate']:.2f}")
    c.kv(700, 350, "间夜数", str(f["nights"]), 28, "nights")
    rows = [[(f["checkin"] + dt.timedelta(days=i)).isoformat(), "房费", f"{f['rate']:.2f}"] for i in range(f["nights"])]
    y = c.table(90, 440, [("日期", 360, "c"), ("摘要", 360, "c"), ("金额", 340, "r")], rows, row_h=52, size=26,
                color=(80, 80, 80), prefix="nights", keys=[None, None, None])
    c.kv(700, y + 30, "合计", f"¥{f['total']:.2f}", 32, "total", f"{f['total']:.2f}")
    c.kv(90, H - 150, "地址", f["address"], 22, "address")
    c.text((90, H - 100), "感谢您的光临，期待再次为您服务。", 22, fill=LABEL)
    c.watermark("仿真样例")
    return c.result()


def _form_title(c, title, W):
    c.text((W // 2, 70), title, 46, "serif_b", anchor="ma")
    c.text((W // 2, 140), "澜川数智集团有限公司", 26, fill=LABEL, anchor="ma")


def _kv_table(c, x, y, rows, label_w=260, val_w=760, row_h=70, size=26):
    """rows: [(标签, 值, 字段名, 规范值)]"""
    c.rect(x, y, x + label_w + val_w, y + row_h * len(rows), INK)
    c.vline(x + label_w, y, y + row_h * len(rows), INK)
    for i, (label, val, key, value) in enumerate(rows):
        ry = y + row_h * i
        if i:
            c.hline(x, x + label_w + val_w, ry, INK)
        c.text((x + label_w // 2, ry + row_h // 2), label, size, fill=LABEL, anchor="mm")
        c.text((x + label_w + 20, ry + row_h // 2), val, size, anchor="lm", field=key, value=value)
    return y + row_h * len(rows)


def render_approval_form(f, seed):
    W, H = 1240, 1400
    c = Canvas(W, H, (255, 255, 255), seed)
    t = f["form_type"]
    _form_title(c, t, W)
    if t == "出差审批单":
        rows = [("申请人", f["applicant"], "applicant", None), ("所属部门", f["dept"], "dept", None),
                ("出差地点", f["destination"], "destination", None),
                ("出差起始日期", f["start"].isoformat(), "start", None), ("出差结束日期", f["end"].isoformat(), "end", None),
                ("出差天数", f"{f['days']}天", "days", str(f["days"])), ("出差事由", f["purpose"], "purpose", None),
                ("预计费用", f"{f['estimate']:.0f}元", "estimate", f"{f['estimate']:.2f}")]
    elif t == "业务招待审批单":
        rows = [("申请人", f["applicant"], "applicant", None), ("所属部门", f["dept"], "dept", None),
                ("招待对象", f["guest_org"], "guest_org", None), ("招待日期", f["date"].isoformat(), "date", None),
                ("来客人数", f"{f['guests']}人", "guests", str(f["guests"])),
                ("陪同人数", f"{f['accompany']}人", "accompany", str(f["accompany"])),
                ("合计人数", f"{f['people']}人", "people", str(f["people"])),
                ("预计金额", f"{f['estimate']:.0f}元", "estimate", f"{f['estimate']:.2f}"),
                ("招待事由", f["purpose"], "purpose", None)]
    else:
        rows = [("申请人", f["applicant"], "applicant", None), ("所属部门", f["dept"], "dept", None),
                ("出差地点", f["destination"], "destination", None),
                ("入住日期", f"{f['start'].isoformat()} 至 {f['end'].isoformat()}", "stay", None),
                ("申请房价", f"{f['rate']:.0f}元/晚", "rate", f"{f['rate']:.2f}"), ("超标原因", f["reason"], "reason", None)]
    y = _kv_table(c, 110, 220, rows)
    c.rect(110, y, 1130, y + 300, INK)
    c.text((130, y + 20), "审批意见：", 26, fill=LABEL)
    c.text((300, y + 70), f["opinion"], 32, field="opinion")
    c.text((640, y + 160), "审批人：", 26, fill=LABEL)
    c.signature(760, y + 135, f["approver"], field="approver")
    bb = c.text((640, y + 230), f["approver_title"], 24)
    c.text((bb[2] + 30, y + 230), cn_date(f["approve_date"]), 24, field="approve_date",
           value=f["approve_date"].isoformat())
    c.watermark("仿真样例")
    return c.result()


def render_contract(f, seed):
    W, H = 1240, 1754
    c = Canvas(W, H, (255, 255, 255), seed)
    c.text((W // 2, 70), "采 购 合 同", 52, "serif_b", anchor="ma", field="title", value=f["title"])
    c.text((W // 2, 150), f["title"], 26, fill=LABEL, anchor="ma")
    c.kv(760, 200, "合同编号", f["contract_no"], 22, "contract_no")
    c.kv(90, 250, "甲方（采购方）", f["party_a"], 26, "party_a")
    c.kv(90, 300, "乙方（供应商）", f["party_b"], 26, "party_b")
    c.text((90, 370), "一、采购标的", 28, "sans_b")
    rows = [[str(i + 1), it["name"], it["spec"], it["unit"], str(it["qty"]), money(it["price"]), money(it["amount"])]
            for i, it in enumerate(f["items"])]
    y = c.table(90, 420, [("序号", 80, "c"), ("名称", 250, "l"), ("规格型号", 160, "c"), ("单位", 80, "c"),
                          ("数量", 90, "r"), ("单价（元）", 190, "r"), ("金额（元）", 210, "r")], rows,
                row_h=52, size=22, color=INK, keys=[None, "name", "spec", None, "qty", "price", "amount"])
    bb = c.text((90, y + 20), f"合同总金额：人民币{yuan_upper(f['total'])}（", 24)
    bb = c.text((bb[2], y + 20), f"¥{money(f['total'])}", 24, field="total", value=f"{f['total']:.2f}")
    c.text((bb[2], y + 20), "），含税。", 24)
    y += 90
    c.text((90, y), "二、付款方式", 28, "sans_b")
    y += 50
    cond_text = {"signing": "合同签订后15个工作日内", "acceptance": "货物验收合格后15个工作日内",
                 "warranty": "验收合格满12个月质保期届满后15个工作日内"}
    for i, t in enumerate(f["terms"]):
        s = f"{i + 1}. {cond_text[t['condition']]}，甲方支付合同总额的{int(round(t['ratio'] * 100))}%作为{t['stage']}；"
        c.text((120, y), s, 24, field=f"terms.{i}", value=f"{t['stage']}:{t['ratio']}:{t['condition']}")
        y += 44
    y += 20
    c.text((90, y), "三、交付与验收", 28, "sans_b")
    y = c.wrap(120, y + 50, "乙方应在合同签订后30日内完成交付。甲方收货后组织验收，验收合格后签署验收单。"
                             "验收单所列数量与本合同不一致的，乙方应补足或按实际数量结算。", 1000, 24)
    c.text((90, y + 20), "四、质量保证", 28, "sans_b")
    y = c.wrap(120, y + 70, "乙方保证所供货物为全新原厂正品，质保期为验收合格之日起12个月。", 1000, 24)
    sy = max(y + 80, 1350)
    c.text((110, sy), "甲方（盖章）：", 26, fill=LABEL)
    c.text((110, sy + 50), f["party_a"], 24)
    c.text((660, sy), "乙方（盖章）：", 26, fill=LABEL)
    c.text((660, sy + 50), f["party_b"], 24)
    c.kv(110, sy + 200, "签订日期", cn_date(f["signed_date"]), 24, "signed_date", f["signed_date"].isoformat())
    if f["stamp_a"]:
        c.stamp(330, sy + 70, f["party_a"], "合同专用章", field="stamp_a")
    if f["stamp_b"]:
        c.stamp(880, sy + 70, f["party_b"], "合同专用章", field="stamp_b")
    c.watermark("仿真样例")
    return c.result()


def render_acceptance_form(f, seed):
    W, H = 1240, 1300
    c = Canvas(W, H, (255, 255, 255), seed)
    _form_title(c, "采购验收单", W)
    c.kv(90, 210, "合同编号", f["contract_no"], 24, "contract_no")
    c.kv(90, 260, "供应商", f["supplier_name"], 24, "supplier_name")
    c.kv(90, 310, "使用部门", f["dept"], 24, "dept")
    c.kv(700, 310, "验收日期", f["accept_date"].isoformat(), 24, "accept_date")
    rows = [[it["name"], it["spec"], it["unit"], str(it["contract_qty"]), str(it["accepted_qty"]), "合格"]
            for it in f["items"]]
    y = c.table(90, 380, [("名称", 280, "l"), ("规格型号", 180, "c"), ("单位", 90, "c"), ("合同数量", 140, "r"),
                          ("实收数量", 140, "r"), ("验收情况", 230, "c")], rows, row_h=56, size=24, color=INK,
                keys=["name", "spec", None, "contract_qty", "accepted_qty", None])
    c.kv(90, y + 40, "验收结论", f["conclusion"], 28, "conclusion")
    c.text((90, y + 150), "验收人：", 26, fill=LABEL)
    c.signature(210, y + 125, f["inspector"], field="inspector")
    c.text((640, y + 150), "部门负责人：", 26, fill=LABEL)
    c.signature(800, y + 125, f["head"], field="head")
    c.watermark("仿真样例")
    return c.result()


def render_meeting_notice(f, seed):
    W, H = 1240, 1200
    c = Canvas(W, H, (255, 255, 255), seed)
    c.text((W // 2, 80), f"关于召开{f['title']}的通知", 40, "serif_b", anchor="ma", field="title", value=f["title"])
    body = (f"各相关部门：\n为做好相关工作，经研究，定于{cn_date(f['date'])}在{f['venue']}召开{f['title']}，"
            f"参会人员共{f['participants']}人。请各部门按时参会，会议期间不得无故缺席。")
    y = 220
    for para in body.split("\n"):
        y = c.wrap(110, y, para, 1020, 28, 16) + 10
    c.text((110, y + 40), f"会议时间：{cn_date(f['date'])}", 28, field="date", value=f["date"].isoformat())
    c.text((110, y + 100), f"会议地点：{f['venue']}", 28, field="venue", value=f["venue"])
    c.text((110, y + 160), f"参会人数：{f['participants']}人", 28, field="participants", value=str(f["participants"]))
    c.text((760, y + 300), f["dept"], 28, field="dept")
    c.text((760, y + 360), cn_date(f["issue_date"]), 28, field="issue_date", value=f["issue_date"].isoformat())
    c.stamp(860, y + 320, "澜川数智集团有限公司", f["dept"], r=85)
    c.watermark("仿真样例")
    return c.result()


def render_sign_in_sheet(f, seed):
    W, H = 1240, 1600
    c = Canvas(W, H, (255, 255, 255), seed)
    c.text((W // 2, 70), f"{f['title']}签到表", 40, "serif_b", anchor="ma", field="title", value=f["title"])
    c.kv(90, 160, "日期", f["date"].isoformat(), 26, "date")
    c.kv(500, 160, "地点", f["venue"], 26, "venue")
    rows = [[str(i + 1), "", ""] for i in range(len(f["names"]))]
    y0 = 230
    c.table(90, y0, [("序号", 120, "c"), ("姓名", 420, "c"), ("签名", 520, "c")], rows, row_h=60, size=24, color=INK,
            keys=[None, None, None])
    for i, name in enumerate(f["names"]):
        ry = y0 + 60 * (i + 1)
        c.text((90 + 120 + 210, ry + 30), name, 24, anchor="mm")
        c.signature(90 + 540 + 150, ry + 2, name, size=34)
    c.kv(90, y0 + 60 * (len(f["names"]) + 1) + 30, "实到人数", f"{f['total']}人", 26, "total", str(f["total"]))
    c.watermark("仿真样例")
    return c.result()


def render_purchase_list(f, seed):
    W, H = 1240, 1300
    c = Canvas(W, H, (255, 255, 255), seed)
    _form_title(c, "办公用品采购明细清单", W)
    c.kv(90, 210, "申请人", f["applicant"], 24, "applicant")
    c.kv(500, 210, "部门", f["dept"], 24, "dept")
    c.kv(860, 210, "日期", f["date"].isoformat(), 24, "date")
    rows = [[it["name"], it["spec"], it["unit"], str(it["qty"]), f"{it['amount']:.2f}"] for it in f["items"]]
    y = c.table(90, 280, [("品名", 320, "l"), ("规格", 220, "c"), ("单位", 100, "c"), ("数量", 120, "r"),
                          ("金额（元）", 300, "r")], rows, row_h=54, size=24, color=INK,
                keys=["name", "spec", None, "qty", "amount"])
    c.kv(700, y + 30, "合计", f"¥{f['total']:.2f}", 28, "total", f"{f['total']:.2f}")
    c.text((90, y + 140), "部门负责人：", 26, fill=LABEL)
    c.signature(250, y + 115, f["approver"], field="approver")
    c.watermark("仿真样例")
    return c.result()


def render_explanation_note(f, seed):
    W, H = 1240, 1000
    c = Canvas(W, H, (255, 255, 255), seed)
    c.text((W // 2, 80), "情 况 说 明", 44, "serif_b", anchor="ma")
    y = c.wrap(110, 220, f["text"], 1020, 28, 18, field="text")
    c.text((700, y + 120), "说明人：", 26, fill=LABEL)
    c.signature(820, y + 95, f["author"], field="author")
    c.text((700, y + 200), f"{f['dept']}    {cn_date(f['date'])}", 26, field="date", value=f["date"].isoformat())
    c.watermark("仿真样例")
    return c.result()


RENDERERS = {
    "vat_invoice": render_vat_invoice, "train_ticket": render_train_ticket,
    "flight_itinerary": render_flight_itinerary, "hotel_folio": render_hotel_folio,
    "approval_form": render_approval_form, "contract": render_contract, "acceptance_form": render_acceptance_form,
    "meeting_notice": render_meeting_notice, "sign_in_sheet": render_sign_in_sheet,
    "purchase_list": render_purchase_list, "explanation_note": render_explanation_note,
}


def render(att: dict, seed: int):
    return RENDERERS[att["kind"]](att["fields"], seed)
