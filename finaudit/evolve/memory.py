"""E1 直接记忆（对照组）：把人工纠正原样存下来，审核时检索同类型的相似案例，交给决策 Agent 参考。

不归因、不提炼、不验证。用来和 E2 比较：直接把个例当参考，会不会把个例泛化到不该用的地方。
"""
from __future__ import annotations

import datetime as dt
import threading
import zlib

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.agents import claim_summary
from finaudit.audit.materials import ClaimContext


def case_text(ctx: ClaimContext) -> str:
    c = ctx.claim
    return claim_summary(ctx).replace(f"单据 {c.claim_no}：", "单据：")


class CaseMemory:
    def __init__(self, k: int = 3):
        self.k = k
        self._vec: dict[int, np.ndarray] = {}
        self._enc = None
        self._lock = threading.Lock()  # 评测时多个线程同时检索

    def _encode(self, texts: list[str]) -> np.ndarray:
        if self._enc is None:
            from finaudit.kb.policy import get_kb
            kb = get_kb()
            self._enc = kb.dense.encode if kb.dense is not None else False
        if self._enc:
            return np.asarray(self._enc(texts))
        out = []  # 没有向量模型时用字符二元组
        for t in texts:
            v = np.zeros(4096)
            for a, b in zip(t, t[1:]):
                v[zlib.crc32((a + b).encode()) % 4096] += 1
            out.append(v / (np.linalg.norm(v) or 1))
        return np.asarray(out)

    def add(self, session: Session, ctx: ClaimContext, decision: str, comment: str):
        session.add(db.CaseMemory(claim_no=ctx.claim.claim_no, subtype=ctx.claim.subtype, summary=case_text(ctx),
                                  decision=decision, comment=comment, created_at=dt.datetime.now()))
        session.flush()

    def retrieve(self, session: Session, ctx: ClaimContext) -> list[dict]:
        with self._lock:
            return self._retrieve(session, ctx)

    def _retrieve(self, session: Session, ctx: ClaimContext) -> list[dict]:
        rows = list(session.scalars(select(db.CaseMemory).where(db.CaseMemory.subtype == ctx.claim.subtype,
                                                                db.CaseMemory.claim_no != ctx.claim.claim_no)))
        if not rows:
            return []
        need = [r for r in rows if r.id not in self._vec]
        if need:
            for r, v in zip(need, self._encode([r.summary for r in need])):
                self._vec[r.id] = v
        q = self._encode([case_text(ctx)])[0]
        scored = sorted(rows, key=lambda r: -float(self._vec[r.id] @ q))[:self.k]
        return [{"id": f"CASE-{r.id}", "summary": r.summary, "decision": r.decision, "comment": r.comment}
                for r in scored]

