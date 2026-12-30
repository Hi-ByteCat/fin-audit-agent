"""模拟财务系统的数据模型。

这里只保存"系统知道的信息"：主数据、员工提交的单据、附件文件、发票查验记录、付款记录和审计日志。
标准答案（每张单据应该得到什么结论）不在数据库里，只在 data/dataset/labels.jsonl，Agent 不能读取。
"""
from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (JSON, Boolean, Date, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, event)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship, sessionmaker


class Base(DeclarativeBase):
    pass


class CostCenter(Base):
    __tablename__ = "cost_centers"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(64))


class Department(Base):
    __tablename__ = "departments"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    cost_center_id: Mapped[int] = mapped_column(ForeignKey("cost_centers.id"))


class Employee(Base):
    __tablename__ = "employees"
    id: Mapped[int] = mapped_column(primary_key=True)
    emp_no: Mapped[str] = mapped_column(String(16), unique=True)
    name: Mapped[str] = mapped_column(String(32), unique=True)
    grade: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(32))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    base_city: Mapped[str] = mapped_column(String(16))


class Budget(Base):
    """可用预算余额，评测期间为固定快照。"""
    __tablename__ = "budgets"
    __table_args__ = (UniqueConstraint("cost_center_id", "year", "subject"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    cost_center_id: Mapped[int] = mapped_column(ForeignKey("cost_centers.id"))
    year: Mapped[int] = mapped_column(Integer)
    subject: Mapped[str] = mapped_column(String(32))
    available: Mapped[float] = mapped_column(Float)


class Supplier(Base):
    __tablename__ = "suppliers"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), unique=True)
    tax_id: Mapped[str] = mapped_column(String(32))
    address: Mapped[str] = mapped_column(String(128))


class Contract(Base):
    """合同台账。是否盖章只能从合同扫描件上看出来，台账里没有这个字段。"""
    __tablename__ = "contracts"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_no: Mapped[str] = mapped_column(String(32), unique=True)
    title: Mapped[str] = mapped_column(String(128))
    supplier_id: Mapped[int] = mapped_column(ForeignKey("suppliers.id"))
    department_id: Mapped[int] = mapped_column(ForeignKey("departments.id"))
    signed_date: Mapped[date] = mapped_column(Date)
    total_amount: Mapped[float] = mapped_column(Float)
    items: Mapped[list] = mapped_column(JSON)
    payment_terms: Mapped[list] = mapped_column(JSON)


class Payment(Base):
    """已经支付的合同款项。"""
    __tablename__ = "payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    contract_id: Mapped[int] = mapped_column(ForeignKey("contracts.id"))
    stage: Mapped[str] = mapped_column(String(16))
    amount: Mapped[float] = mapped_column(Float)
    paid_date: Mapped[date] = mapped_column(Date)


class InvoiceRecord(Base):
    """发票查验系统（模拟）里的记录。"""
    __tablename__ = "invoice_registry"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(32), unique=True)
    issue_date: Mapped[date] = mapped_column(Date)
    seller_name: Mapped[str | None] = mapped_column(String(64))
    seller_tax_id: Mapped[str | None] = mapped_column(String(32))
    buyer_name: Mapped[str] = mapped_column(String(64))
    buyer_tax_id: Mapped[str] = mapped_column(String(32))
    total_amount: Mapped[float] = mapped_column(Float)
    status: Mapped[str] = mapped_column(String(8))  # 正常 / 作废 / 红冲


class ReimbursedInvoice(Base):
    """已报销发票台账：单据通过后登记票号，用于查重。"""
    __tablename__ = "reimbursed_invoices"
    id: Mapped[int] = mapped_column(primary_key=True)
    invoice_no: Mapped[str] = mapped_column(String(32), unique=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    registered_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(32), unique=True)
    claim_type: Mapped[str] = mapped_column(String(16))   # travel / expense / procurement
    subtype: Mapped[str] = mapped_column(String(16))      # travel / office / entertain / meeting / telecom / taxi / payment
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    cost_center_id: Mapped[int] = mapped_column(ForeignKey("cost_centers.id"))
    budget_subject: Mapped[str] = mapped_column(String(32))
    title: Mapped[str] = mapped_column(String(128))
    submit_date: Mapped[date] = mapped_column(Date)
    total_amount: Mapped[float] = mapped_column(Float)
    trip: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    contract_id: Mapped[int | None] = mapped_column(ForeignKey("contracts.id"), nullable=True)
    payment_stage: Mapped[str | None] = mapped_column(String(16), nullable=True)
    is_history: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(24))
    version: Mapped[int] = mapped_column(Integer, default=1)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)

    lines: Mapped[list[ClaimLine]] = relationship(back_populates="claim", order_by="ClaimLine.id")
    attachments: Mapped[list[Attachment]] = relationship(back_populates="claim", order_by="Attachment.id")


class ClaimLine(Base):
    __tablename__ = "claim_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    category: Mapped[str] = mapped_column(String(32))
    description: Mapped[str] = mapped_column(String(128))
    amount: Mapped[float] = mapped_column(Float)
    occurred_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attachment_no: Mapped[str | None] = mapped_column(String(16), nullable=True)
    claim: Mapped[Claim] = relationship(back_populates="lines")


class Attachment(Base):
    __tablename__ = "attachments"
    id: Mapped[int] = mapped_column(primary_key=True)
    att_no: Mapped[str] = mapped_column(String(16), unique=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    file_path: Mapped[str] = mapped_column(String(256))
    sha256: Mapped[str] = mapped_column(String(64))
    claim: Mapped[Claim] = relationship(back_populates="attachments")


class AuditLog(Base):
    __tablename__ = "audit_logs"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    from_status: Mapped[str] = mapped_column(String(24))
    to_status: Mapped[str] = mapped_column(String(24))
    actor: Mapped[str] = mapped_column(String(64))
    actor_type: Mapped[str] = mapped_column(String(16))
    reason: Mapped[str] = mapped_column(Text)
    evidence: Mapped[list | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class ReviewRecord(Base):
    """一次审核的完整记录：结论、工作底稿、Agent 过程、token 用量。"""
    __tablename__ = "review_records"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    mode: Mapped[str] = mapped_column(String(16))
    decision: Mapped[str] = mapped_column(String(24))
    reason: Mapped[str] = mapped_column(Text)
    worksheet: Mapped[dict] = mapped_column(JSON)
    trace: Mapped[list] = mapped_column(JSON)
    usage: Mapped[list] = mapped_column(JSON)
    seconds: Mapped[float] = mapped_column(Float)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class HumanReview(Base):
    """人工复核：对转人工单据的处理，或对 Agent 结论的抽检纠正。是自进化的数据来源。"""
    __tablename__ = "human_reviews"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_id: Mapped[int] = mapped_column(ForeignKey("claims.id"))
    review_id: Mapped[int | None] = mapped_column(ForeignKey("review_records.id"), nullable=True)
    agent_decision: Mapped[str | None] = mapped_column(String(24), nullable=True)
    human_decision: Mapped[str] = mapped_column(String(24))
    comment: Mapped[str] = mapped_column(Text)
    reviewer: Mapped[str] = mapped_column(String(32))
    changed_status: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class Experience(Base):
    """经验库中的一条经验：从人工复核的纠正中提炼，回放验证通过后生效。"""
    __tablename__ = "experiences"
    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(16), unique=True)       # EXP-001
    version: Mapped[int] = mapped_column(Integer, default=1)
    title: Mapped[str] = mapped_column(String(128))                  # 检查内容，写法同核验项，如“酒店在出差城市”
    condition: Mapped[str] = mapped_column(Text)                     # 什么情况下有问题（自然语言）
    action: Mapped[str] = mapped_column(String(24))                  # reject / request_materials
    subtypes: Mapped[list] = mapped_column(JSON)
    check: Mapped[str | None] = mapped_column(Text, nullable=True)   # 可执行检查；写不成时为空，只作为文字提示
    status: Mapped[str] = mapped_column(String(16))                  # candidate / active / retired / rejected
    source_cases: Mapped[list] = mapped_column(JSON, default=list)
    applied: Mapped[int] = mapped_column(Integer, default=0)
    helped: Mapped[int] = mapped_column(Integer, default=0)
    hurt: Mapped[int] = mapped_column(Integer, default=0)
    replay: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # 最近一次回放验证的报告
    history: Mapped[list] = mapped_column(JSON, default=list)        # 以前的版本
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class LibraryVersion(Base):
    """经验库的版本快照：每次有经验生效、修订、下线或回滚都记一版，可以回滚到任意一版。"""
    __tablename__ = "experience_library_versions"
    id: Mapped[int] = mapped_column(primary_key=True)   # 即版本号
    note: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[list] = mapped_column(JSON)          # [{code, version, status, title, condition, action, subtypes, check}]
    processed: Mapped[int] = mapped_column(Integer, default=0)  # 当时已处理的单据数，用于画学习曲线
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class EvolutionEvent(Base):
    """每张单据审完、经人工确认或纠正后的记录：既是回放验证的样本，也记下这次反馈引起了什么变化。"""
    __tablename__ = "evolution_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(32))
    system_decision: Mapped[str] = mapped_column(String(24))
    final_decision: Mapped[str] = mapped_column(String(24))
    comment: Mapped[str] = mapped_column(Text, default="")
    fired: Mapped[list] = mapped_column(JSON, default=list)      # 本次触发（判为有问题）的经验
    attribution: Mapped[str | None] = mapped_column(String(32), nullable=True)
    outcome: Mapped[str] = mapped_column(Text, default="")      # 这次反馈的处理结果，给人看
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


class CaseMemory(Base):
    """E1 对照组：把人工纠正原样存下来，审核时检索相似案例给大模型参考。"""
    __tablename__ = "case_memory"
    id: Mapped[int] = mapped_column(primary_key=True)
    claim_no: Mapped[str] = mapped_column(String(32))
    subtype: Mapped[str] = mapped_column(String(16))
    summary: Mapped[str] = mapped_column(Text)
    decision: Mapped[str] = mapped_column(String(24))
    comment: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now)


def make_engine(path: str = ":memory:"):
    url = "sqlite://" if path == ":memory:" else f"sqlite:///{path}"
    engine = create_engine(url, future=True)

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_conn, _):
        dbapi_conn.execute("PRAGMA foreign_keys=ON")

    return engine


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, future=True)
