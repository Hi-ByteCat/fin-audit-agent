"""单据状态机：所有状态变化都必须经过 transition()。

- 只允许预先定义好的流转，并且限定谁能做（员工、Agent、人工审核员、系统）。
- 用"比较并更新"（WHERE status=旧状态 AND version=旧版本）防止并发覆盖。
- 重复提交同一个目标状态是幂等的：不报错，也不重复写日志。
- 每次流转写一条审计日志。Agent 做出的审核决定必须附理由；Agent 做"通过"必须附证据。
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from .db import AuditLog, Claim


class Status(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    IN_REVIEW = "in_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    PENDING_MATERIALS = "pending_materials"
    PENDING_HUMAN = "pending_human"
    PENDING_CONFIRM = "pending_confirm"  # 初审已给出建议，等审核员确认
    PAID = "paid"


class Actor(str, Enum):
    EMPLOYEE = "employee"
    AGENT = "agent"
    HUMAN = "human"
    SYSTEM = "system"


S, A = Status, Actor
TRANSITIONS: dict[tuple[Status, Status], set[Actor]] = {
    (S.DRAFT, S.SUBMITTED): {A.EMPLOYEE},
    (S.SUBMITTED, S.IN_REVIEW): {A.AGENT, A.HUMAN, A.SYSTEM},
    (S.IN_REVIEW, S.APPROVED): {A.AGENT, A.HUMAN},
    (S.IN_REVIEW, S.REJECTED): {A.AGENT, A.HUMAN},
    (S.IN_REVIEW, S.PENDING_MATERIALS): {A.AGENT, A.HUMAN},
    (S.IN_REVIEW, S.PENDING_HUMAN): {A.AGENT, A.SYSTEM},
    (S.IN_REVIEW, S.PENDING_CONFIRM): {A.AGENT},
    (S.PENDING_CONFIRM, S.APPROVED): {A.HUMAN},
    (S.PENDING_CONFIRM, S.REJECTED): {A.HUMAN},
    (S.PENDING_CONFIRM, S.PENDING_MATERIALS): {A.HUMAN},
    (S.PENDING_HUMAN, S.APPROVED): {A.HUMAN},
    (S.PENDING_HUMAN, S.REJECTED): {A.HUMAN},
    (S.PENDING_HUMAN, S.PENDING_MATERIALS): {A.HUMAN},
    (S.PENDING_MATERIALS, S.SUBMITTED): {A.EMPLOYEE},
    (S.APPROVED, S.PAID): {A.SYSTEM},
}
DECISIONS = {S.APPROVED, S.REJECTED, S.PENDING_MATERIALS, S.PENDING_HUMAN, S.PENDING_CONFIRM}


class WorkflowError(Exception):
    pass


class ClaimNotFound(WorkflowError):
    pass


class InvalidTransition(WorkflowError):
    pass


class ConcurrentUpdate(WorkflowError):
    pass


@dataclass
class TransitionResult:
    claim_no: str
    from_status: Status
    to_status: Status
    changed: bool
    log_id: int | None = None


def transition(session: Session, claim_no: str, to: Status | str, *, actor: str, actor_type: Actor | str,
               reason: str = "", evidence: list | None = None,
               expected_from: Status | str | None = None) -> TransitionResult:
    to, actor_type = Status(to), Actor(actor_type)
    claim = session.scalar(select(Claim).where(Claim.claim_no == claim_no))
    if claim is None:
        raise ClaimNotFound(claim_no)
    session.refresh(claim)
    current = Status(claim.status)

    if expected_from is not None and current != Status(expected_from):
        if current == to:
            return TransitionResult(claim_no, current, to, changed=False)
        raise ConcurrentUpdate(f"{claim_no} 当前状态为 {current.value}，不是预期的 {Status(expected_from).value}")
    if current == to:
        return TransitionResult(claim_no, current, to, changed=False)

    allowed = TRANSITIONS.get((current, to))
    if allowed is None:
        raise InvalidTransition(f"不允许从 {current.value} 变为 {to.value}")
    if actor_type not in allowed:
        raise InvalidTransition(f"{actor_type.value} 不能把单据从 {current.value} 变为 {to.value}")
    if to in DECISIONS and actor_type in (Actor.AGENT, Actor.HUMAN) and not reason.strip():
        raise InvalidTransition("审核决定必须写明理由")
    if to == Status.APPROVED and actor_type == Actor.AGENT and not evidence:
        raise InvalidTransition("Agent 通过单据必须附证据")

    result = session.execute(
        update(Claim)
        .where(Claim.id == claim.id, Claim.status == current.value, Claim.version == claim.version)
        .values(status=to.value, version=Claim.version + 1, updated_at=datetime.now())
        .execution_options(synchronize_session=False)
    )
    if result.rowcount != 1:
        raise ConcurrentUpdate(f"{claim_no} 已被其他请求修改")
    log = AuditLog(claim_id=claim.id, from_status=current.value, to_status=to.value, actor=actor,
                   actor_type=actor_type.value, reason=reason, evidence=evidence)
    session.add(log)
    session.flush()
    session.expire(claim)
    return TransitionResult(claim_no, current, to, changed=True, log_id=log.id)
