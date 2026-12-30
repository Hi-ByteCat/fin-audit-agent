"""经验库：读取生效的经验、把经验当作核验项加进工作底稿、版本快照与回滚。"""
from __future__ import annotations

import datetime as dt
from dataclasses import asdict, dataclass

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.materials import ClaimContext
from finaudit.audit.worksheet import FAIL, PASS, UNCERTAIN, CheckItem, Worksheet

from .expr import evaluate

ACTIVE, CANDIDATE, RETIRED, REJECTED, HINT = "active", "candidate", "retired", "rejected", "hint"


@dataclass
class Exp:
    """经验的只读副本，审核和回放时用，不依赖数据库会话。"""
    code: str
    version: int
    title: str
    condition: str
    action: str
    subtypes: list
    check: str | None
    status: str = ACTIVE

    @classmethod
    def of(cls, e: db.Experience) -> "Exp":
        return cls(e.code, e.version, e.title, e.condition, e.action, list(e.subtypes), e.check, e.status)


def load(session: Session, statuses=(ACTIVE,)) -> list[Exp]:
    return [Exp.of(e) for e in session.scalars(select(db.Experience).where(db.Experience.status.in_(statuses))
                                               .order_by(db.Experience.id))]


def apply(ctx: ClaimContext, ws: Worksheet, exps: list[Exp]):
    """把适用于本单类型的可执行经验当作核验项求值，结果写进底稿（依据记为“经验 EXP-xxx”）。"""
    for e in exps:
        if not e.check or ctx.claim.subtype not in e.subtypes:
            continue
        res, uses = evaluate(e.check, ctx)
        ev = []
        for d, name in uses:
            ev += [x for x in d.evidence(name) if x not in ev]
        if res is None:
            status, detail = UNCERTAIN, f"{e.condition}（所需内容读不清，无法判断）"
        elif res:
            status, detail = FAIL, e.condition
        else:
            status, detail = PASS, ""
        ws.add(CheckItem(e.code, e.title, f"经验 {e.code}", e.action, status, detail, ev[:8], source="experience"))


def next_code(session: Session) -> str:
    n = session.scalar(select(func.count(db.Experience.id))) or 0
    return f"EXP-{n + 1:03d}"


def snapshot(session: Session, note: str, processed: int = 0) -> db.LibraryVersion:
    rows = session.scalars(select(db.Experience).where(db.Experience.status == ACTIVE).order_by(db.Experience.id))
    v = db.LibraryVersion(note=note, processed=processed,
                          snapshot=[asdict(Exp.of(e)) for e in rows], created_at=dt.datetime.now())
    session.add(v)
    session.flush()
    return v


def current_version(session: Session) -> int:
    return session.scalar(select(func.max(db.LibraryVersion.id))) or 0


def rollback(session: Session, version: int, processed: int = 0) -> db.LibraryVersion:
    """把经验库恢复到第 version 版：快照里的经验恢复成当时的版本并生效，其余生效中的经验下线。"""
    snap = session.get(db.LibraryVersion, version)
    if snap is None:
        raise KeyError(version)
    keep = {x["code"]: x for x in snap.snapshot}
    now = dt.datetime.now()
    for e in session.scalars(select(db.Experience)):
        x = keep.get(e.code)
        if x is None:
            if e.status == ACTIVE:
                e.status, e.updated_at = RETIRED, now
            continue
        if (e.check, e.title, e.condition, e.action, list(e.subtypes)) != (
                x["check"], x["title"], x["condition"], x["action"], x["subtypes"]):
            e.history = list(e.history or []) + [_hist(e, f"回滚到经验库第 {version} 版")]
            e.title, e.condition, e.action, e.subtypes, e.check = (
                x["title"], x["condition"], x["action"], x["subtypes"], x["check"])
            e.version += 1
        e.status, e.updated_at = ACTIVE, now
    session.flush()
    return snapshot(session, f"回滚到第 {version} 版", processed)


def _hist(e: db.Experience, why: str) -> dict:
    return {"version": e.version, "title": e.title, "condition": e.condition, "check": e.check,
            "subtypes": list(e.subtypes), "status": e.status, "why": why, "until": dt.datetime.now().isoformat(" ", "seconds")}
