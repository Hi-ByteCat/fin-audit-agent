"""每类单据要抽取的字段。类型决定归一化和比对方式：
text 文本 / longtext 长文本（按相似度比对）/ date 日期 / money 金额 / int 整数 / ratio 比例 / bool 有无。
"""

KINDS = {
    "vat_invoice": "增值税电子发票（普通发票或专用发票，含住宿、餐饮、出租车、办公用品、会议、通信、货物等）",
    "train_ticket": "铁路电子客票（火车票）",
    "flight_itinerary": "航空运输电子客票行程单（机票）",
    "hotel_folio": "酒店宾客账单（水单）",
    "approval_form": "审批单（出差审批单、业务招待审批单、超标准住宿特批单）",
    "contract": "采购合同",
    "acceptance_form": "采购验收单",
    "meeting_notice": "会议通知",
    "sign_in_sheet": "会议签到表",
    "purchase_list": "办公用品采购明细清单",
    "explanation_note": "情况说明",
}

SCHEMAS = {
    "vat_invoice": {
        "fields": {
            "invoice_type": ("text", "票种，即标题，如 电子发票（普通发票）"),
            "invoice_no": ("text", "发票号码"),
            "issue_date": ("date", "开票日期"),
            "buyer_name": ("text", "购买方名称"),
            "buyer_tax_id": ("text", "购买方统一社会信用代码/纳税人识别号"),
            "seller_name": ("text", "销售方名称"),
            "seller_tax_id": ("text", "销售方统一社会信用代码/纳税人识别号"),
            "seller_address": ("text", "销售方地址"),
            "total": ("money", "价税合计（小写）"),
            "remark": ("longtext", "备注栏的全部文字，没有则为空字符串"),
        },
        "lists": {"items": {"name": ("text", "项目名称"), "qty": ("int", "数量"), "amount": ("money", "金额（不含税）"),
                            "tax": ("money", "税额")}},
    },
    "train_ticket": {
        "fields": {
            "invoice_no": ("text", "发票号码"), "issue_date": ("date", "开票日期"),
            "from_station": ("text", "出发站（不含“站”字）"), "to_station": ("text", "到达站（不含“站”字）"),
            "train_no": ("text", "车次"), "depart_date": ("date", "乘车日期"), "seat_class": ("text", "座位等级，如二等座"),
            "total": ("money", "票价"), "passenger_name": ("text", "乘车人姓名"),
            "buyer_name": ("text", "购买方名称"), "buyer_tax_id": ("text", "购买方统一社会信用代码"),
        },
    },
    "flight_itinerary": {
        "fields": {
            "invoice_no": ("text", "发票号码"), "issue_date": ("date", "开票日期"),
            "passenger_name": ("text", "旅客姓名"), "from_city": ("text", "出发城市（自）"), "to_city": ("text", "到达城市（至）"),
            "flight_no": ("text", "航班号"), "seat_class": ("text", "座位等级，如经济舱"), "depart_date": ("date", "乘机日期"),
            "fare": ("money", "票价"), "fuel": ("money", "燃油附加费"), "fund": ("money", "民航发展基金"),
            "total": ("money", "合计"), "buyer_name": ("text", "购买方名称"), "buyer_tax_id": ("text", "购买方统一社会信用代码"),
        },
    },
    "hotel_folio": {
        "fields": {
            "hotel_name": ("text", "酒店名称"), "guest_name": ("text", "客人姓名"), "checkin": ("date", "入住日期"),
            "checkout": ("date", "离店日期"), "rate": ("money", "房价（元/晚）"), "nights": ("int", "间夜数"),
            "total": ("money", "合计金额"), "address": ("text", "酒店地址"),
        },
    },
    "approval_form": {
        "fields": {
            "form_type": ("text", "审批单名称，即标题"), "applicant": ("text", "申请人"), "dept": ("text", "所属部门"),
            "destination": ("text", "出差地点"), "start": ("date", "出差起始日期"), "end": ("date", "出差结束日期"),
            "days": ("int", "出差天数"), "purpose": ("longtext", "出差事由或招待事由"), "estimate": ("money", "预计费用或预计金额"),
            "guest_org": ("text", "招待对象"), "date": ("date", "招待日期"), "guests": ("int", "来客人数"),
            "accompany": ("int", "陪同人数"), "people": ("int", "合计人数"), "rate": ("money", "申请房价（元/晚）"),
            "reason": ("longtext", "超标原因"), "approver": ("text", "审批人签名"), "opinion": ("text", "审批意见"),
            "approve_date": ("date", "审批日期"),
        },
        "note": "表格里没有的字段填 null。",
    },
    "contract": {
        "fields": {
            "title": ("text", "合同名称（大标题下方的一行）"), "contract_no": ("text", "合同编号"),
            "party_a": ("text", "甲方（采购方）"), "party_b": ("text", "乙方（供应商）"), "total": ("money", "合同总金额（小写）"),
            "signed_date": ("date", "签订日期"), "stamp_a": ("bool", "甲方盖章处是否有红色公章：有 或 无"),
            "stamp_b": ("bool", "乙方盖章处是否有红色公章：有 或 无"),
        },
        "lists": {
            "items": {"name": ("text", "标的名称"), "qty": ("int", "数量"), "price": ("money", "单价"), "amount": ("money", "金额")},
            "terms": {"stage": ("text", "付款节点名称，如预付款"), "ratio": ("ratio", "付款比例，如 30%")},
        },
    },
    "acceptance_form": {
        "fields": {
            "contract_no": ("text", "合同编号"), "supplier_name": ("text", "供应商"), "dept": ("text", "使用部门"),
            "accept_date": ("date", "验收日期"), "conclusion": ("text", "验收结论"), "inspector": ("text", "验收人签名"),
            "head": ("text", "部门负责人签名"),
        },
        "lists": {"items": {"name": ("text", "名称"), "contract_qty": ("int", "合同数量"), "accepted_qty": ("int", "实收数量")}},
    },
    "meeting_notice": {
        "fields": {"title": ("text", "会议名称"), "date": ("date", "会议时间"), "venue": ("text", "会议地点"),
                   "participants": ("int", "参会人数"), "dept": ("text", "发文部门"), "issue_date": ("date", "发文日期")},
    },
    "sign_in_sheet": {
        "fields": {"title": ("text", "会议名称（不含“签到表”）"), "date": ("date", "日期"), "venue": ("text", "地点"),
                   "total": ("int", "实到人数")},
    },
    "purchase_list": {
        "fields": {"applicant": ("text", "申请人"), "dept": ("text", "部门"), "date": ("date", "日期"),
                   "total": ("money", "合计"), "approver": ("text", "部门负责人签名")},
        "lists": {"items": {"name": ("text", "品名"), "qty": ("int", "数量"), "amount": ("money", "金额")}},
    },
    "explanation_note": {
        "fields": {"text": ("longtext", "说明正文"), "author": ("text", "说明人签名"), "date": ("date", "日期")},
    },
}

# 审核要用到的关键字段：读错会直接影响结论
KEY_FIELDS = {
    "vat_invoice": {"invoice_no", "issue_date", "buyer_name", "buyer_tax_id", "seller_name", "seller_tax_id",
                    "seller_address", "total", "items.qty"},
    "train_ticket": {"issue_date", "depart_date", "seat_class", "total", "passenger_name", "buyer_name", "buyer_tax_id"},
    "flight_itinerary": {"issue_date", "depart_date", "seat_class", "total", "passenger_name", "buyer_name",
                         "buyer_tax_id"},
    "hotel_folio": {"guest_name", "checkin", "checkout", "rate", "nights"},
    "approval_form": {"form_type", "applicant", "start", "end", "destination", "people", "approver"},
    "contract": {"party_b", "total", "signed_date", "stamp_a", "stamp_b", "items.qty", "terms.ratio"},
    "acceptance_form": {"supplier_name", "accept_date", "items.contract_qty", "items.accepted_qty"},
    "meeting_notice": {"date", "participants"},
    "sign_in_sheet": {"date", "total"},
    "purchase_list": {"total"},
    "explanation_note": {"date"},
}


def field_types(kind: str) -> dict:
    """扁平字段名（列表字段写成 items.qty）到类型的映射。"""
    s = SCHEMAS[kind]
    out = {k: t for k, (t, _) in s["fields"].items()}
    for lname, sub in s.get("lists", {}).items():
        for k, (t, _) in sub.items():
            out[f"{lname}.{k}"] = t
    return out


def describe(kind: str) -> str:
    s = SCHEMAS[kind]
    lines = [f"- {k}：{d}" for k, (_, d) in s["fields"].items()]
    for lname, sub in s.get("lists", {}).items():
        inner = "，".join(f"{k}（{d}）" for k, (_, d) in sub.items())
        lines.append(f"- {lname}：列表，每行包含 {inner}")
    if s.get("note"):
        lines.append(s["note"])
    return "\n".join(lines)
