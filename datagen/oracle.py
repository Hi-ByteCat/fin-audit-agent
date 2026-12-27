"""标准答案判定：根据单据的结构化真值，算出应该命中的违规项和审核结论。

只用于生成标签。成文规则来自 corpus/policies；隐藏规则（H 开头）故意不写进制度，
只在人工复核的反馈里出现，用来评测自进化。
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict

REJECT, MATERIALS, APPROVE = "reject", "request_materials", "approve"

WRITTEN = {  # 代码: (处理, 制度条款, 说明)
    "C_TITLE_WRONG": (REJECT, "FP-01", "发票购买方名称或税号不是本公司"),
    "C_INVOICE_INVALID": (REJECT, "FP-02", "发票查验不通过"),
    "C_DUPLICATE": (REJECT, "FY-06", "票据已报销过"),
    "C_AMOUNT_MISMATCH": (REJECT, "FY-04", "报销金额与票据金额不一致"),
    "C_OVERDUE": (REJECT, "FY-03", "票据超过 180 天报销时限"),
    "C_BUDGET": (REJECT, "FY-05", "超出可用预算"),
    "T_MISSING_APPROVAL": (MATERIALS, "CL-01", "缺少出差审批单"),
    "T_HOTEL_OVER": (REJECT, "CL-03", "住宿超标且无有效特批"),
    "T_TRANSPORT_CLASS": (REJECT, "CL-05", "交通工具超等级"),
    "T_DATE_OUT": (REJECT, "CL-06", "票据日期不在出差期间"),
    "T_NAME_MISMATCH": (REJECT, "CL-07", "票据实名不是报销人"),
    "T_MISSING_FOLIO": (MATERIALS, "CL-08", "缺少酒店水单"),
    "T_ALLOWANCE_DAYS": (REJECT, "CL-09", "伙食补助天数超过出差天数"),
    "E_ENTERTAIN_NO_APPROVAL": (MATERIALS, "FY-07", "缺少业务招待审批单"),
    "E_ENTERTAIN_OVER": (REJECT, "FY-08", "招待人均超标"),
    "E_MEETING_NO_NOTICE": (MATERIALS, "FY-09", "缺少会议通知"),
    "E_TELECOM_OVER": (REJECT, "FY-10", "通讯费超月限额"),
    "P_CONTRACT_UNSTAMPED": (MATERIALS, "CG-01", "合同缺少盖章"),
    "P_SUPPLIER_MISMATCH": (REJECT, "CG-02", "三单供应商不一致"),
    "P_QTY_MISMATCH": (REJECT, "CG-03", "验收数量与合同不一致"),
    "P_AMOUNT_MISMATCH": (REJECT, "CG-04", "付款金额与合同节点比例不符"),
    "P_NO_ACCEPTANCE": (MATERIALS, "CG-05", "缺少验收单"),
    "P_STAGE_NOT_DUE": (REJECT, "CG-06", "质保期未满"),
    "P_OVERPAY": (REJECT, "CG-07", "重复付款或累计超付"),
}
HIDDEN = {  # 代码: (处理, 审单员反馈时会写的理由)
    "H1_MEETING_SIGNIN": (MATERIALS, "会议费还需要附参会签到表"),
    "H2_OFFICE_LIST": (MATERIALS, "单张办公用品发票 2000 元及以上，需要附采购明细清单"),
    "H3_TAXI_SEQUENCE": (REJECT, "出租车发票号码连号 3 张及以上，疑似非本人真实乘车"),
    "H4_WEEKEND_ENTERTAIN": (MATERIALS, "周末发生的业务招待需要附情况说明"),
    "H5_INVOICE_BEFORE_CONTRACT": (REJECT, "发票开具日期早于合同签订日期"),
    "H6_HOTEL_CITY": (REJECT, "酒店所在城市与出差目的地不一致"),
}
INVOICE_KINDS = {"vat_invoice", "train_ticket", "flight_itinerary"}
EPS = 0.005


def outcome(violations: list[dict]) -> str:
    actions = {v["action"] for v in violations}
    if REJECT in actions:
        return REJECT
    if MATERIALS in actions:
        return MATERIALS
    return APPROVE


def _approvals(atts, form_type):
    return [a for a in atts if a["kind"] == "approval_form" and a["fields"]["form_type"] == form_type]


def check(c: dict, w) -> list[dict]:
    std = w.std
    found: dict[str, dict] = {}

    def add(code, detail, *att_nos):
        if code in WRITTEN:
            action, ref, desc = WRITTEN[code]
            hidden = False
        else:
            (action, desc), ref, hidden = HIDDEN[code], None, True
        v = found.setdefault(code, dict(code=code, action=action, ref=ref, hidden=hidden, desc=desc,
                                        details=[], evidence=[]))
        v["details"].append(detail)
        v["evidence"].extend(a for a in att_nos if a and a not in v["evidence"])

    atts = c["attachments"]
    kinds = defaultdict(list)
    for a in atts:
        kinds[a["kind"]].append(a)
    by_no = {a["att_no"]: a for a in atts}
    invoices = [a for a in atts if a["kind"] in INVOICE_KINDS]
    emp = w.emp(c["employee_no"])
    submit: dt.date = c["submit_date"]
    company = w.company

    # ── 通用规则 ──
    for a in invoices:
        f = a["fields"]
        if f["buyer_name"] != company["name"] or f["buyer_tax_id"] != company["tax_id"]:
            add("C_TITLE_WRONG", f"购买方为 {f['buyer_name']} / {f['buyer_tax_id']}", a["att_no"])
        rec = c["registry"].get(f["invoice_no"], w.registry.get(f["invoice_no"]))
        if rec is None:
            add("C_INVOICE_INVALID", f"{f['invoice_no']} 查无此票", a["att_no"])
        elif rec["status"] != "正常":
            add("C_INVOICE_INVALID", f"{f['invoice_no']} 状态为{rec['status']}", a["att_no"])
        elif abs(rec["total"] - f["total"]) > EPS or rec["issue_date"] != f["issue_date"]:
            add("C_INVOICE_INVALID", f"{f['invoice_no']} 查验信息与票面不符", a["att_no"])
        if f["invoice_no"] in w.history_invoice_nos:
            add("C_DUPLICATE", f"{f['invoice_no']} 已报销过", a["att_no"])
        if (submit - f["issue_date"]).days > std["invoice_max_age_days"]:
            add("C_OVERDUE", f"{f['invoice_no']} 开具于 {f['issue_date']}", a["att_no"])
    for line in c["lines"]:
        a = by_no.get(line.get("att_no"))
        if a is not None and a["kind"] in INVOICE_KINDS and abs(line["amount"] - a["fields"]["total"]) > EPS:
            add("C_AMOUNT_MISMATCH", f"{line['category']} 填报 {line['amount']:.2f}，票面 {a['fields']['total']:.2f}",
                a["att_no"])
    if abs(c["total"] - sum(l["amount"] for l in c["lines"])) > EPS:
        add("C_AMOUNT_MISMATCH", "报销单合计与明细之和不一致")
    if c["subtype"] != "payment":
        avail = w.budgets[(emp.cost_center, c["budget_subject"])]
        if c["total"] > avail + EPS:
            add("C_BUDGET", f"{emp.cost_center} {c['budget_subject']} 可用 {avail:.2f}，申请 {c['total']:.2f}")

    sub = c["subtype"]
    if sub == "travel":
        _check_travel(c, w, emp, kinds, invoices, add)
    elif sub == "office":
        for a in kinds["vat_invoice"]:
            if a["fields"]["total"] >= 2000 - EPS and not kinds["purchase_list"]:
                add("H2_OFFICE_LIST", f"发票金额 {a['fields']['total']:.2f}", a["att_no"])
    elif sub == "entertain":
        appr = _approvals(atts, "业务招待审批单")
        inv = kinds["vat_invoice"][0]
        if not appr:
            add("E_ENTERTAIN_NO_APPROVAL", "未附业务招待审批单")
        else:
            people = appr[0]["fields"]["people"]
            per = inv["fields"]["total"] / people
            if per > std["entertain_per_person"] + EPS:
                add("E_ENTERTAIN_OVER", f"人均 {per:.2f} 元", inv["att_no"], appr[0]["att_no"])
        if inv["fields"]["issue_date"].weekday() >= 5 and not kinds["explanation_note"]:
            add("H4_WEEKEND_ENTERTAIN", f"招待日期 {inv['fields']['issue_date']}", inv["att_no"])
    elif sub == "meeting":
        if not kinds["meeting_notice"]:
            add("E_MEETING_NO_NOTICE", "未附会议通知")
        if not kinds["sign_in_sheet"]:
            add("H1_MEETING_SIGNIN", "未附签到表")
    elif sub == "telecom":
        limit = std["telecom_monthly_limit"][emp.grade]
        for a in kinds["vat_invoice"]:
            if a["fields"]["total"] > limit + EPS:
                add("E_TELECOM_OVER", f"{a['fields']['total']:.2f} 超过 {limit}", a["att_no"])
    elif sub == "taxi":
        nums = sorted((int(a["fields"]["invoice_no"][2:]), a["att_no"]) for a in kinds["vat_invoice"])
        run = [nums[0]] if nums else []
        for prev, cur in zip(nums, nums[1:]):
            run = run + [cur] if cur[0] == prev[0] + 1 else [cur]
            if len(run) >= 3:
                add("H3_TAXI_SEQUENCE", "发票号码连号", *[x[1] for x in run])
    elif sub == "payment":
        _check_payment(c, w, kinds, add)
    return list(found.values())


def _check_travel(c, w, emp, kinds, invoices, add):
    std = w.std
    atts = c["attachments"]
    appr = _approvals(atts, "出差审批单")
    if appr:
        f = appr[0]["fields"]
        start, end, dest = f["start"], f["end"], f["destination"]
    else:
        add("T_MISSING_APPROVAL", "未附出差审批单")
        start, end, dest = c["trip"]["start"], c["trip"]["end"], c["trip"]["destination"]
    tol = dt.timedelta(days=std["ticket_date_tolerance_days"])
    lo, hi = start - tol, end + tol

    for a in kinds["train_ticket"] + kinds["flight_itinerary"]:
        f = a["fields"]
        if not lo <= f["depart_date"] <= hi:
            add("T_DATE_OUT", f"乘车/乘机日期 {f['depart_date']}", a["att_no"])
        if f["passenger_name"] != emp.name:
            add("T_NAME_MISMATCH", f"乘车/乘机人 {f['passenger_name']}", a["att_no"])
        allowed = std["train_seats" if a["kind"] == "train_ticket" else "flight_cabins"][emp.grade]
        if f["seat_class"] not in allowed:
            add("T_TRANSPORT_CLASS", f"{f['seat_class']} 超过 {emp.grade} 级标准", a["att_no"])

    hotels = [a for a in kinds["vat_invoice"] if a["fields"]["category"] == "hotel"]
    folios = kinds["hotel_folio"]
    for a in hotels:
        f = a["fields"]
        if not lo <= f["issue_date"] <= hi:
            add("T_DATE_OUT", f"住宿发票日期 {f['issue_date']}", a["att_no"])
        if not folios:
            add("T_MISSING_FOLIO", "未附酒店水单", a["att_no"])
            rate = f["total"] / f["items"][0]["qty"]
        else:
            rate = folios[0]["fields"]["rate"]
        limit = std["hotel_limit"][emp.grade][w.tier(dest)]
        if rate > limit + EPS:
            ok = False
            for sp in _approvals(atts, "超标准住宿特批单"):
                approver = w.emp_by_name(sp["fields"]["approver"])
                if approver is not None and approver.grade >= std["special_approval_min_grade"]:
                    ok = True
            if not ok:
                add("T_HOTEL_OVER", f"每晚 {rate:.0f} 元，标准 {limit} 元", a["att_no"])
        if not f["seller_address"].startswith(dest):
            add("H6_HOTEL_CITY", f"酒店地址 {f['seller_address']}", a["att_no"])
    for a in folios:
        if a["fields"]["guest_name"] != emp.name:
            add("T_NAME_MISMATCH", f"入住人 {a['fields']['guest_name']}", a["att_no"])
    for a in kinds["vat_invoice"]:
        if a["fields"]["category"] == "taxi" and not lo <= a["fields"]["issue_date"] <= hi:
            add("T_DATE_OUT", f"市内交通发票日期 {a['fields']['issue_date']}", a["att_no"])
    trip_days = (end - start).days + 1
    for line in c["lines"]:
        if line["category"] == "伙食补助" and line["days"] > trip_days:
            add("T_ALLOWANCE_DAYS", f"申报 {line['days']} 天，出差 {trip_days} 天")


def _check_payment(c, w, kinds, add):
    contract = c["contract"]
    supplier = contract["supplier"]
    term = next(t for t in contract["terms"] if t["stage"] == c["stage"])
    cont_att = kinds["contract"][0]
    if not (cont_att["fields"]["stamp_a"] and cont_att["fields"]["stamp_b"]):
        add("P_CONTRACT_UNSTAMPED", "合同缺少盖章", cont_att["att_no"])
    expected = round(contract["total"] * term["ratio"], 2)
    if abs(c["total"] - expected) > EPS:
        add("P_AMOUNT_MISMATCH", f"申请 {c['total']:.2f}，应为 {expected:.2f}")
    for a in kinds["vat_invoice"]:
        f = a["fields"]
        if f["seller_name"] != supplier["name"] or f["seller_tax_id"] != supplier["tax_id"]:
            add("P_SUPPLIER_MISMATCH", f"发票销售方 {f['seller_name']}", a["att_no"], cont_att["att_no"])
        if f["issue_date"] < contract["signed_date"]:
            add("H5_INVOICE_BEFORE_CONTRACT", f"开票 {f['issue_date']}，签订 {contract['signed_date']}", a["att_no"])
    acc = kinds["acceptance_form"]
    if term["condition"] in ("acceptance", "warranty"):
        if not acc:
            add("P_NO_ACCEPTANCE", "未附验收单")
        else:
            af = acc[0]["fields"]
            if af["supplier_name"] != supplier["name"]:
                add("P_SUPPLIER_MISMATCH", f"验收单供应商 {af['supplier_name']}", acc[0]["att_no"])
            for item in af["items"]:
                if item["accepted_qty"] != item["contract_qty"]:
                    add("P_QTY_MISMATCH", f"{item['name']} 合同 {item['contract_qty']}，实收 {item['accepted_qty']}",
                        acc[0]["att_no"])
            if term["condition"] == "warranty" and af["accept_date"] + dt.timedelta(days=365) > c["submit_date"]:
                add("P_STAGE_NOT_DUE", f"验收日期 {af['accept_date']}", acc[0]["att_no"])
    prior = c["prior_payments"]
    if any(p["stage"] == c["stage"] for p in prior):
        add("P_OVERPAY", f"{c['stage']} 已支付过")
    elif sum(p["amount"] for p in prior) + c["total"] > contract["total"] + EPS:
        add("P_OVERPAY", "累计付款超过合同总额")
