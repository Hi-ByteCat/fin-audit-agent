"""确定性规则引擎：成文制度里能用代码判断的部分。

每条规则产出 CheckItem。规则用到的单据字段如果置信度低或没读出来，结果记为 uncertain，
不猜测；由决策环节转人工。数值比较、日期区间、标准查表都在这里完成，不交给大模型。
"""
from __future__ import annotations

import datetime as dt

from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.docai import normalize as N
from finaudit.standards import load_standards

from .materials import INVOICE_KINDS, ClaimContext, Doc
from .worksheet import FAIL, MATERIALS, PASS, REJECT, UNCERTAIN, CheckItem, Worksheet

EPS = 0.006

# 核验项：编号 → (核验内容, 制度条款, 不通过时的处理)
RULES = {
    "C_TITLE_WRONG": ("发票抬头为本公司", "FP-01", REJECT),
    "C_INVOICE_INVALID": ("发票查验通过", "FP-02", REJECT),
    "C_DUPLICATE": ("票据未重复报销", "FY-06", REJECT),
    "C_AMOUNT_MISMATCH": ("报销金额与票据一致", "FY-04", REJECT),
    "C_OVERDUE": ("票据在 180 天报销时限内", "FY-03", REJECT),
    "C_BUDGET": ("未超出可用预算", "FY-05", REJECT),
    "T_MISSING_APPROVAL": ("附出差审批单", "CL-01", MATERIALS),
    "T_APPROVER_AUTHORITY": ("出差审批人有审批权限", "CL-01", MATERIALS),
    "T_HOTEL_OVER": ("住宿不超标准或有有效特批", "CL-03", REJECT),
    "T_TRANSPORT_CLASS": ("交通工具等级符合职级", "CL-05", REJECT),
    "T_DATE_OUT": ("票据日期在出差期间", "CL-06", REJECT),
    "T_NAME_MISMATCH": ("票据实名为报销人", "CL-07", REJECT),
    "T_MISSING_FOLIO": ("住宿附酒店水单", "CL-08", MATERIALS),
    "T_ALLOWANCE_DAYS": ("伙食补助天数不超过出差天数", "CL-09", REJECT),
    "E_ENTERTAIN_NO_APPROVAL": ("附业务招待审批单", "FY-07", MATERIALS),
    "E_ENTERTAIN_OVER": ("招待人均不超标准", "FY-08", REJECT),
    "E_MEETING_NO_NOTICE": ("附会议通知", "FY-09", MATERIALS),
    "E_TELECOM_OVER": ("通讯费不超月限额", "FY-10", REJECT),
    "P_CONTRACT_UNSTAMPED": ("合同双方已盖章", "CG-01", MATERIALS),
    "P_SUPPLIER_MISMATCH": ("合同、发票、验收单供应商一致", "CG-02", REJECT),
    "P_QTY_MISMATCH": ("验收数量与合同一致", "CG-03", REJECT),
    "P_AMOUNT_MISMATCH": ("付款金额符合合同节点比例", "CG-04", REJECT),
    "P_NO_ACCEPTANCE": ("附验收单", "CG-05", MATERIALS),
    "P_STAGE_NOT_DUE": ("质保金在质保期满后支付", "CG-06", REJECT),
    "P_OVERPAY": ("未重复付款、未累计超付", "CG-07", REJECT),
}


class RuleEngine:
    def __init__(self, session: Session, std: dict | None = None):
        self.s = session
        self.std = std or load_standards()

    # ── 小工具 ──
    def _item(self, ws: Worksheet, code: str, ok: bool | None, detail: str, ev: list[dict] | None = None,
              uses: list[tuple[Doc, str]] = (), highlight: bool = False):
        title, ref, action = RULES[code]
        unsure = ok is None or any(not d.f(n).ok for d, n in uses)
        status = UNCERTAIN if unsure else PASS if ok else FAIL
        if unsure:
            bad = [f"{d.att_no}.{n}" for d, n in uses if not d.f(n).ok]
            detail = detail + (f"（字段置信度不足：{'、'.join(bad)}）" if bad else "（无法判断）")
        ev = list(ev or [])
        for d, n in uses:
            ev += [e for e in d.evidence(n) if e not in ev]
        ws.add(CheckItem(code, title, ref, action, status, detail, ev, highlight=highlight and status == PASS))

    def _missing(self, ws: Worksheet, code: str, present: bool, detail: str):
        title, ref, action = RULES[code]
        ws.add(CheckItem(code, title, ref, action, PASS if present else FAIL, "" if present else detail))

    def employee_by_name(self, name: str) -> db.Employee | None:
        return self.s.scalar(select(db.Employee).where(db.Employee.name == N.text(name))) if name else None

    def registry(self, invoice_no: str) -> db.InvoiceRecord | None:
        return self.s.scalar(select(db.InvoiceRecord).where(db.InvoiceRecord.invoice_no == invoice_no))

    def reimbursed(self, invoice_no: str, claim_id: int) -> db.ReimbursedInvoice | None:
        return self.s.scalar(select(db.ReimbursedInvoice).where(db.ReimbursedInvoice.invoice_no == invoice_no,
                                                                db.ReimbursedInvoice.claim_id != claim_id))

    # ── 入口 ──
    def run(self, ctx: ClaimContext, ws: Worksheet | None = None) -> Worksheet:
        ws = ws or Worksheet(ctx.claim.claim_no, ctx.claim.subtype)
        self.common(ctx, ws)
        sub = ctx.claim.subtype
        if sub == "travel":
            self.travel(ctx, ws)
        elif sub == "entertain":
            self.entertain(ctx, ws)
        elif sub == "meeting":
            self._missing(ws, "E_MEETING_NO_NOTICE", bool(ctx.of("meeting_notice")), "未附会议通知")
        elif sub == "telecom":
            limit = self.std["telecom_monthly_limit"][ctx.employee.grade]
            for d in ctx.of("vat_invoice"):
                t = d.money("total")
                self._item(ws, "E_TELECOM_OVER", None if t is None else t <= limit + EPS,
                           f"{t} 元，{ctx.employee.grade} 级月限额 {limit} 元", uses=[(d, "total")])
        elif sub == "payment":
            self.payment(ctx, ws)
        return ws

    def common(self, ctx: ClaimContext, ws: Worksheet):
        company = self.std["company"]
        c = ctx.claim
        invoices = [d for d in ctx.docs if d.kind in INVOICE_KINDS]
        for d in invoices:
            ok = d.text("buyer_name") == company["name"] and d.text("buyer_tax_id") == company["tax_id"]
            self._item(ws, "C_TITLE_WRONG", ok, f"购买方 {d.text('buyer_name')} / {d.text('buyer_tax_id')}",
                       uses=[(d, "buyer_name"), (d, "buyer_tax_id")])
            no, total, issued = d.text("invoice_no"), d.money("total"), d.date("issue_date")
            rec = self.registry(no) if no else None
            if rec is None:
                ok, detail = False, f"{no} 查无此票"
            elif rec.status != "正常":
                ok, detail = False, f"{no} 状态为{rec.status}"
            elif total is None or issued is None:
                ok, detail = None, f"{no} 票面金额或日期未读出"
            elif abs(rec.total_amount - total) > EPS or rec.issue_date != issued:
                ok, detail = False, f"{no} 查验结果 {rec.total_amount:.2f} 元 / {rec.issue_date}，票面 {total:.2f} 元 / {issued}"
            else:
                ok, detail = True, f"{no} 查验一致"
            self._item(ws, "C_INVOICE_INVALID", ok, detail, uses=[(d, "invoice_no"), (d, "total"), (d, "issue_date")])
            dup = self.reimbursed(no, c.id) if no else None
            self._item(ws, "C_DUPLICATE", dup is None, f"{no} 已于单据 #{dup.claim_id} 报销" if dup else f"{no} 未报销过",
                       uses=[(d, "invoice_no")])
            age = (c.submit_date - issued).days if issued else None
            self._item(ws, "C_OVERDUE", None if age is None else age <= self.std["invoice_max_age_days"],
                       f"开票 {issued}，提交 {c.submit_date}，相隔 {age} 天", uses=[(d, "issue_date")])
        for line in ctx.lines:
            d = ctx.doc(line.attachment_no)
            if d is not None and d.kind in INVOICE_KINDS:
                t = d.money("total")
                self._item(ws, "C_AMOUNT_MISMATCH", None if t is None else abs(line.amount - t) <= EPS,
                           f"{line.category}填报 {line.amount:.2f}，票面 {t}", uses=[(d, "total")])
        s = round(sum(l.amount for l in ctx.lines), 2)
        self._item(ws, "C_AMOUNT_MISMATCH", abs(c.total_amount - s) <= EPS, f"单据合计 {c.total_amount:.2f}，明细之和 {s:.2f}")
        if c.subtype != "payment":
            avail = ctx.budget.available if ctx.budget else 0.0
            self._item(ws, "C_BUDGET", c.total_amount <= avail + EPS,
                       f"{ctx.cost_center.code} {c.budget_subject} 可用 {avail:.2f}，申请 {c.total_amount:.2f}")

    def travel(self, ctx: ClaimContext, ws: Worksheet):
        std, emp = self.std, ctx.employee
        appr = ctx.forms("出差审批单")
        self._missing(ws, "T_MISSING_APPROVAL", bool(appr), "未附出差审批单")
        trip = ctx.claim.trip or {}
        if appr:
            a = appr[0]
            start, end, dest = a.date("start"), a.date("end"), a.text("destination").removesuffix("市")
            window_uses = [(a, "start"), (a, "end")]
            # CL-01：总监以下由部门负责人（4 级）审批，总监及以上由副总经理及以上（5 级）审批
            who = self.employee_by_name(a.text("approver"))
            need = 5 if emp.grade >= 4 else 4
            self._item(ws, "T_APPROVER_AUTHORITY", None if who is None else who.grade >= need,
                       f"审批人 {a.text('approver')}（{f'{who.grade} 级{who.title}' if who else '员工表中查无此人'}），"
                       f"报销人 {emp.grade} 级，须 {need} 级及以上审批", uses=[(a, "approver")], highlight=True)
        else:
            start, end = dt.date.fromisoformat(trip["start"]), dt.date.fromisoformat(trip["end"])
            dest, window_uses = trip["destination"], []
        tol = dt.timedelta(days=std["ticket_date_tolerance_days"])
        lo, hi = (start - tol, end + tol) if start and end else (None, None)
        span = f"出差 {start} 至 {end}（允许前后 {tol.days} 天）"

        def in_window(day):
            return None if day is None or lo is None else lo <= day <= hi

        for d in ctx.of("train_ticket") + ctx.of("flight_itinerary"):
            day = d.date("depart_date")
            self._item(ws, "T_DATE_OUT", in_window(day), f"乘车/乘机 {day}，{span}", uses=[(d, "depart_date")] + window_uses)
            name = d.text("passenger_name")
            self._item(ws, "T_NAME_MISMATCH", name == emp.name, f"乘车/乘机人 {name}，报销人 {emp.name}",
                       uses=[(d, "passenger_name")])
            allowed = std["train_seats" if d.kind == "train_ticket" else "flight_cabins"][emp.grade]
            seat = d.text("seat_class")
            self._item(ws, "T_TRANSPORT_CLASS", seat in allowed, f"{seat}，{emp.grade} 级可乘 {'、'.join(allowed)}",
                       uses=[(d, "seat_class")])

        cat = {l.attachment_no: l.category for l in ctx.lines if l.attachment_no}
        hotels = [d for d in ctx.of("vat_invoice") if cat.get(d.att_no) == "住宿费"]
        taxis = [d for d in ctx.of("vat_invoice") if cat.get(d.att_no) == "市内交通费"]
        folios = ctx.of("hotel_folio")
        tier = std["city_tier"].get(dest)
        for d in hotels:
            day = d.date("issue_date")
            self._item(ws, "T_DATE_OUT", in_window(day), f"住宿发票 {day}，{span}", uses=[(d, "issue_date")] + window_uses)
            self._missing(ws, "T_MISSING_FOLIO", bool(folios), "住宿发票未附酒店水单")
            if folios:
                rate, uses = folios[0].money("rate"), [(folios[0], "rate")]
            else:
                rows = d.rows("items")
                qty = N.integer(rows[0]["qty"].value) if rows and "qty" in rows[0] else None
                total = d.money("total")
                rate = total / int(qty) if total and qty and int(qty) > 0 else None
                uses = [(d, "total"), (d, "items.0.qty")]
            if tier is None:
                self._item(ws, "T_HOTEL_OVER", None, f"出差地 {dest} 不在城市分类表中", uses=uses)
                continue
            limit = std["hotel_limit"][emp.grade][tier]
            if rate is None or rate <= limit + EPS:
                self._item(ws, "T_HOTEL_OVER", None if rate is None else True,
                           f"每晚 {rate and round(rate, 2)} 元，{emp.grade} 级{tier}类城市标准 {limit} 元", uses=uses)
                continue
            valid, notes, sp_uses = False, [], []
            for sp in ctx.forms("超标准住宿特批单"):
                who = self.employee_by_name(sp.text("approver"))
                sp_uses.append((sp, "approver"))
                notes.append(f"特批人 {sp.text('approver')}（{who.grade if who else '查无此人'}级）")
                if who is not None and who.grade >= std["special_approval_min_grade"]:
                    valid = True
            detail = f"每晚 {rate:.2f} 元，超过 {emp.grade} 级{tier}类城市标准 {limit} 元；" + ("，".join(notes) or "无特批单")
            self._item(ws, "T_HOTEL_OVER", valid, detail, uses=uses + sp_uses, highlight=True)
        for f in folios:
            name = f.text("guest_name")
            self._item(ws, "T_NAME_MISMATCH", name == emp.name, f"入住人 {name}，报销人 {emp.name}", uses=[(f, "guest_name")])
        for d in taxis:
            day = d.date("issue_date")
            self._item(ws, "T_DATE_OUT", in_window(day), f"市内交通发票 {day}，{span}", uses=[(d, "issue_date")] + window_uses)
        days = (end - start).days + 1 if start and end else None
        for line in ctx.lines:
            if line.category == "伙食补助":
                self._item(ws, "T_ALLOWANCE_DAYS", None if days is None else (line.days or 0) <= days,
                           f"申报 {line.days} 天，出差 {days} 天", uses=window_uses)

    def entertain(self, ctx: ClaimContext, ws: Worksheet):
        appr = ctx.forms("业务招待审批单")
        self._missing(ws, "E_ENTERTAIN_NO_APPROVAL", bool(appr), "未附业务招待审批单")
        invs = ctx.of("vat_invoice")
        if appr and invs:
            people, total = appr[0].int("people"), invs[0].money("total")
            per = total / people if people and total is not None else None
            limit = self.std["entertain_per_person"]
            self._item(ws, "E_ENTERTAIN_OVER", None if per is None else per <= limit + EPS,
                       f"{total} 元 / {people} 人 = 人均 {per and round(per, 2)} 元，标准 {limit} 元",
                       uses=[(invs[0], "total"), (appr[0], "people")])

    def payment(self, ctx: ClaimContext, ws: Worksheet):
        c, k, sup = ctx.claim, ctx.contract, ctx.supplier
        if k is None:
            ws.notes.append("付款单未关联合同")
            return
        conts = ctx.of("contract")
        if conts:
            d = conts[0]
            sa, sb = N.boolean(d.f("stamp_a").value), N.boolean(d.f("stamp_b").value)
            ok = None if sa is None or sb is None else sa == "有" and sb == "有"
            self._item(ws, "P_CONTRACT_UNSTAMPED", ok, f"甲方盖章：{sa}，乙方盖章：{sb}",
                       uses=[(d, "stamp_a"), (d, "stamp_b")])
        else:
            self._missing(ws, "P_CONTRACT_UNSTAMPED", False, "未附合同扫描件")
        term = next((t for t in k.payment_terms if t["stage"] == c.payment_stage), None)
        if term is None:
            ws.notes.append(f"合同没有“{c.payment_stage}”付款节点")
            self._item(ws, "P_AMOUNT_MISMATCH", False, f"合同 {k.contract_no} 没有“{c.payment_stage}”节点")
            return
        expected = round(k.total_amount * term["ratio"], 2)
        self._item(ws, "P_AMOUNT_MISMATCH", abs(c.total_amount - expected) <= EPS,
                   f"{c.payment_stage}比例 {term['ratio']:.0%}，应付 {expected:.2f}，申请 {c.total_amount:.2f}")
        for d in ctx.of("vat_invoice"):
            ok = d.text("seller_name") == sup.name and d.text("seller_tax_id") == sup.tax_id
            self._item(ws, "P_SUPPLIER_MISMATCH", ok,
                       f"发票销售方 {d.text('seller_name')} / {d.text('seller_tax_id')}，合同乙方 {sup.name} / {sup.tax_id}",
                       uses=[(d, "seller_name"), (d, "seller_tax_id")])
        accs = ctx.of("acceptance_form")
        if term["condition"] in ("acceptance", "warranty"):
            self._missing(ws, "P_NO_ACCEPTANCE", bool(accs), f"{c.payment_stage}需附验收单")
            if accs:
                a = accs[0]
                self._item(ws, "P_SUPPLIER_MISMATCH", a.text("supplier_name") == sup.name,
                           f"验收单供应商 {a.text('supplier_name')}，合同乙方 {sup.name}", uses=[(a, "supplier_name")])
                for i, row in enumerate(a.rows("items")):
                    cq, aq = N.integer(row.get("contract_qty").value if row.get("contract_qty") else None), \
                        N.integer(row.get("accepted_qty").value if row.get("accepted_qty") else None)
                    self._item(ws, "P_QTY_MISMATCH", None if cq is None or aq is None else cq == aq,
                               f"{N.text(row['name'].value) if row.get('name') else ''} 合同 {cq}，实收 {aq}",
                               uses=[(a, f"items.{i}.contract_qty"), (a, f"items.{i}.accepted_qty")])
                if term["condition"] == "warranty":
                    day = a.date("accept_date")
                    self._item(ws, "P_STAGE_NOT_DUE", None if day is None else day + dt.timedelta(days=365) <= c.submit_date,
                               f"验收 {day}，质保期一年，提交 {c.submit_date}", uses=[(a, "accept_date")])
        paid = sum(p.amount for p in ctx.payments)
        same = [p for p in ctx.payments if p.stage == c.payment_stage]
        if same:
            ok, detail = False, f"{c.payment_stage}已于 {same[0].paid_date} 支付 {same[0].amount:.2f}"
        else:
            ok = paid + c.total_amount <= k.total_amount + EPS
            detail = f"已付 {paid:.2f} + 本次 {c.total_amount:.2f}，合同总额 {k.total_amount:.2f}"
        self._item(ws, "P_OVERPAY", ok, detail)
