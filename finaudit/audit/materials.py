"""把一张单据需要的信息装进 ClaimContext：数据库里的单据、员工、预算、合同，加上附件解析结果。

附件解析器可替换（D2 视觉模型 / D0-L OCR / 评测用的真值），统一返回 Doc。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.docai import normalize as N

INVOICE_KINDS = {"vat_invoice", "train_ticket", "flight_itinerary"}
TRUSTED = {"high", "medium", "unverified", "gt", "corrected"}  # 可以直接采信的置信度；corrected 为经工具核实更正


@dataclass
class Field:
    value: str | None
    bbox: list[int] | None = None
    conf: str = "high"

    @property
    def ok(self) -> bool:
        return self.value is not None and N.text(self.value) != "" and self.conf in TRUSTED


@dataclass
class Doc:
    att_no: str
    kind: str
    fields: dict[str, Field]

    def f(self, name: str) -> Field:
        return self.fields.get(name) or Field(None, None, "missing")

    def text(self, name: str) -> str:
        return N.text(self.f(name).value)

    def date(self, name: str) -> dt.date | None:
        s = N.date(self.f(name).value)
        return dt.date.fromisoformat(s) if s else None

    def money(self, name: str) -> float | None:
        s = N.money(self.f(name).value)
        return float(s) if s else None

    def int(self, name: str) -> int | None:
        s = N.integer(self.f(name).value)
        return int(s) if s else None

    def rows(self, lname: str) -> list[dict[str, Field]]:
        """列表字段，如 items.0.qty → [{"qty": Field, ...}, ...]。"""
        rows: dict[int, dict[str, Field]] = {}
        for k, v in self.fields.items():
            parts = k.split(".")
            if len(parts) == 3 and parts[0] == lname and parts[1].isdigit():
                rows.setdefault(int(parts[1]), {})[parts[2]] = v
        return [rows[i] for i in sorted(rows)]

    def evidence(self, *names: str) -> list[dict]:
        out = []
        for n in names:
            fl = self.f(n)
            out.append({"att_no": self.att_no, "field": n, "value": fl.value, "bbox": fl.bbox, "conf": fl.conf})
        return out


Parser = Callable[[str, Path], Doc]


def d2_parser(extractor) -> Parser:
    def parse(att_no: str, path: Path) -> Doc:
        r = extractor.d2(path)
        return Doc(att_no, r["kind"], {k: Field(v["value"], v["bbox"], v.get("conf", "high")) for k, v in r["fields"].items()})
    return parse


def d0l_parser(extractor) -> Parser:
    """D0-L 没有置信度：读到值就当作 high。"""
    def parse(att_no: str, path: Path) -> Doc:
        r = extractor.d0(path, layout=True)
        return Doc(att_no, r["kind"], {k: Field(v["value"], v["bbox"], "high" if v["value"] is not None else "missing")
                                       for k, v in r["fields"].items()})
    return parse


@dataclass
class ClaimContext:
    claim: db.Claim
    employee: db.Employee
    department: db.Department
    cost_center: db.CostCenter
    lines: list[db.ClaimLine]
    docs: list[Doc]
    budget: db.Budget | None
    contract: db.Contract | None = None
    supplier: db.Supplier | None = None
    payments: list[db.Payment] = field(default_factory=list)

    def of(self, kind: str) -> list[Doc]:
        return [d for d in self.docs if d.kind == kind]

    def doc(self, att_no: str | None) -> Doc | None:
        return next((d for d in self.docs if d.att_no == att_no), None)

    def forms(self, form_type: str) -> list[Doc]:
        return [d for d in self.of("approval_form") if form_type in d.text("form_type")]


def load_context(session: Session, claim_no: str, parser: Parser, data_root: Path) -> ClaimContext:
    c = session.scalar(select(db.Claim).where(db.Claim.claim_no == claim_no))
    if c is None:
        raise KeyError(claim_no)
    emp = session.get(db.Employee, c.employee_id)
    dept = session.get(db.Department, emp.department_id)
    cc = session.get(db.CostCenter, c.cost_center_id)
    budget = session.scalar(select(db.Budget).where(db.Budget.cost_center_id == c.cost_center_id,
                                                    db.Budget.subject == c.budget_subject))
    docs = [parser(a.att_no, data_root / a.file_path) for a in c.attachments]
    ctx = ClaimContext(c, emp, dept, cc, list(c.lines), docs, budget)
    if c.contract_id:
        ctx.contract = session.get(db.Contract, c.contract_id)
        ctx.supplier = session.get(db.Supplier, ctx.contract.supplier_id)
        ctx.payments = list(session.scalars(select(db.Payment).where(db.Payment.contract_id == c.contract_id)))
    return ctx
