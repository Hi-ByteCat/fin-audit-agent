"""把审核结果翻成财务人员的说法：核验项编号、字段英文名、工具名、状态词换成中文，审核过程写成白话。

只用于显示；数据库里保存的原始结果不变，页面上“技术详情”仍可查看原文。
"""
from __future__ import annotations

import re
from functools import lru_cache

from finaudit.audit.agents import KIND_ZH, SUBTYPE_ZH
from finaudit.audit.rules import RULES
from finaudit.docai.schemas import SCHEMAS

DECISION_ZH = {"approve": "通过", "reject": "驳回", "request_materials": "退回补充材料", "escalate": "转人工复核"}
STATUS_ZH = {"pass": "符合", "fail": "不符合", "uncertain": "待确认"}
CONF_ZH = {"high": "识别可靠", "medium": "较可靠", "low": "识别不确定", "missing": "未识别出", "unverified": "未交叉核对",
           "corrected": "已核实更正", "gt": "真值"}
TOOL_ZH = {"find_invoice_candidates": "按日期和金额查找发票", "recheck_invoice": "核实票号", "recheck_seller": "核实销售方税号",
           "get_attachment": "查看附件", "finish": "完成核实", "search_policy": "查找制度", "verify_invoice": "发票查验",
           "check_reimbursed": "查询报销记录", "get_employee": "查询员工", "get_budget": "查询预算", "get_contract": "查询合同",
           **{k: v for k, v in DECISION_ZH.items()}}
WORDS = {"None": "未识别出", "null": "未识别出", "uncertain": "待确认", "pass": "符合", "fail": "不符合", "missing": "未识别出",
         "high": "可靠", "low": "不确定", "medium": "较可靠", "unverified": "未交叉核对", "corrected": "已核实更正",
         "codes": "问题项", "clause": "条款", "evidence_att_nos": "证据附件"}
STAGE_ZH = {"parse": "读取附件", "rules": "按制度逐项核对", "verify": "核实识别不确定的内容", "policy": "查找相关制度",
            "decide": "给出审核结论", "llm_only": "大模型自主审核"}


def _short(desc: str) -> str:
    """“甲方盖章处是否有红色公章：有 或 无” → “甲方盖章”。"""
    s = re.split(r"[（，：]", desc)[0]
    if "是否" in s:
        s = s.split("是否")[0].removesuffix("处")
    return s


@lru_cache(maxsize=1)
def field_labels() -> dict[str, str]:
    out = {}
    for s in SCHEMAS.values():
        for name, (_, desc) in s.get("fields", {}).items():
            out.setdefault(name, _short(desc))
        for lname, sub in s.get("lists", {}).items():
            for name, (_, desc) in sub.items():
                out.setdefault(name, _short(desc))
    return out




def field_label(name: str, kind: str | None = None) -> str:
    """字段中文名；给出单据类型时按该类单据的定义取名（同名字段在不同单据上叫法不同）。"""
    parts = name.split(".")
    s = SCHEMAS.get(kind or "", {})
    if len(parts) == 3 and parts[1].isdigit():
        sub = s.get("lists", {}).get(parts[0], {})
        label = _short(sub[parts[2]][1]) if parts[2] in sub else field_labels().get(parts[2], parts[2])
        return f"第 {int(parts[1]) + 1} 行{label}"
    if name in s.get("fields", {}):
        return _short(s["fields"][name][1])
    return field_labels().get(name, name)


def code_title(code: str) -> str | None:
    if code in RULES:
        return RULES[code][0]
    if code.startswith("LLM_"):
        return "补充发现的问题"
    return None


_ATT_FIELD = re.compile(r"(ATT\d+|UP\d+)\.([a-z_]+(?:\.\d+\.[a-z_]+)?)")
_TOKEN = re.compile(r"(?<![A-Za-z0-9_\-])([A-Za-z_][A-Za-z0-9_]*)(?![A-Za-z0-9_\-])")
_CLAIM_REF = re.compile(r"单据 #(\d+)")
_CJK_SPACE = re.compile(r"(?<=[\u4e00-\u9fff「」（）、，。；：])[ \t]+(?=[\u4e00-\u9fff「」（）、，。；：])")
PHRASES = [("核验项 「", "「"), ("核实项 「", "「"), ("核验项「", "「"), ("核实项「", "「"), ("工作底稿", "审核要点"),
           ("底稿", "审核要点"), ("低置信度字段", "识别不确定的内容"), ("低置信度", "识别不确定"), ("字段置信度", "识别可靠度"), ("置信度", "识别可靠度"), ("解析字段", "识别结果"),
           ("例外通过", "已核实通过"), ("编辑距离", "相差字符数"), ("交叉核验：", "核实："),
           ("核验项", "检查项")]


def text(s: str | None, claim_no_of=None) -> str:
    """把一段审核文字里的代码换成中文。claim_no_of(id) 可把“单据 #142”换成报销单号。"""
    if not s:
        return s or ""
    s = _ATT_FIELD.sub(lambda m: f"{m.group(1)} 的{field_label(m.group(2))}", s)
    if claim_no_of:
        s = _CLAIM_REF.sub(lambda m: f"报销单 {claim_no_of(int(m.group(1))) or '#' + m.group(1)}", s)
    labels = field_labels()

    def tok(m):
        w = m.group(1)
        if (t := code_title(w)):
            return f"「{t}」"
        if w in KIND_ZH:
            return KIND_ZH[w]
        if w in SUBTYPE_ZH and w not in ("travel",):
            return SUBTYPE_ZH[w]
        if w in TOOL_ZH and "_" in w:
            return f"「{TOOL_ZH[w]}」"
        if w in labels and ("_" in w or w.islower()):
            return labels[w]
        if w in WORDS:
            return WORDS[w]
        return w

    s = _TOKEN.sub(tok, s)
    s = s.replace("「「", "「").replace("」」", "」")
    for a, b in PHRASES:
        s = s.replace(a, b)
    s = _CJK_SPACE.sub("", s)
    s = re.sub(r"（(识别可靠|可靠|不确定|未识别出|较可靠)）", lambda m: "" if m.group(1) in ("识别可靠", "可靠") else f"（{m.group(1)}）", s)
    return s


# 核对项分成四组，页面上每组一个状态灯，先看哪组有问题再展开
GROUPS = ["材料与审批手续", "票据真实有效", "费用标准与预算", "重复与其他风险"]
_GROUP_OF = {
    **dict.fromkeys(["T_MISSING_APPROVAL", "T_APPROVER_AUTHORITY", "T_MISSING_FOLIO", "E_ENTERTAIN_NO_APPROVAL",
                     "E_MEETING_NO_NOTICE", "P_CONTRACT_UNSTAMPED", "P_NO_ACCEPTANCE"], GROUPS[0]),
    **dict.fromkeys(["C_TITLE_WRONG", "C_INVOICE_INVALID", "C_OVERDUE", "C_AMOUNT_MISMATCH", "T_DATE_OUT",
                     "T_NAME_MISMATCH"], GROUPS[1]),
    **dict.fromkeys(["T_HOTEL_OVER", "T_TRANSPORT_CLASS", "T_ALLOWANCE_DAYS", "E_ENTERTAIN_OVER", "E_TELECOM_OVER",
                     "C_BUDGET"], GROUPS[2]),
}


def llm_title(i: dict, claim_no_of=None) -> str:
    """大模型补充发现的问题没有固定标题：取说明的第一句（最多 20 个字）。"""
    if not i["code"].startswith("LLM_"):
        return i["title"]
    first = re.split(r"[，。；：,;]", text(i.get("detail") or i.get("title") or "", claim_no_of))[0].strip()
    return (first[:20] + ("…" if len(first) > 20 else "")) or "补充发现的问题"


def group_of(i: dict) -> str:
    if i["code"] in _GROUP_OF:
        return _GROUP_OF[i["code"]]
    if i.get("source") == "experience" and i.get("action") == "request_materials":
        return GROUPS[0]
    return GROUPS[3]


def item(i: dict, claim_no_of=None, kinds: dict | None = None) -> dict:
    """工作底稿中的一项 → 页面显示用。"""
    return {**i, "title_zh": llm_title(i, claim_no_of), "group": group_of(i),
            "status_zh": STATUS_ZH.get(i["status"], i["status"]),
            "detail_zh": text(i.get("detail", ""), claim_no_of),
            "evidence": [{**e, "field_label": field_label(e["field"], (kinds or {}).get(e.get("att_no"))) if e.get("field") else None,
                          "conf_zh": CONF_ZH.get(e.get("conf"), e.get("conf"))} for e in i.get("evidence", [])]}


def worksheet(ws: dict, claim_no_of=None, kinds: dict | None = None) -> dict:
    return {**ws, "items": [item(i, claim_no_of, kinds) for i in ws.get("items", [])],
            "notes_zh": [text(n, claim_no_of) for n in ws.get("notes", [])]}


def _overlap(a: str, b: str, n: int = 4) -> bool:
    """两句话有 n 个字以上相同的片段，视为说的是同一件事。"""
    return any(a[k:k + n] in b for k in range(len(a) - n + 1)) if len(a) >= n else a in b


def dedup_titles(titles: list[str]) -> list[str]:
    out = []
    for t in titles:
        if not any(t == k or _overlap(t, k) or _overlap(k, t) for k in out):
            out.append(t)
    return out


def _names(items: list[dict], limit: int = 2) -> str:
    # 规则核对项排在大模型补充的问题前面，重复时保留规则的说法
    items = sorted(items, key=lambda i: i["code"].startswith("LLM_"))
    seen = dedup_titles([llm_title(i) for i in items])
    return "、".join(seen[:limit]) + (f" 等 {len(seen)} 项" if len(seen) > limit else "")


def headline(decision: str, ws: dict | None, reason: str | None = None, claim_no_of=None) -> str:
    """一句话说清结论的原因：列表和工作台上显示，比大模型的整段说明好扫读。"""
    items = (ws or {}).get("items") or []
    if not items:
        r = text(reason, claim_no_of)
        return r[:40] + ("…" if len(r) > 40 else "")
    fail = [i for i in items if i["status"] == "fail"]
    unc = [i for i in items if i["status"] == "uncertain"]
    parts = []
    if fail:
        parts.append("不符合：" + _names(fail))
    if unc:
        parts.append("待确认：" + _names(unc))
    if parts:
        return "；".join(parts)
    fixed = sum(1 for i in items if i.get("highlight"))
    return f"{len(items)} 项检查全部符合" + (f"，其中 {fixed} 项经系统核实" if fixed else "")


def _rules_summary(e: dict) -> str:
    bad = []
    if e.get("failed"):
        bad.append(f"{e['failed']} 项不符合")
    if e.get("uncertain"):
        bad.append(f"{e['uncertain']} 项待确认")
    return f"共核对 {e.get('total', 0)} 项，" + ("、".join(bad) if bad else "全部符合")


ATTR_ZH = {"misread": "附件识别错误", "written_rule": "成文制度已有规定", "missing_experience": "制度里没有写的规矩",
           "experience_wrong": "经验判断有误", "other": "其他原因"}


def problem_zh(p: str) -> str:
    """候选经验没通过检验的原因 → 白话（去掉表达式和字段名，细节在技术详情里）。"""
    p = p or ""
    if "原本判对" in p:
        return p.split("，例如")[0].replace("在已审单据上回放，", "在已审单据上重跑，") + "，不能生效"
    if "没有修正触发它" in p:
        return "加入后这张单据的结论仍然不对"
    if "action" in p:
        return "提炼出的处理方式和审核员的结论不一致"
    if "check" in p or "表达式" in p:
        return "写出的检查和这张单据的情况对不上"
    if "净提升" in p:
        return "加入后没有带来净提升"
    return text(p)


def narrate_evolve(e: dict) -> dict:
    k = e.get("kind")
    rep = e.get("replay") or {}
    if k == "consistent":
        return {"kind": "info", "title": "复核结论与初审建议一致",
                "text": ("触发的经验各记一次“帮对”，" if e.get("fired") else "") + "这张单据加入回放样本"}
    if k == "attributed":
        cat = e.get("category")
        return {"kind": "info", "title": f"分析原因：{ATTR_ZH.get(cat, cat)}",
                "text": text(e.get("explanation", "")) + ("" if cat in ("missing_experience", "experience_wrong")
                                                         else "。这类问题不需要新增经验")}
    if k == "candidate":
        head = f"修订经验 {e['revise']}" if e.get("revise") else "提炼候选经验"
        return {"kind": "tool", "title": f"{head}（第 {e.get('attempt', 1)} 次）",
                "text": f"「{e.get('title') or ''}」：{e.get('condition') or ''}"}
    if k == "checked":
        if e.get("ok"):
            return {"kind": "fix", "title": "回放验证通过",
                    "text": f"在 {rep.get('cases', 0)} 张已审单据上重跑：修正 {rep.get('fixed', 0)} 张，变错 {rep.get('broken', 0)} 张"}
        return {"kind": "blocked", "title": "没有通过检验，退回重新提炼", "text": problem_zh(e.get("problem", ""))}
    if k == "admitted":
        return {"kind": "decision", "title": f"经验生效：{e.get('code')}「{e.get('title')}」", "text": e.get("note", "")}
    if k == "rejected":
        return {"kind": "warn", "title": "候选经验没有生效", "text": problem_zh(e.get("problem", ""))}
    if k == "retired":
        return {"kind": "warn", "title": f"{e.get('code')}「{e.get('title')}」自动下线",
                "text": f"帮倒忙 {e.get('hurt')} 次（共触发 {e.get('applied')} 次）"}
    return {"kind": "info", "title": str(k), "text": ""}


def narrate(e: dict, claim_no_of=None) -> dict:
    """审核过程中的一个事件 → 一句白话。返回 {kind, title, text}，kind 用于配色。"""
    t, name = e.get("type"), e.get("name")
    args, res = e.get("args") or {}, e.get("result") or {}
    T = lambda x: text(x, claim_no_of)  # noqa: E731
    if t == "stage":
        if name == "parse_done":
            notes = e.get("notes") or []
            return {"kind": "info", "title": f"读取了 {e.get('attachments', 0)} 个附件",
                    "text": ("；".join(T(n) for n in notes)) if notes else "各附件识别结果可靠"}
        if name == "rules_done":
            return {"kind": "info", "title": "逐项核对完成", "text": _rules_summary(e)}
        if name == "policy_done":
            return {"kind": "info", "title": "找到相关制度", "text": "、".join(e.get("clauses") or [])}
        if name == "decided":
            return {"kind": "decision", "title": f"初审建议：{DECISION_ZH.get(e.get('decision'), e.get('decision'))}", "text": ""}
        return {"kind": "stage", "title": STAGE_ZH.get(name, e.get("label", "")), "text": ""}
    if t == "tool":
        ok = res.get("ok", True)
        if name in DECISION_ZH:
            label = DECISION_ZH[name]
            if not ok:
                return {"kind": "blocked", "title": f"想给出“{label}”，被制度规则拦下",
                        "text": T(res.get("error", "")) + "，重新判断。"}
            return {"kind": "decision", "title": f"初审建议：{label}", "text": T(args.get("reason", ""))}
        if not ok:
            return {"kind": "warn", "title": f"{TOOL_ZH.get(name, name)}：未成功", "text": T(res.get("error", ""))}
        if name == "get_attachment":
            return {"kind": "tool", "title": f"查看附件 {args.get('att_no', '')}（{KIND_ZH.get(res.get('kind'), '')}）的识别结果", "text": ""}
        if name == "find_invoice_candidates":
            cands = res.get("candidates") or []
            head = f"识别出的票号 {res.get('read_invoice_no')} 在查验平台查无此票，按开票日期 {res.get('issue_date')}、金额 {res.get('total')} 元查找"
            if not cands:
                return {"kind": "tool", "title": "按日期和金额查找发票", "text": head + "，没有找到同日同金额的发票"}
            lst = "；".join(f"{c['invoice_no']}（与识别结果相差 {c['edit_distance_to_read']} 个字符）" for c in cands[:5])
            return {"kind": "tool", "title": "按日期和金额查找发票", "text": f"{head}，找到 {len(cands)} 张：{lst}"}
        if name in ("recheck_invoice", "recheck_seller"):
            what = "票号" if name == "recheck_invoice" else "销售方税号"
            ups = "；".join(f"「{code_title(u['code']) or u['code']}」{STATUS_ZH.get(u['status'], u['status'])}"
                            for u in res.get("updated", []))
            return {"kind": "fix", "title": f"确认{what}为识别错误，已按查验平台更正",
                    "text": (f"更正为 {args.get('invoice_no')}，" if args.get("invoice_no") else "") + f"重新核对：{ups}"}
        if name == "finish":
            return {"kind": "info", "title": "核实完成", "text": T(args.get("summary", ""))}
        if name == "search_policy":
            hits = res.get("results") or res.get("clauses") or []
            ids = "、".join(h.get("id", "") for h in hits if isinstance(h, dict))
            return {"kind": "tool", "title": f"查找制度：{args.get('query', '')}", "text": f"找到 {ids}" if ids else ""}
        return {"kind": "tool", "title": TOOL_ZH.get(name, name), "text": ""}
    if t == "text":
        return {"kind": "say", "title": "分析", "text": T(e.get("content", ""))}
    if t == "evolve":
        return narrate_evolve(e)
    if t == "evolve_done":
        return {"kind": "done", "title": "学习完成", "text": text(e.get("outcome", ""))}
    if t == "done":
        return {"kind": "done", "title": f"审核完成，用时 {e.get('seconds', 0):.1f} 秒", "text": ""}
    if t == "error":
        return {"kind": "error", "title": "审核失败", "text": e.get("message", "")}
    return {"kind": "info", "title": str(t), "text": ""}
