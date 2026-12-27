import datetime as dt

import pytest
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.workflow import (Actor, ConcurrentUpdate, InvalidTransition, Status, transition)


@pytest.fixture
def session():
    engine = db.make_engine(":memory:")
    db.Base.metadata.create_all(engine)
    with Session(engine) as s:
        cc = db.CostCenter(code="CC01", name="研发")
        s.add(cc)
        s.flush()
        dept = db.Department(name="技术研发部", cost_center_id=cc.id)
        s.add(dept)
        s.flush()
        emp = db.Employee(emp_no="E0001", name="张三", grade=1, title="工程师", department_id=dept.id, base_city="北京")
        s.add(emp)
        s.flush()
        s.add(db.Claim(claim_no="BX1", claim_type="expense", subtype="taxi", employee_id=emp.id, cost_center_id=cc.id,
                       budget_subject="交通费", title="t", submit_date=dt.date(2026, 1, 5), total_amount=10,
                       status="submitted"))
        s.commit()
        yield s


def status(s, no="BX1"):
    s.expire_all()
    return s.query(db.Claim).filter_by(claim_no=no).one().status


def test_happy_path_and_audit_log(session):
    transition(session, "BX1", Status.IN_REVIEW, actor="agent", actor_type=Actor.AGENT)
    r = transition(session, "BX1", Status.APPROVED, actor="agent", actor_type=Actor.AGENT, reason="合规",
                   evidence=[{"att_no": "ATT1"}])
    assert r.changed and status(session) == "approved"
    transition(session, "BX1", Status.PAID, actor="sys", actor_type=Actor.SYSTEM)
    logs = session.query(db.AuditLog).order_by(db.AuditLog.id).all()
    assert [(l.from_status, l.to_status) for l in logs] == [
        ("submitted", "in_review"), ("in_review", "approved"), ("approved", "paid")]


def test_idempotent_repeat(session):
    transition(session, "BX1", Status.IN_REVIEW, actor="agent", actor_type=Actor.AGENT)
    transition(session, "BX1", Status.REJECTED, actor="agent", actor_type=Actor.AGENT, reason="超标")
    again = transition(session, "BX1", Status.REJECTED, actor="agent", actor_type=Actor.AGENT, reason="超标")
    assert not again.changed
    assert session.query(db.AuditLog).count() == 2


def test_illegal_transitions(session):
    with pytest.raises(InvalidTransition):  # 不能跳过审核直接通过
        transition(session, "BX1", Status.APPROVED, actor="agent", actor_type=Actor.AGENT, reason="x", evidence=[1])
    transition(session, "BX1", Status.IN_REVIEW, actor="agent", actor_type=Actor.AGENT)
    with pytest.raises(InvalidTransition):  # 决定必须有理由
        transition(session, "BX1", Status.REJECTED, actor="agent", actor_type=Actor.AGENT)
    with pytest.raises(InvalidTransition):  # Agent 通过必须有证据
        transition(session, "BX1", Status.APPROVED, actor="agent", actor_type=Actor.AGENT, reason="合规")
    transition(session, "BX1", Status.PENDING_HUMAN, actor="agent", actor_type=Actor.AGENT, reason="金额字段置信度低")
    with pytest.raises(InvalidTransition):  # 转人工后只有人能做决定
        transition(session, "BX1", Status.APPROVED, actor="agent", actor_type=Actor.AGENT, reason="x", evidence=[1])
    transition(session, "BX1", Status.APPROVED, actor="李审核", actor_type=Actor.HUMAN, reason="人工核对无误")
    assert status(session) == "approved"


def test_expected_from_conflict(session):
    transition(session, "BX1", Status.IN_REVIEW, actor="agent", actor_type=Actor.AGENT)
    with pytest.raises(ConcurrentUpdate):
        transition(session, "BX1", Status.REJECTED, actor="agent", actor_type=Actor.AGENT, reason="x",
                   expected_from=Status.SUBMITTED)


def test_materials_resubmit_loop(session):
    transition(session, "BX1", Status.IN_REVIEW, actor="agent", actor_type=Actor.AGENT)
    transition(session, "BX1", Status.PENDING_MATERIALS, actor="agent", actor_type=Actor.AGENT, reason="缺水单")
    with pytest.raises(InvalidTransition):
        transition(session, "BX1", Status.SUBMITTED, actor="agent", actor_type=Actor.AGENT)
    transition(session, "BX1", Status.SUBMITTED, actor="张三", actor_type=Actor.EMPLOYEE)
    assert status(session) == "submitted"
