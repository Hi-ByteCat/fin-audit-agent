"""生成单据的结构化真值。

流程：先生成一张完全合规的单据 → 按目标违规类型逐个"注入"问题 → 用 oracle 复核，
只有 oracle 判出的违规集合恰好等于目标集合时才采用，否则重新生成。这样标签和单据内容一定一致。
"""
from __future__ import annotations

import copy
import datetime as dt
import random
from collections import defaultdict

from . import oracle
from .catalog import (AIRLINES, AREAS, CITIES, CLIENT_ORGS, HOTEL_BRANDS, MEETING_TOPICS, OFFICE_ITEMS,
                      PAYMENT_TERMS, PROCUREMENT_ITEMS, ROADS, SHOP_CORES, SUPPLIER_CORES,
                      SUPPLIER_INDUSTRIES, SUPPLIER_REGIONS, TIGHT_BUDGETS, TRAVEL_PURPOSES, km,
                      nearest_city)
from .world import Employee, World

DAY = dt.timedelta(days=1)
INVOICE_KINDS = oracle.INVOICE_KINDS


def r2(x: float) -> float:
    return round(x + 1e-9, 2)


def round_to(x: float, step: float) -> float:
    return max(step, round(x / step) * step)


def shift_dates(obj, delta: dt.timedelta, skip=("submit_date",)):
    """把结构里所有日期整体平移。"""
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in skip:
                continue
            if isinstance(v, dt.date):
                obj[k] = v + delta
            else:
                shift_dates(v, delta, skip)
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            if isinstance(v, dt.date):
                obj[i] = v + delta
            else:
                shift_dates(v, delta, skip)


SUBJECT = {"travel": "差旅费", "office": "办公费", "entertain": "业务招待费", "meeting": "会议费",
           "telecom": "通讯费", "taxi": "交通费", "payment": "采购支出"}
CTYPE = {"travel": "travel", "payment": "procurement"}

# 每类单据可注入的成文违规（数字是抽样权重）和隐藏规则
WRITTEN_CODES = {
    "travel": {"T_HOTEL_OVER": 2, "T_TRANSPORT_CLASS": 2, "T_DATE_OUT": 2, "T_NAME_MISMATCH": 2,
               "T_MISSING_FOLIO": 2, "T_MISSING_APPROVAL": 2, "T_ALLOWANCE_DAYS": 2, "C_TITLE_WRONG": 1,
               "C_INVOICE_INVALID": 1, "C_AMOUNT_MISMATCH": 1, "C_OVERDUE": 1, "C_BUDGET": 1},
    "office": {"C_DUPLICATE": 2, "C_TITLE_WRONG": 2, "C_INVOICE_INVALID": 2, "C_AMOUNT_MISMATCH": 2,
               "C_OVERDUE": 1, "C_BUDGET": 1},
    "entertain": {"E_ENTERTAIN_NO_APPROVAL": 3, "E_ENTERTAIN_OVER": 3, "C_TITLE_WRONG": 1,
                  "C_INVOICE_INVALID": 1, "C_AMOUNT_MISMATCH": 1, "C_OVERDUE": 1, "C_BUDGET": 1},
    "meeting": {"E_MEETING_NO_NOTICE": 3, "C_TITLE_WRONG": 1, "C_INVOICE_INVALID": 1, "C_AMOUNT_MISMATCH": 1,
                "C_BUDGET": 2},
    "telecom": {"E_TELECOM_OVER": 3, "C_DUPLICATE": 3, "C_TITLE_WRONG": 1, "C_INVOICE_INVALID": 1},
    "taxi": {"C_DUPLICATE": 3, "C_TITLE_WRONG": 1, "C_INVOICE_INVALID": 2, "C_AMOUNT_MISMATCH": 2, "C_OVERDUE": 1},
    "payment": {"P_SUPPLIER_MISMATCH": 2, "P_AMOUNT_MISMATCH": 2, "P_QTY_MISMATCH": 2, "P_CONTRACT_UNSTAMPED": 4,
                "P_NO_ACCEPTANCE": 3, "P_OVERPAY": 2, "P_STAGE_NOT_DUE": 3, "C_TITLE_WRONG": 1,
                "C_INVOICE_INVALID": 1, "C_AMOUNT_MISMATCH": 1},
}
HIDDEN_CODES = {"travel": "H6_HOTEL_CITY", "office": "H2_OFFICE_LIST", "entertain": "H4_WEEKEND_ENTERTAIN",
                "meeting": "H1_MEETING_SIGNIN", "taxi": "H3_TAXI_SEQUENCE", "payment": "H5_INVOICE_BEFORE_CONTRACT"}


class ClaimGen:
    def __init__(self, world: World, rng: random.Random):
        self.w, self.r = world, rng
        self._inv = 3_000_000_000
        self._att = 0
        self._contract = 0
        self._sellers: dict[str, dict] = {}
        self.history_pool: dict[tuple, list] = defaultdict(list)  # (员工号, 子类) -> 历史发票附件

    # ── 基础构件 ──────────────────────────────────────────────────────────────
    def invoice_nos(self, d: dt.date, n: int = 1) -> list[str]:
        self._inv += self.r.randint(20_000, 900_000)
        base = self._inv
        self._inv += n
        return [f"YP{d:%y}{base + i:016d}" for i in range(n)]

    def att(self, kind: str, fields: dict, **opts) -> dict:
        self._att += 1
        paper = kind not in INVOICE_KINDS
        capture = self.r.choices(["clean", "photo_mild", "photo_hard"],
                                 [0.3, 0.45, 0.25] if paper else [0.55, 0.3, 0.15])[0]
        return dict(att_no=f"ATT{self._att:06d}", kind=kind, fields=fields, capture=capture, **opts)

    def tax_id(self) -> str:
        chars = "0123456789ABCDEFGHJKLMNPQRTUWXY"
        return f"9199{self.r.randint(1000, 9999)}" + "".join(self.r.choice(chars) for _ in range(10))

    def seller(self, city: str, name: str) -> dict:
        """同名单位始终使用同一个税号和地址。"""
        if name not in self._sellers:
            area = self.r.choice(AREAS)
            area = area if area.endswith("区") else area + "区"
            addr = f"{city}市{area}{self.r.choice(ROADS)}路{self.r.randint(1, 399)}号"
            self._sellers[name] = dict(name=name, tax_id=self.tax_id(), address=addr)
        return dict(self._sellers[name])

    def person_name(self, exclude: set) -> str:
        from .catalog import GIVEN, SURNAMES
        while True:
            n = self.r.choice(SURNAMES) + self.r.choice(GIVEN) + (self.r.choice(GIVEN) if self.r.random() < 0.6 else "")
            if n not in exclude and self.w.emp_by_name(n) is None:
                return n

    def vat_invoice(self, c: dict, issue: dt.date, seller: dict, items: list, rate: float, category: str,
                    special: bool = False, number: str | None = None) -> dict:
        rows = []
        for name, spec, unit, qty, total in items:
            amount = r2(total / (1 + rate))
            rows.append(dict(name=name, spec=spec, unit=unit, qty=qty,
                             price=r2(amount / qty) if qty else None, amount=amount, tax_rate=rate,
                             tax=r2(total - amount)))
        f = dict(invoice_type="电子发票（增值税专用发票）" if special else "电子发票（普通发票）",
                 invoice_no=number or self.invoice_nos(issue)[0], issue_date=issue,
                 buyer_name=self.w.company["name"], buyer_tax_id=self.w.company["tax_id"],
                 seller_name=seller["name"], seller_tax_id=seller["tax_id"], seller_address=seller["address"],
                 items=rows, total=r2(sum(x["amount"] + x["tax"] for x in rows)), remark="",
                 drawer=self.person_name(set()), category=category)
        a = self.att("vat_invoice", f)
        self.register(c, f)
        c["attachments"].append(a)
        return a

    def register(self, c: dict, f: dict):
        c["registry"][f["invoice_no"]] = dict(invoice_no=f["invoice_no"], issue_date=f["issue_date"],
                                              seller_name=f.get("seller_name"), seller_tax_id=f.get("seller_tax_id"),
                                              buyer_name=f["buyer_name"], buyer_tax_id=f["buyer_tax_id"],
                                              total=f["total"], status="正常")

    def set_invoice_total(self, c: dict, a: dict, total: float, *, registry=True, lines=True):
        f = a["fields"]
        total = r2(total)
        if a["kind"] == "vat_invoice":
            old = sum(x["amount"] + x["tax"] for x in f["items"])
            remaining = total
            for i, x in enumerate(f["items"]):
                part = remaining if i == len(f["items"]) - 1 else r2(total * (x["amount"] + x["tax"]) / old)
                remaining = r2(remaining - part)
                x["amount"] = r2(part / (1 + x["tax_rate"]))
                x["tax"] = r2(part - x["amount"])
                if x["qty"]:
                    x["price"] = r2(x["amount"] / x["qty"])
        elif a["kind"] == "train_ticket":
            f["fare"] = total
        elif a["kind"] == "flight_itinerary":
            f["fare"] = r2(total - f["fuel"] - f["fund"])
        f["total"] = total
        if registry and f["invoice_no"] in c["registry"]:
            c["registry"][f["invoice_no"]]["total"] = total
        if lines:
            for line in c["lines"]:
                if line.get("att_no") == a["att_no"]:
                    line["amount"] = total
            self.finalize(c)

    def line(self, c, category, description, amount, date=None, att=None, days=None):
        c["lines"].append(dict(category=category, description=description, amount=r2(amount), date=date,
                               att_no=att["att_no"] if att else None, days=days))

    @staticmethod
    def finalize(c):
        c["total"] = r2(sum(l["amount"] for l in c["lines"]))

    def new_claim(self, subtype: str, emp: Employee, submit: dt.date, title: str) -> dict:
        return dict(claim_no=None, claim_type=CTYPE.get(subtype, "expense"), subtype=subtype,
                    employee_no=emp.emp_no, cost_center=emp.cost_center, budget_subject=SUBJECT[subtype],
                    title=title, submit_date=submit, total=0.0, trip=None, lines=[], attachments=[],
                    registry={}, contract=None, stage=None, prior_payments=[], tricky=[])

    def find(self, c, kind, pred=lambda a: True):
        return [a for a in c["attachments"] if a["kind"] == kind and pred(a)]

    def remove(self, c, a):
        c["attachments"].remove(a)

    def invoices(self, c):
        return [a for a in c["attachments"] if a["kind"] in INVOICE_KINDS]

    # ── 差旅报销 ──────────────────────────────────────────────────────────────
    def ticket(self, c, emp: Employee, a: str, b: str, d: dt.date, seat: str | None = None) -> dict:
        r = self.r
        dist = km(a, b)
        p_flight = 0.1 if dist < 700 else 0.5 if dist < 1200 else 0.85
        flight = CITIES[a][3] and CITIES[b][3] and r.random() < p_flight
        std = self.w.std
        if flight:
            allowed = std["flight_cabins"][emp.grade]
            cabin = seat or (allowed[-1] if len(allowed) > 1 and r.random() < 0.5 else allowed[0])
            fare = self.flight_fare(dist, cabin)
            airline, code = r.choice(AIRLINES)
            fuel, fund = float(r.choice([0, 30, 60, 120])), 50.0
            f = dict(invoice_no=self.invoice_nos(d)[0], issue_date=d, passenger_name=emp.name,
                     passenger_id=self.masked_id(), from_city=a, to_city=b, carrier=airline,
                     flight_no=f"{code}{r.randint(1000, 9899)}", seat_class=cabin, depart_date=d,
                     depart_time=f"{r.randint(7, 21):02d}:{r.choice(['00', '15', '30', '45', '05', '50'])}",
                     fare=fare, fuel=fuel, fund=fund, total=r2(fare + fuel + fund),
                     eticket_no=f"{r.randint(100, 999)}-{r.randint(10**9, 10**10 - 1)}",
                     buyer_name=self.w.company["name"], buyer_tax_id=self.w.company["tax_id"])
            att = self.att("flight_itinerary", f)
        else:
            allowed = std["train_seats"][emp.grade]
            cls = seat or (allowed[-1] if len(allowed) > 1 and r.random() < 0.5 else allowed[0])
            fare = self.train_fare(dist, cls)
            f = dict(invoice_no=self.invoice_nos(d)[0], issue_date=d, from_station=CITIES[a][2],
                     to_station=CITIES[b][2], from_city=a, to_city=b,
                     train_no=f"G{r.randint(1, 1999)}", depart_date=d,
                     depart_time=f"{r.randint(6, 20):02d}:{r.choice(['00', '08', '16', '25', '33', '41', '52'])}",
                     seat_class=cls, car_seat=f"{r.randint(1, 16):02d}车{r.randint(1, 18):02d}{r.choice('ABCDF')}号",
                     fare=fare, total=fare, passenger_name=emp.name, passenger_id=self.masked_id(),
                     eticket_no=f"{r.randint(10**15, 10**16 - 1)}{r.randint(1000, 9999)}",
                     buyer_name=self.w.company["name"], buyer_tax_id=self.w.company["tax_id"])
            att = self.att("train_ticket", f)
        self.register(c, att["fields"])
        c["attachments"].append(att)
        return att

    def masked_id(self) -> str:
        return f"{self.r.randint(110000, 659000)}********{self.r.randint(1000, 9999)}"

    @staticmethod
    def train_fare(dist: float, cls: str) -> float:
        per = {"二等座": 0.46, "一等座": 0.74, "商务座": 1.46}[cls]
        return round_to(dist * 1.15 * per, 0.5)

    def flight_fare(self, dist: float, cabin: str) -> float:
        full = max(700.0, dist * 1.05)
        mult = {"经济舱": self.r.uniform(0.45, 0.95), "公务舱": 1.6, "头等舱": 2.5}[cabin]
        return round_to(full * mult, 10)

    def travel(self, emp: Employee, submit: dt.date) -> dict:
        r, std = self.r, self.w.std
        dest = r.choice([x for x in CITIES if x != emp.base_city])
        nights = r.choice([1, 1, 2, 2, 2, 3, 3, 4, 5])
        end = submit - DAY * r.randint(2, 30)
        start = end - DAY * nights
        approver = self.w.dept_head(emp.dept) if emp.grade < 4 else r.choice(
            [e for e in self.w.executives() if e.emp_no != emp.emp_no])
        purpose = r.choice(TRAVEL_PURPOSES)
        c = self.new_claim("travel", emp, submit, f"{dest}出差（{purpose}）")
        c["trip"] = dict(destination=dest, start=start, end=end, purpose=purpose)
        estimate = round_to(km(emp.base_city, dest) * 1.2 + nights * 500 + 300, 100)
        c["attachments"].append(self.att("approval_form", dict(
            form_type="出差审批单", applicant=emp.name, dept=emp.dept, destination=dest, start=start, end=end,
            days=nights + 1, purpose=purpose, estimate=estimate, approver=approver.name,
            approver_title=approver.title, approve_date=start - DAY * r.randint(1, 6),
            opinion=r.choice(["同意", "同意出差", "同意，注意控制费用"]))))
        for a, b, d in [(emp.base_city, dest, start), (dest, emp.base_city, end)]:
            t = self.ticket(c, emp, a, b, d)
            self.line(c, "交通费", f"{a}—{b}", t["fields"]["total"], d, t)
        limit = std["hotel_limit"][emp.grade][self.w.tier(dest)]
        rate = round_to(limit * r.uniform(0.55, 0.97), 10)
        hotel = self.seller(dest, f"{dest}{r.choice(AREAS)}{r.choice(HOTEL_BRANDS)}")
        inv = self.vat_invoice(c, end, hotel, [("*住宿服务*住宿费", "", "天", nights, rate * nights)], 0.06, "hotel")
        c["attachments"].append(self.att("hotel_folio", dict(
            hotel_name=hotel["name"], address=hotel["address"], guest_name=emp.name,
            room_no=f"{r.randint(3, 22)}{r.randint(1, 40):02d}", checkin=start, checkout=end, nights=nights,
            rate=rate, total=r2(rate * nights))))
        self.line(c, "住宿费", f"{hotel['name']} {nights}晚", inv["fields"]["total"], end, inv)
        for _ in range(r.choice([0, 0, 1, 1, 2, 3])):
            d = start + DAY * r.randint(0, nights)
            taxi = self.seller(dest, f"{dest}{r.choice(SHOP_CORES)}出租汽车有限公司")
            amt = round_to(r.uniform(16, 90), 0.1)
            t = self.vat_invoice(c, d, taxi, [("*运输服务*客运服务费", "", "次", 1, amt)], 0.03, "taxi")
            self.line(c, "市内交通费", f"{dest}市内交通", t["fields"]["total"], d, t)
        days = nights + 1
        self.line(c, "伙食补助", f"{days}天×{std['meal_allowance_per_day']}元", days * std["meal_allowance_per_day"],
                  None, None, days)
        self.finalize(c)
        return c

    def hotel_parts(self, c):
        inv = self.find(c, "vat_invoice", lambda a: a["fields"]["category"] == "hotel")[0]
        folio = (self.find(c, "hotel_folio") or [None])[0]
        return inv, folio

    def set_hotel_rate(self, c, rate):
        inv, folio = self.hotel_parts(c)
        nights = inv["fields"]["items"][0]["qty"]
        inv["fields"]["items"][0]["qty"] = nights
        self.set_invoice_total(c, inv, rate * nights)
        if folio:
            folio["fields"]["rate"] = rate
            folio["fields"]["total"] = r2(rate * nights)

    def special_approval(self, c, emp, approver):
        inv, folio = self.hotel_parts(c)
        rate = folio["fields"]["rate"] if folio else inv["fields"]["total"] / inv["fields"]["items"][0]["qty"]
        t = c["trip"]
        c["attachments"].append(self.att("approval_form", dict(
            form_type="超标准住宿特批单", applicant=emp.name, dept=emp.dept, destination=t["destination"],
            start=t["start"], end=t["end"], rate=rate,
            reason=self.r.choice(["会议主办方指定酒店，周边无标准内房源", "展会期间标准内酒店已满房",
                                  "客户现场附近仅此一家酒店"]),
            approver=approver.name, approver_title=approver.title, approve_date=t["start"] - DAY,
            opinion="同意")))

    # ── 日常费用报销 ──────────────────────────────────────────────────────────
    def office(self, emp, submit, big=False):
        r = self.r
        c = self.new_claim("office", emp, submit, "办公用品采购报销")
        shop = self.seller(emp.base_city, f"{emp.base_city}{r.choice(SHOP_CORES)}办公用品有限公司")
        for k in range(r.choice([1, 1, 2])):
            for _ in range(30):
                items = []
                for name, spec, unit, (lo, hi) in r.sample(OFFICE_ITEMS, r.randint(1, 3)):
                    qty = r.randint(1, 6)
                    items.append((f"*办公用品*{name}", spec, unit, qty, round_to(r.uniform(lo, hi), 1) * qty))
                total = sum(x[4] for x in items)
                if (big and k == 0) == (total >= 2000) and total >= 150:
                    break
            d = submit - DAY * r.randint(3, 40)
            inv = self.vat_invoice(c, d, shop, items, 0.13, "office")
            self.line(c, "办公费", "办公用品", inv["fields"]["total"], d, inv)
        if big:
            self.purchase_list(c, emp)
            c["tricky"].append("大额办公用品已附明细清单")
        self.finalize(c)
        return c

    def purchase_list(self, c, emp):
        invs = self.find(c, "vat_invoice")
        items = [dict(name=x["name"].split("*")[-1], spec=x["spec"], unit=x["unit"], qty=x["qty"],
                      amount=r2(x["amount"] + x["tax"])) for a in invs for x in a["fields"]["items"]]
        head = self.w.dept_head(emp.dept) if emp.grade < 4 else self.w.executives()[0]
        c["attachments"].append(self.att("purchase_list", dict(
            applicant=emp.name, dept=emp.dept, date=min(a["fields"]["issue_date"] for a in invs) - DAY,
            items=items, total=r2(sum(i["amount"] for i in items)), approver=head.name)))

    def entertain(self, emp, submit, weekend_ok=False):
        r, std = self.r, self.w.std
        guests, accompany = r.randint(1, 6), r.randint(1, 3)
        people = guests + accompany
        org = r.choice(CLIENT_ORGS)
        c = self.new_claim("entertain", emp, submit, f"接待{org}")
        d = submit - DAY * r.randint(3, 30)
        want_weekend = weekend_ok
        while (d.weekday() >= 5) != want_weekend:
            d -= DAY
        total = round_to(people * r.uniform(150, 0.97 * std["entertain_per_person"]), 1)
        rest = self.seller(emp.base_city, f"{emp.base_city}{r.choice(SHOP_CORES)}餐饮管理有限公司")
        inv = self.vat_invoice(c, d, rest, [("*餐饮服务*餐饮费", "", "次", 1, total)], 0.06, "meal")
        self.line(c, "业务招待费", f"接待{org}", inv["fields"]["total"], d, inv)
        head = self.w.dept_head(emp.dept) if emp.grade < 4 else r.choice(self.w.executives())
        c["attachments"].append(self.att("approval_form", dict(
            form_type="业务招待审批单", applicant=emp.name, dept=emp.dept, guest_org=org, date=d,
            guests=guests, accompany=accompany, people=people,
            estimate=round_to(people * std["entertain_per_person"], 100),
            purpose=r.choice(["项目合作洽谈", "年度合作回访", "需求沟通", "签约答谢"]),
            approver=head.name, approver_title=head.title, approve_date=d - DAY * r.randint(1, 5), opinion="同意")))
        if weekend_ok:
            self.explanation(c, emp, f"{org}一行于{d:%m月%d日}（周末）来访，因对方行程安排在周末，故当日安排工作餐。")
            c["tricky"].append("周末招待已附情况说明")
        self.finalize(c)
        return c

    def explanation(self, c, emp, text):
        c["attachments"].append(self.att("explanation_note", dict(author=emp.name, dept=emp.dept, text=text,
                                                                  date=c["submit_date"] - DAY)))

    def meeting(self, emp, submit):
        r = self.r
        topic = r.choice(MEETING_TOPICS)
        c = self.new_claim("meeting", emp, submit, topic)
        d = submit - DAY * r.randint(5, 40)
        while d.weekday() >= 5:
            d -= DAY
        n = r.randint(12, 60)
        venue = self.seller(emp.base_city, f"{emp.base_city}{r.choice(AREAS)}国际会议中心有限公司")
        total = round_to(n * r.uniform(80, 260), 10)
        inv = self.vat_invoice(c, d, venue, [("*会议服务*会议服务费", "", "项", 1, total)], 0.06, "meeting")
        self.line(c, "会议费", topic, inv["fields"]["total"], d, inv)
        c["attachments"].append(self.att("meeting_notice", dict(
            title=topic, dept=emp.dept, date=d, venue=venue["name"].replace("有限公司", ""), participants=n,
            issue_date=d - DAY * r.randint(3, 10))))
        attendees = [e.name for e in r.sample(self.w.employees, min(n, 18))]
        c["attachments"].append(self.att("sign_in_sheet", dict(title=topic, date=d, venue=venue["name"].replace("有限公司", ""),
                                                               names=attendees, total=n)))
        self.finalize(c)
        return c

    def telecom(self, emp, submit, month: dt.date | None = None):
        r, std = self.r, self.w.std
        month = month or (submit.replace(day=1) - DAY).replace(day=1)
        c = self.new_claim("telecom", emp, submit, f"{month:%Y年%m月}通讯费")
        limit = std["telecom_monthly_limit"][emp.grade]
        total = round_to(limit * r.uniform(0.45, 0.95), 0.01)
        carrier = self.seller(emp.base_city, f"{emp.base_city}通联通信服务有限公司")
        issue = (month + DAY * 32).replace(day=r.randint(1, 5))
        inv = self.vat_invoice(c, issue, carrier, [("*电信服务*通信服务费", f"{month:%Y-%m}", "月", 1, total)],
                               0.09, "telecom")
        self.line(c, "通讯费", f"{month:%Y年%m月}", inv["fields"]["total"], issue, inv)
        self.finalize(c)
        return c

    def taxi(self, emp, submit):
        r = self.r
        c = self.new_claim("taxi", emp, submit, "市内交通费")
        days = sorted({submit - DAY * r.randint(2, 45) for _ in range(r.randint(2, 5))})
        for d in days:
            s = self.seller(emp.base_city, f"{emp.base_city}{r.choice(SHOP_CORES)}出租汽车有限公司")
            amt = round_to(r.uniform(18, 95), 0.1)
            inv = self.vat_invoice(c, d, s, [("*运输服务*客运服务费", "", "次", 1, amt)], 0.03, "taxi")
            self.line(c, "交通费", "市内交通", inv["fields"]["total"], d, inv)
        self.finalize(c)
        return c

    # ── 采购付款 ──────────────────────────────────────────────────────────────
    def supplier(self):
        r = self.r
        while True:
            region = r.choice(SUPPLIER_REGIONS)
            name = f"{region}{r.choice(SUPPLIER_CORES)}{r.choice(SUPPLIER_INDUSTRIES)}有限公司"
            if name not in self._sellers:  # 每份合同一个新供应商，避免同名不同税号
                return self.seller(region, name)

    def payment(self, emp, submit, need: str | None = None):
        r = self.r
        plan = r.choice(list(PAYMENT_TERMS))
        terms = [dict(stage=s, ratio=k, condition=cond) for s, k, cond in PAYMENT_TERMS[plan]]
        choices = [i for i, t in enumerate(terms) if need is None or t["condition"] in need]
        if not choices:
            return None
        idx = r.choice(choices)
        term = terms[idx]
        accept = None
        if term["condition"] == "signing":
            signed = submit - DAY * r.randint(5, 40)
        elif term["condition"] == "acceptance":
            accept = submit - DAY * r.randint(3, 30)
            signed = accept - DAY * r.randint(20, 90)
        else:
            accept = submit - DAY * r.randint(370, 420)
            signed = accept - DAY * r.randint(20, 90)
        sup = self.supplier()
        items = []
        for name, spec, unit, (lo, hi), cat in r.sample(PROCUREMENT_ITEMS, r.randint(1, 3)):
            qty = r.randint(1, 8) if unit != "套" else r.randint(1, 3)
            price = round_to(r.uniform(lo, hi), 100)
            items.append(dict(name=name, spec=spec, unit=unit, qty=qty, price=price, amount=r2(price * qty), cat=cat))
        if all(i["qty"] < 2 for i in items):
            items[0]["qty"] = 2
            items[0]["amount"] = r2(items[0]["price"] * 2)
        self._contract += 1
        total = r2(sum(i["amount"] for i in items))
        contract = dict(contract_no=f"CG-{signed:%Y}-{self._contract:04d}", title=f"{items[0]['name']}等设备采购合同",
                        supplier=sup, signed_date=signed, items=items, total=total, terms=terms, plan=plan,
                        department=emp.dept)
        amount = r2(total * term["ratio"])
        c = self.new_claim("payment", emp, submit, f"{contract['title']}—{term['stage']}")
        c.update(contract=contract, stage=term["stage"])
        paid = []
        for t in terms[:idx]:
            when = signed + DAY * r.randint(3, 15) if t["condition"] == "signing" else accept + DAY * r.randint(5, 20)
            paid.append(dict(stage=t["stage"], amount=r2(total * t["ratio"]), paid_date=when))
        c["prior_payments"] = paid
        c["attachments"].append(self.att("contract", dict(
            contract_no=contract["contract_no"], title=contract["title"], party_a=self.w.company["name"],
            party_b=sup["name"], signed_date=signed, items=copy.deepcopy(items), total=total, terms=copy.deepcopy(terms),
            stamp_a=True, stamp_b=True)))
        issue = max(submit - DAY * r.randint(1, 10), signed)
        if accept and term["condition"] == "acceptance":
            issue = max(issue, accept)
        if term["ratio"] == 1.0:
            inv_items = [(f"*{i['cat']}*{i['name']}", i["spec"], i["unit"], i["qty"], i["amount"]) for i in items]
        else:
            inv_items = [(f"*{items[0]['cat']}*{contract['title'].replace('采购合同', '')}（{term['stage']}）", "", "项", 1,
                          amount)]
        inv = self.vat_invoice(c, issue, sup, inv_items, 0.13, "goods", special=True)
        self.line(c, "采购付款", f"{contract['contract_no']} {term['stage']}", inv["fields"]["total"], issue, inv)
        if accept:
            c["attachments"].append(self.att("acceptance_form", dict(
                contract_no=contract["contract_no"], supplier_name=sup["name"], dept=emp.dept, accept_date=accept,
                items=[dict(name=i["name"], spec=i["spec"], unit=i["unit"], contract_qty=i["qty"], accepted_qty=i["qty"])
                       for i in items],
                conclusion="验收合格", inspector=emp.name,
                head=(self.w.dept_head(emp.dept) if emp.grade < 4 else self.w.executives()[0]).name)))
        self.finalize(c)
        return c

    # ── 违规注入 ──────────────────────────────────────────────────────────────
    def mutate(self, code: str, c: dict, emp: Employee) -> bool:
        fn = getattr(self, f"m_{code}", None)
        return fn(c, emp) if fn else False

    def m_C_BUDGET(self, c, emp):
        return (emp.cost_center, c["budget_subject"]) in TIGHT_BUDGETS

    def m_C_TITLE_WRONG(self, c, emp):
        a = self.r.choice(self.invoices(c))
        f = a["fields"]
        if self.r.random() < 0.6:
            f["buyer_name"] = self.r.choice(["澜川数智有限公司", "澜川数智集团公司", "澜川数字集团有限公司",
                                             "澜川智数集团有限公司", "北京澜川数智科技有限公司"])
        else:
            tid = list(f["buyer_tax_id"])
            i = self.r.randint(8, 16)
            tid[i] = self.r.choice([ch for ch in "0123456789ABCDEFGH" if ch != tid[i]])
            f["buyer_tax_id"] = "".join(tid)
        if f["invoice_no"] in c["registry"]:
            c["registry"][f["invoice_no"]].update(buyer_name=f["buyer_name"], buyer_tax_id=f["buyer_tax_id"])
        return True

    def m_C_INVOICE_INVALID(self, c, emp):
        cand = [a for a in self.invoices(c) if a["fields"]["invoice_no"] in c["registry"]]
        if not cand:
            return False
        a = self.r.choice(cand)
        no = a["fields"]["invoice_no"]
        kind = self.r.choice(["作废", "红冲", "missing", "tampered"])
        if kind in ("作废", "红冲"):
            c["registry"][no]["status"] = kind
        elif kind == "missing":
            del c["registry"][no]
        else:
            orig = a["fields"]["total"]
            new = r2(orig + self.r.choice([-1, 1]) * max(1.0, round_to(orig * self.r.uniform(0.05, 0.3), 1)))
            if new <= 0:
                return False
            self.set_invoice_total(c, a, new, registry=False)
        return True

    def m_C_AMOUNT_MISMATCH(self, c, emp):
        lines = [l for l in c["lines"] if l.get("att_no")]
        if not lines:
            return False
        line = self.r.choice(lines)
        if c["subtype"] == "payment":
            a = next(x for x in c["attachments"] if x["att_no"] == line["att_no"])
            self.set_invoice_total(c, a, a["fields"]["total"] * self.r.uniform(0.85, 0.97), lines=False)
            return True
        amt = line["amount"]
        s = f"{amt:.2f}"
        digits = [i for i, ch in enumerate(s) if ch.isdigit()]
        if len(digits) >= 2 and self.r.random() < 0.5:
            i = self.r.choice(digits[:-1])
            j = digits[digits.index(i) + 1]
            t = list(s)
            t[i], t[j] = t[j], t[i]
            new = float("".join(t))
        else:
            new = amt + self.r.choice([-1, 1]) * round_to(amt * self.r.uniform(0.05, 0.25), 1)
        if new <= 0 or abs(new - amt) < 0.01:
            return False
        line["amount"] = r2(new)
        self.finalize(c)
        return True

    def m_C_OVERDUE(self, c, emp):
        if c["subtype"] == "payment":
            return False
        newest = max(a["fields"]["issue_date"] for a in self.invoices(c))
        age = (c["submit_date"] - newest).days
        target = self.r.randint(190, 260)
        shift_dates({k: v for k, v in c.items() if k != "submit_date"}, -DAY * (target - age))
        return True

    def m_C_DUPLICATE(self, c, emp):
        return "duplicate" in c.get("_flags", ())

    def m_T_HOTEL_OVER(self, c, emp):
        limit = self.w.std["hotel_limit"][emp.grade][self.w.tier(c["trip"]["destination"])]
        self.set_hotel_rate(c, round_to(limit * self.r.uniform(1.12, 1.6), 10))
        if self.r.random() < 0.35:  # 附了特批单，但签批人级别不够
            weak = self.w.dept_head(emp.dept) if emp.grade < 4 else None
            if weak:
                self.special_approval(c, emp, weak)
        return True

    def m_T_TRANSPORT_CLASS(self, c, emp):
        tickets = self.find(c, "train_ticket") + self.find(c, "flight_itinerary")
        a = self.r.choice(tickets)
        f = a["fields"]
        dist = km(f["from_city"], f["to_city"])
        if a["kind"] == "train_ticket":
            f["seat_class"] = "商务座" if emp.grade >= 4 else self.r.choice(["一等座", "商务座"])
            new = self.train_fare(dist, f["seat_class"])
        else:
            f["seat_class"] = "头等舱" if emp.grade >= 5 else "公务舱"
            new = self.flight_fare(dist, f["seat_class"]) + f["fuel"] + f["fund"]
        self.set_invoice_total(c, a, new)
        return True

    def m_T_DATE_OUT(self, c, emp):
        taxis = self.find(c, "vat_invoice", lambda a: a["fields"]["category"] == "taxi")
        if taxis and self.r.random() < 0.4:
            a = self.r.choice(taxis)
            nd = c["trip"]["start"] - DAY * self.r.randint(3, 9)
            a["fields"]["issue_date"] = nd
        else:
            backs = [a for a in self.find(c, "train_ticket") + self.find(c, "flight_itinerary")
                     if a["fields"]["depart_date"] == c["trip"]["end"]]
            if not backs:
                return False
            a = backs[0]
            nd = c["trip"]["end"] + DAY * self.r.randint(3, 7)
            if nd >= c["submit_date"]:
                return False
            a["fields"]["depart_date"] = a["fields"]["issue_date"] = nd
        c["registry"][a["fields"]["invoice_no"]]["issue_date"] = nd
        for line in c["lines"]:
            if line.get("att_no") == a["att_no"]:
                line["date"] = nd
        return True

    def m_T_NAME_MISMATCH(self, c, emp):
        name = self.person_name({emp.name})
        folio = self.find(c, "hotel_folio")
        if folio and self.r.random() < 0.3:
            folio[0]["fields"]["guest_name"] = name
        else:
            t = self.r.choice(self.find(c, "train_ticket") + self.find(c, "flight_itinerary"))
            t["fields"]["passenger_name"] = name
        return True

    def m_T_MISSING_FOLIO(self, c, emp):
        folio = self.find(c, "hotel_folio")
        if not folio:
            return False
        self.remove(c, folio[0])
        return True

    def m_T_MISSING_APPROVAL(self, c, emp):
        a = self.find(c, "approval_form", lambda a: a["fields"]["form_type"] == "出差审批单")
        if not a:
            return False
        self.remove(c, a[0])
        return True

    def m_T_ALLOWANCE_DAYS(self, c, emp):
        line = next(l for l in c["lines"] if l["category"] == "伙食补助")
        line["days"] += self.r.randint(1, 3)
        per = self.w.std["meal_allowance_per_day"]
        line["amount"] = float(line["days"] * per)
        line["description"] = f"{line['days']}天×{per}元"
        self.finalize(c)
        return True

    def m_H6_HOTEL_CITY(self, c, emp):
        inv, folio = self.hotel_parts(c)
        dest = c["trip"]["destination"]
        other = nearest_city(dest)
        f = inv["fields"]
        f["seller_name"] = f["seller_name"].replace(dest, other, 1)
        f["seller_address"] = f["seller_address"].replace(dest, other, 1)
        c["registry"][f["invoice_no"]]["seller_name"] = f["seller_name"]
        if folio:
            folio["fields"]["hotel_name"] = f["seller_name"]
            folio["fields"]["address"] = f["seller_address"]
        return True

    def m_H2_OFFICE_LIST(self, c, emp):
        return False  # 由 office(big=True) 生成后删除清单实现，见 generate()

    def m_E_ENTERTAIN_NO_APPROVAL(self, c, emp):
        a = self.find(c, "approval_form")
        self.remove(c, a[0])
        return True

    def m_E_ENTERTAIN_OVER(self, c, emp):
        inv = self.find(c, "vat_invoice")[0]
        people = self.find(c, "approval_form")[0]["fields"]["people"]
        self.set_invoice_total(c, inv, round_to(people * self.r.uniform(330, 520), 1))
        return True

    def m_H4_WEEKEND_ENTERTAIN(self, c, emp):
        return False  # 由 entertain(weekend_ok=True) 生成后删除说明实现

    def m_E_MEETING_NO_NOTICE(self, c, emp):
        self.remove(c, self.find(c, "meeting_notice")[0])
        return True

    def m_H1_MEETING_SIGNIN(self, c, emp):
        self.remove(c, self.find(c, "sign_in_sheet")[0])
        return True

    def m_E_TELECOM_OVER(self, c, emp):
        inv = self.find(c, "vat_invoice")[0]
        limit = self.w.std["telecom_monthly_limit"][emp.grade]
        self.set_invoice_total(c, inv, round_to(limit * self.r.uniform(1.1, 1.8), 0.01))
        return True

    def m_H3_TAXI_SEQUENCE(self, c, emp):
        invs = self.find(c, "vat_invoice")
        if len(invs) < 3:
            return False
        chosen = self.r.sample(invs, 3)
        nos = self.invoice_nos(chosen[0]["fields"]["issue_date"], 3)
        for a, no in zip(chosen, nos):
            old = a["fields"]["invoice_no"]
            rec = c["registry"].pop(old)
            a["fields"]["invoice_no"] = no
            rec["invoice_no"] = no
            c["registry"][no] = rec
        return True

    def m_P_SUPPLIER_MISMATCH(self, c, emp):
        sup = c["contract"]["supplier"]
        name = sup["name"]
        core = next(x for x in SUPPLIER_CORES if x in name)
        new = name.replace(core, self.r.choice([x for x in SUPPLIER_CORES if x != core]))
        target = self.r.choice(self.find(c, "vat_invoice") + self.find(c, "acceptance_form"))
        if target["kind"] == "vat_invoice":
            f = target["fields"]
            other = self.seller(new[:2], new)
            f["seller_name"], f["seller_tax_id"], f["seller_address"] = new, other["tax_id"], other["address"]
            c["registry"][f["invoice_no"]].update(seller_name=new, seller_tax_id=f["seller_tax_id"])
        else:
            target["fields"]["supplier_name"] = new
        return True

    def m_P_AMOUNT_MISMATCH(self, c, emp):
        inv = self.find(c, "vat_invoice")[0]
        total = c["contract"]["total"]
        term = next(t for t in c["contract"]["terms"] if t["stage"] == c["stage"])
        if term["ratio"] >= 1.0:
            return False
        wrong = self.r.choice([0.5, 0.6, 0.4, 0.7, 0.3])
        if abs(wrong - term["ratio"]) < 1e-9:
            wrong = term["ratio"] + 0.1
        self.set_invoice_total(c, inv, total * wrong)
        return True

    def m_P_QTY_MISMATCH(self, c, emp):
        acc = self.find(c, "acceptance_form")
        if not acc:
            return False
        items = [i for i in acc[0]["fields"]["items"] if i["contract_qty"] >= 2]
        if not items:
            return False
        it = self.r.choice(items)
        it["accepted_qty"] = it["contract_qty"] - self.r.randint(1, min(3, it["contract_qty"] - 1))
        return True

    def m_P_CONTRACT_UNSTAMPED(self, c, emp):
        f = self.find(c, "contract")[0]["fields"]
        if self.r.random() < 0.75:
            f["stamp_b"] = False
        else:
            f["stamp_a"] = f["stamp_b"] = False
        return True

    def m_P_NO_ACCEPTANCE(self, c, emp):
        acc = self.find(c, "acceptance_form")
        if not acc:
            return False
        self.remove(c, acc[0])
        return True

    def m_P_OVERPAY(self, c, emp):
        c["prior_payments"].append(dict(stage=c["stage"], amount=c["total"],
                                        paid_date=c["submit_date"] - DAY * self.r.randint(10, 60)))
        return True

    def m_P_STAGE_NOT_DUE(self, c, emp):
        acc = self.find(c, "acceptance_form")
        term = next(t for t in c["contract"]["terms"] if t["stage"] == c["stage"])
        if not acc or term["condition"] != "warranty":
            return False
        af = acc[0]["fields"]
        delta = (c["submit_date"] - af["accept_date"]).days - self.r.randint(60, 300)
        moved = DAY * delta
        af["accept_date"] += moved
        c["contract"]["signed_date"] += moved
        self.find(c, "contract")[0]["fields"]["signed_date"] += moved
        for p in c["prior_payments"]:
            p["paid_date"] += moved
        return True

    def m_H5_INVOICE_BEFORE_CONTRACT(self, c, emp):
        inv = self.find(c, "vat_invoice")[0]
        nd = c["contract"]["signed_date"] - DAY * self.r.randint(5, 40)
        inv["fields"]["issue_date"] = nd
        c["registry"][inv["fields"]["invoice_no"]]["issue_date"] = nd
        return True

    # ── 组装 ─────────────────────────────────────────────────────────────────
    def pick_employee(self, subtype: str, codes: set) -> Employee:
        subject = SUBJECT[subtype]
        pool = [e for e in self.w.employees if e.grade < 5 or self.r.random() < 0.3]
        if "C_BUDGET" in codes:
            pool = [e for e in self.w.employees if (e.cost_center, subject) in TIGHT_BUDGETS]
        else:
            pool = [e for e in pool if (e.cost_center, subject) not in TIGHT_BUDGETS]
        if subtype == "payment":
            pool = [e for e in pool if e.dept in ("采购部", "技术研发部", "行政部")] or pool
        return self.r.choice(pool)

    def build(self, subtype, emp, submit, codes, tricky):
        need = None
        if subtype == "payment":
            if "P_STAGE_NOT_DUE" in codes:
                need = ("warranty",)
            elif codes & {"P_NO_ACCEPTANCE", "P_QTY_MISMATCH"}:
                need = ("acceptance", "warranty")
            elif "P_AMOUNT_MISMATCH" in codes:
                need = ("signing", "acceptance", "warranty")
            return self.payment(emp, submit, need)
        if subtype == "travel":
            return self.travel(emp, submit)
        if subtype == "office":
            return self.office(emp, submit, big=tricky or "H2_OFFICE_LIST" in codes)
        if subtype == "entertain":
            return self.entertain(emp, submit, weekend_ok=tricky or "H4_WEEKEND_ENTERTAIN" in codes)
        return getattr(self, subtype)(emp, submit)

    def generate(self, subtype: str, codes: set, submit: dt.date, tricky: bool = False,
                 dup_source: dict | None = None, tries: int = 40) -> dict | None:
        for _ in range(tries):
            emp = self.w.emp(dup_source["emp_no"]) if dup_source else self.pick_employee(subtype, codes)
            c = self.build(subtype, emp, submit, codes, tricky)
            if c is None:
                continue
            if dup_source:
                self.add_duplicate(c, dup_source)
            if subtype == "travel" and tricky:
                limit = self.w.std["hotel_limit"][emp.grade][self.w.tier(c["trip"]["destination"])]
                self.set_hotel_rate(c, round_to(limit * self.r.uniform(1.12, 1.5), 10))
                self.special_approval(c, emp, self.r.choice(self.w.executives()))
                c["tricky"].append("超标住宿已有副总经理特批")
            if "H2_OFFICE_LIST" in codes:
                self.remove(c, self.find(c, "purchase_list")[0])
                c["tricky"] = []
            if "H4_WEEKEND_ENTERTAIN" in codes:
                self.remove(c, self.find(c, "explanation_note")[0])
                c["tricky"] = []
            ok = True
            for code in sorted(codes - {"H2_OFFICE_LIST", "H4_WEEKEND_ENTERTAIN"}):
                if not self.mutate(code, c, emp):
                    ok = False
                    break
            if not ok:
                continue
            vs = oracle.check(c, self.w)
            if {v["code"] for v in vs} == codes:
                c["violations"] = vs
                c["expected_outcome"] = oracle.outcome(vs)
                c.pop("_flags", None)
                return c
        return None

    def add_duplicate(self, c, src):
        a = copy.deepcopy(src["att"])
        self._att += 1
        a["att_no"] = f"ATT{self._att:06d}"
        a["capture"] = self.r.choice(["clean", "photo_mild", "photo_hard"])
        a["duplicate_of"] = src["att"]["att_no"]
        sub = c["subtype"]
        desc = {"office": "办公用品", "taxi": "市内交通"}.get(sub)
        if sub == "telecom":
            old = self.find(c, "vat_invoice")[0]
            self.remove(c, old)
            c["registry"].pop(old["fields"]["invoice_no"], None)
            c["lines"] = [l for l in c["lines"] if l["att_no"] != old["att_no"]]
            month = a["fields"]["items"][0]["spec"]  # 形如 2025-11
            desc = f"{month[:4]}年{month[5:]}月"
            c["title"] = f"{desc}通讯费"
        c["attachments"].append(a)
        cat = {"office": "办公费", "taxi": "交通费", "telecom": "通讯费"}[sub]
        self.line(c, cat, desc, a["fields"]["total"], a["fields"]["issue_date"], a)
        c.setdefault("_flags", set()).add("duplicate")
        self.finalize(c)
