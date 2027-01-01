"""工作台里的自进化：经验库、人工复核后的学习任务、预置与回滚。

回放样本：演示库里没有真实的历史复核记录，这里用数据流 448 张单据的标准答案当作“以往的人工复核结论”，
它们的附件内容用单据真值（相当于识别结果已经人工核对过）。审核员在工作台里给出的复核结论也会加入回放样本。

预置两种经验库：
  learned  载入离线评测（evaluation.evolve，E2）从这 448 张单据的复核中学到的经验和版本记录
  empty    空经验库，只有回放样本，可以在工作台里亲手教系统一条规矩
"""
from __future__ import annotations

import datetime as dt
import json
import threading
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.materials import Doc, Field, load_context
from finaudit.audit.rules import RuleEngine
from finaudit.evolve import library as L
from finaudit.evolve.engine import ATTR_ZH, Evolver

SOURCE_RUN = "evolve-e2-rules-gt"
STATUS_ZH = {"active": "生效中", "retired": "已下线", "rejected": "未通过检验", "candidate": "候选", "hint": "文字提示"}
HISTORY_NOTE = "历史复核结论（演示数据）"


class Evolution:
    def __init__(self, store, app_parser, data: Path):
        self.store, self.app_parser, self.data = store, app_parser, data
        self._lock = threading.Lock()
        self._labels = self._gt = None
        self._hist: dict = {}
        self._hs: Session | None = None

    # ───────────── 演示数据 ─────────────
    def stream(self) -> dict[str, dict]:
        if self._labels is None:
            p = self.data / "dataset" / "labels.jsonl"
            rows = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
            self._labels = {r["claim_no"]: r for r in sorted((r for r in rows if r["split"] == "stream"),
                                                            key=lambda r: r["order"])}
        return self._labels

    def gt_parse(self, att_no: str, _path) -> Doc:
        if self._gt is None:
            p = self.data / "dataset" / "attachments_truth.jsonl"
            self._gt = {}
            for line in p.read_text(encoding="utf-8").splitlines():
                it = json.loads(line)
                self._gt[it["att_no"]] = it
        it = self._gt[att_no]
        return Doc(att_no, it["kind"], {k: Field(None if v["value"] is None else str(v["value"]), v["bbox"], "gt")
                                        for k, v in it["fields"].items()})

    def forget(self):
        """演示库重建时调用：丢掉缓存的历史单据上下文。"""
        with self._lock:
            if self._hs is not None:
                self._hs.close()
            self._hs, self._hist = None, {}

    def loader(self, session: Session):
        stream = self.stream()

        def load(no: str):
            if no in stream:
                with self._lock:
                    if no not in self._hist:
                        if self._hs is None:
                            self._hs = db.make_session_factory(self.store.engine)()
                        ctx = load_context(self._hs, no, self.gt_parse, self.data)
                        self._hist[no] = (ctx, RuleEngine(self._hs).run(ctx).items)
                    return self._hist[no]
            ctx = load_context(session, no, self.app_parser, self.data)
            return ctx, RuleEngine(session).run(ctx).items
        return load

    def warm(self):
        """后台预先载入历史单据，第一次学习时不用等。"""
        try:
            with self.store.session() as s:
                load = self.loader(s)
                for no in self.stream():
                    load(no)
        except Exception as e:  # 预热失败不影响使用
            print(f"[evolution] 预热失败：{e}")

    def ensure(self):
        with self.store.lock, self.store.session() as s:
            if s.scalar(select(func.count(db.LibraryVersion.id))):
                return
        src = self.data / "eval" / "runs" / f"{SOURCE_RUN}.db"
        self.preset("learned" if src.exists() else "empty")

    def preset(self, kind: str):
        src = self.data / "eval" / "runs" / f"{SOURCE_RUN}.db"
        if kind == "learned" and not src.exists():
            raise FileNotFoundError("还没有离线学习结果，请先运行 python -m evaluation.evolve --variant e2")
        with self.store.lock, self.store.session() as s:
            for t in (db.EvolutionEvent, db.LibraryVersion, db.Experience):
                s.execute(delete(t))
            if kind == "learned":
                eng = db.make_engine(str(src))
                with Session(eng) as o:
                    for t in (db.Experience, db.LibraryVersion, db.EvolutionEvent):
                        cols = [c.key for c in t.__table__.columns]
                        for row in o.scalars(select(t).order_by(t.id)):
                            s.add(t(**{c: getattr(row, c) for c in cols}))
                eng.dispose()
            else:
                now = dt.datetime.now()
                for no, l in self.stream().items():
                    s.add(db.EvolutionEvent(claim_no=no, system_decision=l["expected_outcome"],
                                            final_decision=l["expected_outcome"], comment="", fired=[],
                                            outcome=HISTORY_NOTE, created_at=now))
                s.flush()
                L.snapshot(s, "初始：空经验库", len(self.stream()))
            s.commit()

    # ───────────── 学习任务 ─────────────
    def learn(self, llm, claim_no: str, result: dict, final: str, comment: str, on, hint: str | None = None) -> db.EvolutionEvent:
        with self.store.lock, Session(self.store.engine, expire_on_commit=False) as s:
            n = s.scalar(select(func.count(db.EvolutionEvent.id))) or 0
            ev = Evolver(llm, self.loader(s), on=on).on_feedback(s, claim_no, result, final, comment, processed=n + 1, hint=hint)
            s.commit()
            return ev

    # ───────────── 页面数据 ─────────────
    def overview(self, claim_no_of_title) -> dict:
        with self.store.session() as s:
            exps = s.scalars(select(db.Experience).order_by(db.Experience.id)).all()
            versions = s.scalars(select(db.LibraryVersion).order_by(db.LibraryVersion.id.desc())).all()
            events = s.scalars(select(db.EvolutionEvent).order_by(db.EvolutionEvent.id)).all()
            titles = claim_no_of_title(s, {no for e in exps for no in e.source_cases or []})
            changed = [e for e in events if e.system_decision != e.final_decision or e.fired]
            stream = self.stream()
            return {
                "version": versions[0].id if versions else 0,
                "cases": len({e.claim_no for e in events}),
                "history_cases": sum(1 for no in {e.claim_no for e in events} if no in stream),
                "corrections": sum(e.system_decision != e.final_decision for e in events),
                "experiences": [self.exp_view(e, titles) for e in exps],
                "versions": [{"version": v.id, "note": v.note, "active": len(v.snapshot), "processed": v.processed,
                              "codes": [x["code"] for x in v.snapshot], "at": str(v.created_at)[:16]} for v in versions],
                "events": [self.event_view(e, stream) for e in reversed(changed[-40:])],
            }

    @staticmethod
    def exp_view(e: db.Experience, titles: dict) -> dict:
        rep = e.replay or {}
        return {"code": e.code, "version": e.version, "status": e.status, "status_zh": STATUS_ZH.get(e.status, e.status),
                "title": e.title, "condition": e.condition, "action": e.action, "subtypes": e.subtypes,
                "check": e.check, "applied": e.applied, "helped": e.helped, "hurt": e.hurt,
                "source_cases": [{"claim_no": no, "title": titles.get(no, "")} for no in e.source_cases or []],
                "replay": {k: (len(v) if isinstance(v, list) else v) for k, v in rep.items() if k != "fired_cases"},
                "history": e.history or [], "created_at": str(e.created_at)[:16], "updated_at": str(e.updated_at)[:16]}

    @staticmethod
    def event_view(e: db.EvolutionEvent, stream: dict) -> dict:
        return {"claim_no": e.claim_no, "history": e.claim_no in stream, "system": e.system_decision,
                "final": e.final_decision, "comment": e.comment, "fired": e.fired, "attribution": e.attribution,
                "attribution_zh": ATTR_ZH.get(e.attribution or "", ""), "outcome": e.outcome, "at": str(e.created_at)[:16]}

    def set_status(self, code: str, status: str):
        with self.store.lock, self.store.session() as s:
            e = s.scalar(select(db.Experience).where(db.Experience.code == code))
            if e is None:
                raise KeyError(code)
            if status == "active" and e.status not in (L.RETIRED,):
                raise ValueError("只有已下线的经验可以恢复")
            if status == "retired" and e.status != L.ACTIVE:
                raise ValueError("只有生效中的经验可以下线")
            e.status, e.updated_at = status, dt.datetime.now()
            s.flush()
            n = s.scalar(select(func.count(db.EvolutionEvent.id))) or 0
            L.snapshot(s, f"人工{'恢复' if status == 'active' else '下线'} {code}「{e.title}」", n)
            s.commit()

    def rollback(self, version: int):
        with self.store.lock, self.store.session() as s:
            n = s.scalar(select(func.count(db.EvolutionEvent.id))) or 0
            L.rollback(s, version, n)
            s.commit()

    def active(self, s: Session) -> list[L.Exp]:
        return L.load(s)
