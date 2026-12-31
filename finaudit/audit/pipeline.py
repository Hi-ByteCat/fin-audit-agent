"""审核流水线：材料解析 → 规则核验 → 决策 → 执行审核动作。

mode:
  rules     只用规则底稿下结论（不调用大模型）
  agent     四个 Agent：材料解析、制度检索、交叉核验（规则引擎 + 大模型补充语义核验）、决策（大模型，受写操作约束）
  llm_only  消融：一个大模型 Agent 通过工具自己查资料、自己判断，不用规则引擎
"""
from __future__ import annotations

import time
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.workflow import Actor, Status, transition

from .materials import INVOICE_KINDS, ClaimContext, Parser, load_context
from .rules import RuleEngine
from .worksheet import APPROVE, ESCALATE, MATERIALS, REJECT, Worksheet, decide_by_rules

TO_STATUS = {APPROVE: Status.APPROVED, REJECT: Status.REJECTED, MATERIALS: Status.PENDING_MATERIALS,
             ESCALATE: Status.PENDING_HUMAN}


def parse_notes(ctx: ClaimContext, ws: Worksheet):
    """材料解析 Agent 的确定性部分：列出附件和低置信度字段。"""
    for d in ctx.docs:
        low = [k for k, f in d.fields.items() if f.conf == "low"]
        if low:
            ws.notes.append(f"{d.att_no}（{d.kind}）低置信度字段：{'、'.join(low)}")


def register_invoices(session: Session, ctx: ClaimContext):
    """单据通过后登记票号，防止以后重复报销。"""
    for d in ctx.docs:
        no_ = d.text("invoice_no")
        if d.kind in INVOICE_KINDS and no_ and not session.scalar(
                select(db.ReimbursedInvoice).where(db.ReimbursedInvoice.invoice_no == no_)):
            session.add(db.ReimbursedInvoice(invoice_no=no_, claim_id=ctx.claim.id))
    session.flush()


def apply_decision(session: Session, ctx: ClaimContext, decision: str, reason: str, evidence: list, actor: str,
                   confirm: bool = False):
    """执行审核动作：submitted → in_review → 结论。

    confirm=True（工作台）：初审只给建议，单据停在“待确认”，由审核员确认后才流转；拿不准的仍转人工复核。
    confirm=False（离线评测）：直接按结论流转，通过时登记票号。
    """
    no = ctx.claim.claim_no
    transition(session, no, Status.IN_REVIEW, actor=actor, actor_type=Actor.AGENT, expected_from=Status.SUBMITTED)
    to = Status.PENDING_CONFIRM if confirm and decision != ESCALATE else TO_STATUS[decision]
    transition(session, no, to, actor=actor, actor_type=Actor.AGENT, reason=reason,
               evidence=evidence or None, expected_from=Status.IN_REVIEW)
    if to == Status.APPROVED:
        register_invoices(session, ctx)
    session.flush()


def audit_claim(session: Session, claim_no: str, parser: Parser, data_root: Path, mode: str = "rules",
                agents=None) -> dict:
    """审核并执行审核动作。"""
    r, ctx = review_claim(session, claim_no, parser, data_root, mode, agents)
    apply_decision(session, ctx, r["decision"], r["reason"], r["evidence"], actor=f"finaudit-{mode}")
    return r


def stage(trace: list, name: str, label: str, **extra):
    """在过程记录里写一个阶段标记；API 用它向页面实时推送进度。"""
    trace.append({"type": "stage", "name": name, "label": label, **extra})


def review_claim(session: Session, claim_no: str, parser: Parser, data_root: Path, mode: str = "rules",
                 agents=None, trace: list | None = None, experiences: list | None = None,
                 memory=None) -> tuple[dict, ClaimContext]:
    """只读：完成审核，给出结论，不改写单据状态。trace 可传入带回调的列表，以便实时获取进度。
    experiences：经验库中生效的经验（E2），作为核验项加进底稿；memory：相似案例库（E1 对照组），只在 agent 模式使用。"""
    t0 = time.time()
    trace = [] if trace is None else trace
    stage(trace, "parse", "材料解析")
    ctx = load_context(session, claim_no, parser, data_root)
    ws = Worksheet(claim_no, ctx.claim.subtype)
    usage: list[dict] = []
    if mode == "llm_only":
        stage(trace, "llm_only", "大模型自主审核")
        decision, reason, evidence = agents.llm_only(session, ctx, ws, usage, trace)
    else:
        parse_notes(ctx, ws)
        stage(trace, "parse_done", "材料解析完成", attachments=len(ctx.docs), notes=list(ws.notes))
        stage(trace, "rules", "规则核验")
        RuleEngine(session).run(ctx, ws)
        if experiences:
            from finaudit.evolve.library import apply
            apply(ctx, ws, experiences)
        stage(trace, "rules_done", "规则核验完成", total=len(ws.items), failed=len(ws.failed()),
              uncertain=len(ws.uncertain()))
        if mode == "rules":
            decision, reason = decide_by_rules(ws)
            evidence = [e for i in ws.items for e in i.evidence if i.status != "pass"][:20] or \
                [{"att_no": d.att_no} for d in ctx.docs]
        else:
            decision, reason, evidence = agents.review(session, ctx, ws, usage, trace, memory=memory)
    stage(trace, "decided", "得出结论", decision=decision)
    return {"claim_no": claim_no, "decision": decision, "reason": reason, "evidence": evidence,
            "worksheet": ws.to_dict(),
            "flagged": sorted({i.code for i in ws.items if i.status == "fail"}),
            "uncertain": sorted({i.code for i in ws.items if i.status == "uncertain"}),
            "usage": usage, "trace": trace, "seconds": round(time.time() - t0, 2)}, ctx
