"""经验的“可执行检查”：一行受限的 Python 表达式，值为 True 表示“有问题”。

表达式只能读一张单据的只读视图（单据、报销人职级、合同、附件字段），不能访问数据库、文件或任何对象内部，
也不能写死单据号、附件号、票号这类只对个例成立的常量。求值前先做语法白名单检查，求值时没有内置函数，
只有下面列出的几个辅助函数。

用到的附件字段如果置信度不足（读错风险高），结果为“无法确认”，和规则引擎的处理一致。
"""
from __future__ import annotations

import ast
import datetime as dt
import re

from finaudit.audit.materials import ClaimContext, Doc
from finaudit.docai import normalize as N

MAX_LEN = 500
ID_LIKE = re.compile(r"(BX|FK|ATT|YP|HT|CG)[A-Z]?\d{4,}|\d{8,}")

ALLOWED_NODES = (
    ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not, ast.USub, ast.BinOp, ast.Add, ast.Sub,
    ast.Mult, ast.Div, ast.Mod, ast.Compare, ast.Eq, ast.NotEq, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn,
    ast.Is, ast.IsNot, ast.Call, ast.keyword, ast.Attribute, ast.Name, ast.Load, ast.Constant, ast.List, ast.Tuple,
    ast.GeneratorExp, ast.ListComp, ast.comprehension, ast.IfExp, ast.Subscript, ast.Store,
)
CLAIM_ATTRS = {"subtype", "title", "total", "submit_date", "destination", "trip_start", "trip_end", "purpose",
               "payment_stage", "trip_days"}
EMP_ATTRS = {"grade", "title", "base_city"}
CONTRACT_ATTRS = {"signed_date", "total", "title"}
DOC_ATTRS = {"kind", "category", "text", "money", "date", "int", "rows"}
LINE_ATTRS = {"category", "amount", "date", "days"}
ROW_ATTRS = {"text", "money", "int"}
STR_METHODS = {"startswith", "endswith", "strip", "removesuffix", "removeprefix"}
DATE_ATTRS = {"year", "month", "day"}
NAMES = {"claim", "employee", "contract", "docs", "lines", "has", "weekday", "digits", "longest_run", "days_between",
         "len", "any", "all", "sum", "min", "max", "abs", "sorted", "round", "contains", "True", "False", "None"}


class Unsure(Exception):
    """用到的字段读不出来或置信度不足。"""


class ExprError(ValueError):
    pass


def validate(src: str) -> ast.Expression:
    """语法白名单检查。不通过时抛 ExprError，说明原因（会反馈给大模型修改）。"""
    if not src or len(src) > MAX_LEN:
        raise ExprError(f"表达式为空或超过 {MAX_LEN} 个字符")
    try:
        tree = ast.parse(src, mode="eval")
    except SyntaxError as e:
        raise ExprError(f"语法错误：{e.msg}")
    allowed_attrs = CLAIM_ATTRS | EMP_ATTRS | CONTRACT_ATTRS | DOC_ATTRS | LINE_ATTRS | ROW_ATTRS | STR_METHODS | DATE_ATTRS
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise ExprError(f"不允许的语法：{type(node).__name__}")
        if isinstance(node, ast.Attribute) and (node.attr.startswith("_") or node.attr not in allowed_attrs):
            raise ExprError(f"不允许的属性：{node.attr}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ExprError(f"不允许的名字：{node.id}")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and ID_LIKE.search(node.value):
            raise ExprError(f"不能写死单据号、附件号或票号这类个例常量：{node.value}")
    bound = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in NAMES | bound:
            raise ExprError(f"未定义的名字：{n.id}")
    return tree


def _need(v):
    if v is None:
        raise Unsure
    return v


class DocView:
    def __init__(self, d: Doc, category: str | None, uses: list):
        self._d, self.kind, self.category, self._uses = d, d.kind, category, uses

    def _f(self, name: str):
        self._uses.append((self._d, name))
        if not self._d.f(name).ok:
            raise Unsure
        return self._d

    def text(self, name: str) -> str:
        return self._f(name).text(name)

    def money(self, name: str) -> float:
        return _need(self._f(name).money(name))

    def date(self, name: str) -> dt.date:
        return _need(self._f(name).date(name))

    def int(self, name: str) -> int:
        return _need(self._f(name).int(name))

    def rows(self, lname: str) -> list:
        return [RowView(self._d, lname, i, r, self._uses) for i, r in enumerate(self._d.rows(lname))]


class RowView:
    def __init__(self, d: Doc, lname: str, i: int, row: dict, uses: list):
        self._d, self._p, self._row, self._uses = d, f"{lname}.{i}", row, uses

    def _v(self, name: str):
        self._uses.append((self._d, f"{self._p}.{name}"))
        f = self._row.get(name)
        if f is None or not f.ok:
            raise Unsure
        return f.value

    def text(self, name: str) -> str:
        return N.text(self._v(name))

    def money(self, name: str) -> float:
        s = N.money(self._v(name))
        return float(_need(s))

    def int(self, name: str) -> int:
        s = N.integer(self._v(name))
        return int(_need(s))


class Obj:
    def __init__(self, **kw):
        self.__dict__.update(kw)


def namespace(ctx: ClaimContext, uses: list) -> dict:
    c, trip = ctx.claim, ctx.claim.trip or {}
    cat = {l.attachment_no: l.category for l in ctx.lines if l.attachment_no}
    appr = ctx.forms("出差审批单")
    dest = trip.get("destination") or ""
    if appr and appr[0].f("destination").ok:
        dest = appr[0].text("destination")
    start = dt.date.fromisoformat(trip["start"]) if trip.get("start") else None
    end = dt.date.fromisoformat(trip["end"]) if trip.get("end") else None
    claim = Obj(subtype=c.subtype, title=c.title, total=c.total_amount, submit_date=c.submit_date,
                destination=dest.removesuffix("市"), trip_start=start, trip_end=end, purpose=trip.get("purpose"),
                payment_stage=c.payment_stage, trip_days=(end - start).days + 1 if start and end else None)
    emp = Obj(grade=ctx.employee.grade, title=ctx.employee.title, base_city=ctx.employee.base_city)
    contract = None if ctx.contract is None else Obj(signed_date=ctx.contract.signed_date,
                                                    total=ctx.contract.total_amount, title=ctx.contract.title)
    views = [DocView(d, cat.get(d.att_no), uses) for d in ctx.docs]

    def docs(kind: str | None = None, category: str | None = None):
        return [v for v in views if (kind is None or v.kind == kind) and (category is None or v.category == category)]

    def lines(category: str | None = None):
        return [Obj(category=l.category, amount=l.amount, date=l.occurred_date, days=l.days)
                for l in ctx.lines if category is None or l.category == category]

    def weekday(d: dt.date) -> int:
        return _need(d).weekday()

    def digits(s: str) -> int:
        ds = re.sub(r"\D", "", s or "")
        return int(_need(ds or None))

    def longest_run(nums) -> int:
        """最长的连续整数段长度，如 [5, 7, 6, 9] → 3。"""
        xs = sorted(set(nums))
        best = run = 1 if xs else 0
        for a, b in zip(xs, xs[1:]):
            run = run + 1 if b == a + 1 else 1
            best = max(best, run)
        return best

    def days_between(a: dt.date, b: dt.date) -> int:
        return (_need(b) - _need(a)).days

    return {"claim": claim, "employee": emp, "contract": contract, "docs": docs, "lines": lines,
            "has": lambda kind: any(v.kind == kind for v in views), "weekday": weekday, "digits": digits,
            "longest_run": longest_run, "days_between": days_between, "len": len, "any": any, "all": all,
            "sum": sum, "min": min, "max": max, "abs": abs, "sorted": sorted, "round": round,
            "contains": lambda s, sub: sub in (s or ""), "True": True, "False": False, "None": None}


def evaluate(src: str, ctx: ClaimContext) -> tuple[bool | None, list[tuple[Doc, str]]]:
    """返回 (结果, 用到的字段)。结果 None 表示无法确认（字段读不出、置信度不足，或数据缺失导致无法比较）。"""
    tree = validate(src)
    uses: list = []
    try:
        # 名字放在 globals 里：推导式有自己的作用域，只能看到 globals
        v = eval(compile(tree, "<experience>", "eval"), {"__builtins__": {}, **namespace(ctx, uses)})
    except Unsure:
        return None, uses
    except (TypeError, AttributeError, IndexError, ValueError, ZeroDivisionError, KeyError, NameError):
        return None, uses
    return bool(v), uses


GUIDE = """可以使用的名字（都是只读的）：
- claim：本单。属性 subtype（travel/office/entertain/meeting/telecom/taxi/payment）、title、total（合计金额）、
  submit_date（提交日期）、destination（出差目的地，已去掉“市”字）、trip_start、trip_end、trip_days、purpose、payment_stage
- employee：报销人。属性 grade（职级 1~6）、title（职务）、base_city（常驻城市）
- contract：关联合同（没有时为 None）。属性 signed_date（签订日期）、total、title
- docs(kind=None, category=None)：附件列表。kind 为附件类型，category 为该附件在报销明细里对应的费用项目（如 住宿费、市内交通费）
  附件的方法：d.text("字段")、d.money("字段")、d.date("字段")、d.int("字段")、d.rows("列表字段")（每行有 .text/.money/.int）；属性 d.kind、d.category
- has(kind)：是否附了某类附件
- lines(category=None)：报销明细，每行有 category、amount、date、days
- 辅助函数：weekday(日期)（0 是周一，5、6 是周末）、digits(字符串)（取出其中的数字作为整数）、longest_run(整数列表)（最长连续整数段的长度）、
  days_between(早, 晚)、contains(字符串, 子串)、len、any、all、sum、min、max、abs、sorted、round；字符串方法 startswith、endswith、strip
附件类型：vat_invoice 增值税发票、train_ticket 火车票、flight_itinerary 机票行程单、hotel_folio 酒店水单、approval_form 审批单、
contract 采购合同、acceptance_form 验收单、meeting_notice 会议通知、sign_in_sheet 签到表、purchase_list 采购清单、explanation_note 情况说明
示例（与本次问题无关，只示意写法）：
- 出差审批单的审批日期晚于出发日期：any(d.date("approve_date") > claim.trip_start for d in docs("approval_form"))
- 住宿发票的间夜数超过出差天数：any(d.int("nights") > claim.trip_days for d in docs("hotel_folio"))
- 单张发票金额超过 5 万元且没有附合同：any(d.money("total") > 50000 for d in docs("vat_invoice")) and not has("contract")
注意：用到的字段如果在该附件上不存在或读不清，整个检查记为“无法确认”（单据会转人工），所以只用该类附件确实有的字段，不要用 or 去试别的字段名。
要求：表达式为 True 表示“有问题”；条件要写成一类情况的通用规律，不能写死某张单据、某个人或某个号码。"""
