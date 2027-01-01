"""审单工作台后端。

- 使用独立的演示库 data/app.db（首次启动时从 data/finaudit.db 复制），演示操作不影响评测数据，可随时重置。
- 审核在后台线程中执行，过程经 SSE 实时推送；审核动作和人工结论经状态机串行写入。
- 预置单据的附件用缓存的视觉模型识别结果；上传的票据现场识别（见 intake.py）。
- 页面上显示的文字经 humanize.py 翻成财务说法；原始结果仍随接口返回，供“技术详情”查看。
- 审核时把经验库中生效的经验当作核验项；人工复核后在后台学习（见 evolution.py），过程同样经 SSE 推送。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import shutil
import threading
import time
import uuid
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field as PField
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.agents import KIND_ZH, SUBTYPE_ZH
from finaudit.audit.materials import INVOICE_KINDS, Doc, Field, d2_parser, load_context
from finaudit.audit.pipeline import TO_STATUS, apply_decision, register_invoices, review_claim
from finaudit.llm import load_env
from finaudit.workflow import Actor, Status, WorkflowError, transition

from finaudit.evolve import library as L

from . import humanize as H
from .evolution import Evolution
from .intake import Intake, quick_checks, suggest_line, vlm_online

ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data"
SOURCE_DB = DATA / "finaudit.db"
APP_DB = Path(os.getenv("FINAUDIT_APP_DB", DATA / "app.db"))  # 测试时指向临时文件
WEB_DIST = ROOT / "web" / "dist"
STATUS_ZH = {"draft": "草稿", "submitted": "待初审", "in_review": "初审中", "approved": "已通过", "rejected": "已驳回",
             "pending_materials": "待补材料", "pending_human": "待复核", "pending_confirm": "待确认", "paid": "已付款"}
MODE_ZH = {"agent": "智能初审", "rules": "规则初审", "llm_only": "仅大模型"}
AGREE = "同意初审建议"
SUBJECT = {"travel": "差旅费", "office": "办公费", "entertain": "业务招待费", "meeting": "会议费", "telecom": "通讯费",
           "taxi": "交通费"}
MAX_CONCURRENT = 2


# ───────────────────────── 存储 ─────────────────────────
class Store:
    def __init__(self):
        self.lock = threading.Lock()  # SQLite 单写者：所有写操作串行
        self.engine = None
        self.open()

    def open(self):
        if not APP_DB.exists():
            if not SOURCE_DB.exists():
                raise RuntimeError("没有找到 data/finaudit.db，请先运行 python -m datagen.build")
            shutil.copy(SOURCE_DB, APP_DB)
        self.engine = db.make_engine(str(APP_DB))
        db.Base.metadata.create_all(self.engine)  # 补建新增的表（审核记录、人工复核）

    def reset(self):
        with self.lock:
            self.engine.dispose()
            APP_DB.unlink(missing_ok=True)
            self.open()

    def session(self) -> Session:
        return Session(self.engine)


store = Store()
intake = Intake(DATA)
POOL = ThreadPoolExecutor(max_workers=4)  # 上传票据并行识别


def claim_no_of(claim_id: int) -> str | None:
    with store.session() as s:
        c = s.get(db.Claim, claim_id)
        return c.claim_no if c else None


# ───────────────────────── 附件解析结果 ─────────────────────────
@lru_cache(maxsize=1)
def extractor():
    from finaudit.docai.extract import Extractor
    from finaudit.docai.ocr import OCR
    return Extractor(None, OCR(DATA / "cache" / "ocr"), DATA / "cache")


def parsed(att_no: str) -> bool:
    if att_no.startswith("UP"):
        return intake.parsed(att_no)
    return (DATA / "cache" / "d1" / f"{att_no}.json").exists() and (DATA / "cache" / "ocr" / f"{att_no}.json").exists()


@lru_cache(maxsize=4096)
def parse_doc(att_no: str, path: str) -> Doc:
    if att_no.startswith("UP"):
        return intake.doc(att_no)
    return d2_parser(extractor())(att_no, Path(path))


def cached_parser(att_no: str, path: Path) -> Doc:
    if not parsed(att_no):
        raise RuntimeError(f"附件 {att_no} 还没有识别结果")
    d = parse_doc(att_no, str(path))
    return Doc(d.att_no, d.kind, {k: Field(f.value, f.bbox, f.conf) for k, f in d.fields.items()})  # 副本：审核可能更正字段


EVO = Evolution(store, cached_parser, DATA)


@lru_cache(maxsize=4096)
def image_size(path: str) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def doc_fields(d: Doc) -> list[dict]:
    return [{"name": k, "label": H.field_label(k, d.kind), "value": f.value, "bbox": f.bbox, "conf": f.conf,
             "conf_zh": H.CONF_ZH.get(f.conf, f.conf)} for k, f in d.fields.items() if f.value not in (None, "")]


def upload_view(r: dict) -> dict:
    d = intake.doc(r["att_no"])
    return {"att_no": r["att_no"], "url": f"/api/uploads/{r['att_no']}/image", "width": r["width"], "height": r["height"],
            "parsed": True, "kind": d.kind, "kind_label": KIND_ZH.get(d.kind, d.kind), "fields": doc_fields(d),
            "method": r["method"], "seconds": r["seconds"]}


# ───────────────────────── 审核任务 ─────────────────────────
class EventList(list):
    """append 时同时推送给订阅者的列表，作为审核过程记录传给流水线。"""

    def __init__(self, job: "Job"):
        super().__init__()
        self.job = job

    def append(self, x):
        super().append(x)
        self.job.emit(x)


class Job:
    def __init__(self, claim_no: str, mode: str):
        self.id = uuid.uuid4().hex[:12]
        self.claim_no, self.mode = claim_no, mode
        self.events: list[dict] = []
        self.done = False
        self.cond = threading.Condition()
        self.created = time.time()

    def emit(self, ev: dict):
        ev = jsonable(ev)
        ev["zh"] = H.narrate(ev, claim_no_of)
        with self.cond:
            self.events.append(ev)
            self.cond.notify_all()

    def finish(self, ev: dict):
        ev = jsonable(ev)
        ev["zh"] = H.narrate(ev, claim_no_of)
        with self.cond:
            self.events.append(ev)
            self.done = True
            self.cond.notify_all()


JOBS: dict[str, Job] = {}
SLOTS = threading.Semaphore(MAX_CONCURRENT)
_agents = None
_agents_lock = threading.Lock()


def jsonable(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=str))


def llm_configured() -> bool:
    return bool(load_env().get("LLM_API_KEY"))


def get_agents():
    global _agents
    with _agents_lock:
        if _agents is None:
            from finaudit.audit.agents import Agents
            _agents = Agents()
        return _agents


def run_job(job: Job):
    with SLOTS:
        try:
            agents = get_agents() if job.mode == "agent" else None
            trace = EventList(job)
            with store.session() as s:
                r, ctx = review_claim(s, job.claim_no, cached_parser, DATA, job.mode, agents, trace=trace,
                                      experiences=L.load(s))
            with store.lock, store.session() as s:
                apply_decision(s, ctx, r["decision"], r["reason"], r["evidence"], actor=f"finaudit-{job.mode}", confirm=True)
                rec = db.ReviewRecord(claim_id=ctx.claim.id, mode=job.mode, decision=r["decision"], reason=r["reason"],
                                      worksheet=jsonable(r["worksheet"]), trace=jsonable(list(trace)),
                                      usage=jsonable(r["usage"]), seconds=r["seconds"])
                s.add(rec)
                s.commit()
                rid = rec.id
            status = Status.PENDING_HUMAN if r["decision"] == "escalate" else Status.PENDING_CONFIRM
            job.finish({"type": "done", "review_id": rid, "decision": r["decision"],
                        "status": status.value, "seconds": r["seconds"]})
        except Exception as e:  # 失败时单据状态不变（审核动作在最后一步才写入）
            job.finish({"type": "error", "message": f"{type(e).__name__}: {e}"})


def running_jobs() -> dict[str, str]:
    return {j.claim_no: j.id for j in JOBS.values() if not j.done and j.mode != "evolve"}


def get_llm():
    if _agents is not None:
        return _agents.llm
    from finaudit.llm import LLM
    return LLM()


def run_evolve(job: Job, result: dict, final: str, comment: str, hint: str | None = None):
    """人工复核之后：监控经验效果；结论被改时归因、提炼、回放验证。"""
    try:
        ev = EVO.learn(get_llm(), job.claim_no, result, final, comment,
                       on=lambda kind, **kw: job.emit({"type": "evolve", "kind": kind, **kw}), hint=hint)
        job.finish({"type": "evolve_done", "outcome": ev.outcome, "attribution": ev.attribution,
                    "consistent": ev.system_decision == ev.final_decision})
    except Exception as e:
        job.finish({"type": "error", "message": f"学习失败：{type(e).__name__}: {e}"})


@asynccontextmanager
async def lifespan(_app):
    EVO.ensure()
    if not os.getenv("FINAUDIT_NO_WARMUP"):
        if llm_configured():  # 后台预加载检索模型（CPU 上约半分钟），第一次审核不用等
            threading.Thread(target=get_agents, daemon=True).start()
        threading.Thread(target=EVO.warm, daemon=True).start()
    yield


app = FastAPI(title="FinAudit Agent", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)


# ───────────────────────── 公共 ─────────────────────────
def claim_or_404(s: Session, claim_no: str) -> db.Claim:
    c = s.scalar(select(db.Claim).where(db.Claim.claim_no == claim_no, db.Claim.is_history.is_(False)))
    if c is None:
        raise HTTPException(404, "没有这张单据")
    return c


def reviewable(c: db.Claim) -> bool:
    return all(parsed(a.att_no) for a in c.attachments)


def latest_reviews(s: Session, claim_ids: list[int]) -> dict[int, db.ReviewRecord]:
    if not claim_ids:
        return {}
    sub = (select(db.ReviewRecord.claim_id, func.max(db.ReviewRecord.id).label("rid"))
           .where(db.ReviewRecord.claim_id.in_(claim_ids)).group_by(db.ReviewRecord.claim_id).subquery())
    rows = s.execute(select(db.ReviewRecord).join(sub, db.ReviewRecord.id == sub.c.rid)).scalars()
    return {r.claim_id: r for r in rows}


def short(text: str, n: int = 80) -> str:
    text = text.replace("\n", " ")
    return text if len(text) <= n else text[:n] + "…"


def actor_zh(actor: str, actor_type: str) -> str:
    if actor.startswith("finaudit-"):
        return MODE_ZH.get(actor.removeprefix("finaudit-"), "智能初审")
    return {"human": f"{actor}（人工）", "system": actor}.get(actor_type, actor)


@app.get("/api/health")
def health():
    return {"ok": True, "llm": llm_configured(), "agents_ready": _agents is not None, "vlm": vlm_online()}


# ───────────────────────── 工作台首页 ─────────────────────────
def risk_of(c: db.Claim, r: db.ReviewRecord | None) -> tuple[str, list[str]]:
    """风险等级：高风险的单据不能批量通过，必须打开看原票。"""
    items = ((r.worksheet or {}).get("items") or []) if r else []
    high, mid = [], []
    if c.total_amount >= 20000:
        high.append("金额在 2 万元以上")
    if any(i["status"] == "uncertain" for i in items):
        high.append("有内容识别不清，需要看原票")
    if any(i["code"].startswith("LLM_") and i["status"] != "pass" for i in items):
        high.append("发现制度条款以外的问题")
    if c.total_amount >= 5000:
        mid.append("金额在 5000 元以上")
    if any(i.get("highlight") and i.get("source") == "rule+tool" for i in items):
        mid.append("系统更正过识别内容")
    return ("high", high) if high else ("medium", mid) if mid else ("low", [])


def dept_names(s: Session) -> dict:
    return dict(s.execute(select(db.Employee.id, db.Department.name)
                          .join(db.Department, db.Employee.department_id == db.Department.id)).all())


def claim_brief(s: Session, c: db.Claim, r: db.ReviewRecord | None, depts: dict) -> dict:
    e = s.get(db.Employee, c.employee_id)
    level, why = risk_of(c, r)
    return {"claim_no": c.claim_no, "title": c.title, "subtype_label": SUBTYPE_ZH.get(c.subtype),
            "employee": e.name, "department": depts.get(e.id), "total": c.total_amount,
            "submit_date": str(c.submit_date), "status": c.status, "attachments": len(c.attachments),
            "decision": r.decision if r else None, "mode": MODE_ZH.get(r.mode) if r else None,
            "reason": H.headline(r.decision, r.worksheet, r.reason, claim_no_of) if r else "",
            "reviewed_at": str(r.created_at)[:19] if r else "", "risk": level, "risk_why": why}


@app.get("/api/home")
def home():
    """我的待办：初审给出建议后，按“该怎么处理”分组。"""
    with store.session() as s:
        claims = [c for c in s.scalars(select(db.Claim).where(db.Claim.is_history.is_(False))) if reviewable(c)]
        by = Counter(c.status for c in claims)
        today = dt.datetime.combine(dt.date.today(), dt.time())
        todo = [c for c in claims if c.status in (Status.PENDING_HUMAN.value, Status.PENDING_CONFIRM.value)]
        last = latest_reviews(s, [c.id for c in todo])
        depts = dept_names(s)
        groups = {"review": [], "approve": [], "return": []}
        for c in sorted(todo, key=lambda c: -(last[c.id].id if c.id in last else 0)):
            r = last.get(c.id)
            key = ("review" if c.status == Status.PENDING_HUMAN.value
                   else "approve" if r and r.decision == "approve" else "return")
            groups[key].append(claim_brief(s, c, r, depts))
        today_recs = s.scalars(select(db.ReviewRecord).where(db.ReviewRecord.created_at >= today)).all()
        return {"unreviewed": by.get(Status.SUBMITTED.value, 0), "groups": groups,
                "today_reviews": len(today_recs),
                "avg_seconds": round(sum(r.seconds for r in today_recs) / len(today_recs), 1) if today_recs else None,
                "today_confirmed": s.scalar(select(func.count(db.HumanReview.id))
                                            .where(db.HumanReview.created_at >= today)) or 0,
                "done": sum(by.get(k, 0) for k in ("approved", "rejected", "pending_materials")),
                "running": len(running_jobs()), "llm": llm_configured()}


@app.get("/api/ops")
def ops():
    """运营看板：从演示库实时统计处理量、建议采纳率、拦截金额、常见问题和各部门情况。"""
    with store.session() as s:
        claims = [c for c in s.scalars(select(db.Claim).where(db.Claim.is_history.is_(False))) if reviewable(c)]
        by = Counter(c.status for c in claims)
        last = latest_reviews(s, [c.id for c in claims])
        depts = dept_names(s)
        hrs = s.scalars(select(db.HumanReview).where(db.HumanReview.changed_status.is_(True))).all()
        judged = [h for h in hrs if h.agent_decision and h.agent_decision != "escalate"]
        agree = sum(h.agent_decision == h.human_decision for h in judged)
        reasons = Counter()
        for r in last.values():
            items = (r.worksheet or {}).get("items") or []
            bad = sorted([i for i in items if i["status"] == "fail"], key=lambda i: i["code"].startswith("LLM_"))
            for t in H.dedup_titles([H.llm_title(i) for i in bad]):
                reasons[t] += 1

        def amount(st):
            return round(sum(c.total_amount for c in claims if c.status in st), 2)

        dept = {}
        for c in claims:
            d = dept.setdefault(depts.get(c.employee_id) or "—", Counter())
            d["total"] += 1
            d[c.status] += 1
        modes = {}
        for r in s.scalars(select(db.ReviewRecord)).all():
            m = modes.setdefault(MODE_ZH.get(r.mode, r.mode), [0, 0.0])
            m[0] += 1
            m[1] += r.seconds
        exps = s.scalars(select(db.Experience).where(db.Experience.status == L.ACTIVE)).all()
        return {
            "claims": len(claims), "reviewed": sum(1 for c in claims if c.id in last),
            "unreviewed": by.get(Status.SUBMITTED.value, 0),
            "suggestions": [[H.DECISION_ZH.get(k, k), v] for k, v in Counter(r.decision for r in last.values()).most_common()],
            "confirmed": len(hrs), "adoption": round(agree / len(judged), 4) if judged else None, "judged": len(judged),
            "approved_amount": amount({"approved"}), "blocked_amount": amount({"rejected", "pending_materials"}),
            "pending_amount": amount({"pending_confirm", "pending_human"}),
            "reasons": reasons.most_common(8),
            "departments": sorted(({"name": k, "total": v["total"], "approved": v["approved"],
                                    "returned": v["rejected"] + v["pending_materials"],
                                    "pending": v["pending_confirm"] + v["pending_human"], "unreviewed": v["submitted"]}
                                   for k, v in dept.items()), key=lambda x: -x["total"]),
            "modes": [{"mode": k, "count": n, "avg_seconds": round(t / n, 1)} for k, (n, t) in modes.items()],
            "experiences": {"active": len(exps), "applied": sum(e.applied for e in exps),
                            "helped": sum(e.helped for e in exps), "hurt": sum(e.hurt for e in exps)},
        }


@app.get("/api/metrics")
def metrics():
    """系统效果页：离线评测结果（只读评测输出文件）。"""
    evals = []
    for tag, label in (("rules-gt", "规则引擎 + 单据真实内容（理论上限）"), ("rules-d0l", "规则引擎 + OCR 文字识别"),
                       ("rules-d2", "规则引擎 + 视觉模型识别"), ("agent-d2-v3", "智能初审（规则 + 大模型）+ 视觉模型识别")):
        p = DATA / "eval" / "runs" / f"{tag}.json"
        if p.exists():
            m = json.loads(p.read_text(encoding="utf-8"))
            evals.append({"tag": tag, "label": label,
                          "written": {k: v for k, v in m["written"].items() if k != "confusion"},
                          "all": {k: v for k, v in m["all"].items() if k != "confusion"},
                          "llm_calls_per_claim": m["llm_calls_per_claim"], "tokens_per_claim": m["tokens_per_claim"],
                          "seconds_per_claim": m["seconds_per_claim"], "injection": m.get("injection")})
    return {"evals": evals, "evolution": evolution_runs()}


EVOLVE_RUNS = [  # (评测输出名, 页面上的名字, 说明)
    ("evolve-e2-rules-gt", "受控进化", "审核员的结论都正确"),
    ("evolve-e1-agent-gt", "直接记忆（对照）", "纠正原样存进案例库，审核时检索相似案例给大模型参考"),
    ("evolve-e2-noise10", "受控进化，审核员 10% 判错", "应通过的单据有 10% 被审核员按个人要求退回"),
    ("evolve-e2-noise10-nogate", "去掉回放验证", "同样 10% 判错；候选经验只要对触发它的单据成立就生效"),
    ("evolve-e2-noise10-nogate-noretire", "去掉回放验证和自动下线", "同样 10% 判错；错的经验一直留着"),
]


def evolution_runs() -> list[dict]:
    """自进化评测（evaluation.evolve）的学习曲线。不进化（E0）就是第 0 个检查点的水平。"""
    out = []
    for tag, label, desc in EVOLVE_RUNS:
        p = DATA / "eval" / "runs" / f"{tag}.json"
        if not p.exists():
            continue
        m = json.loads(p.read_text(encoding="utf-8"))
        keys = ("accuracy", "false_approve_rate", "false_reject_rate", "hidden_caught")
        points = [{"x": c["processed"], "active": c.get("active"),
                   **{sp: {k: c[sp][k] for k in keys} | {"hidden_by_rule": c[sp].get("hidden_by_rule")}
                      for sp in ("test", "hidden_test") if sp in c}} for c in m["curve"]]
        st = Counter(e["status"] for e in m.get("experiences", []))
        out.append({"tag": tag, "label": label, "desc": desc, "mode": m["eval_mode"], "points": points,
                    "stream": m["stream"], "stream_errors": m["stream_errors"], "noisy": m.get("stream_noisy"),
                    "experiences": dict(st), "llm_calls": m.get("evolve_calls"),
                    "tokens": (m.get("evolve_tokens") or 0) + (m.get("stream_tokens") or 0)})
    return out


# ───────────────────────── 单据 ─────────────────────────
@app.get("/api/departments")
def departments():
    with store.session() as s:
        return [d.name for d in s.scalars(select(db.Department).order_by(db.Department.id))]


SORTS = {"date_desc": (db.Claim.submit_date.desc(), db.Claim.id.desc()), "date_asc": (db.Claim.submit_date, db.Claim.id),
         "amount_desc": (db.Claim.total_amount.desc(),), "amount_asc": (db.Claim.total_amount,)}


@app.get("/api/claims")
def list_claims(status: str | None = None, subtype: str | None = None, q: str | None = None, dept: str | None = None,
                sort: str = "date_desc", page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
    with store.session() as s:
        stmt = (select(db.Claim, db.Employee, db.Department)
                .join(db.Employee, db.Claim.employee_id == db.Employee.id)
                .join(db.Department, db.Employee.department_id == db.Department.id)
                .where(db.Claim.is_history.is_(False)).order_by(*SORTS.get(sort, SORTS["date_desc"])))
        if dept:
            stmt = stmt.where(db.Department.name == dept)
        if status:
            stmt = stmt.where(db.Claim.status == status)
        if subtype:
            stmt = stmt.where(db.Claim.subtype == subtype)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(db.Claim.claim_no.like(like) | db.Claim.title.like(like) | db.Employee.name.like(like))
        rows = [r for r in s.execute(stmt).all() if reviewable(r[0])]
        total = len(rows)
        rows = rows[(page - 1) * size: page * size]
        last = latest_reviews(s, [c.id for c, _, _ in rows])
        run = running_jobs()
        items = []
        for c, e, d in rows:
            r = last.get(c.id)
            items.append({"claim_no": c.claim_no, "subtype": c.subtype, "subtype_label": SUBTYPE_ZH.get(c.subtype),
                          "title": c.title, "employee": e.name, "department": d.name, "total": c.total_amount,
                          "submit_date": str(c.submit_date), "status": c.status, "status_label": STATUS_ZH.get(c.status),
                          "attachments": len(c.attachments), "uploaded": any(a.att_no.startswith("UP") for a in c.attachments),
                          "running": c.claim_no in run,
                          "last_decision": r.decision if r else None, "last_mode": MODE_ZH.get(r.mode) if r else None,
                          "last_reason": H.headline(r.decision, r.worksheet, r.reason, claim_no_of) if r else None,
                          "risk": risk_of(c, r)[0] if r else None})
        return {"total": total, "items": items}


@app.get("/api/claims/{claim_no}")
def claim_detail(claim_no: str):
    with store.session() as s:
        c = claim_or_404(s, claim_no)
        e = s.get(db.Employee, c.employee_id)
        dept = s.get(db.Department, e.department_id)
        out = {"claim_no": c.claim_no, "claim_type": c.claim_type, "subtype": c.subtype,
               "subtype_label": SUBTYPE_ZH.get(c.subtype), "title": c.title, "submit_date": str(c.submit_date),
               "total": c.total_amount, "budget_subject": c.budget_subject, "status": c.status,
               "status_label": STATUS_ZH.get(c.status), "version": c.version, "trip": c.trip,
               "payment_stage": c.payment_stage, "reviewable": reviewable(c),
               "employee": {"name": e.name, "emp_no": e.emp_no, "grade": e.grade, "title": e.title,
                            "department": dept.name, "base_city": e.base_city},
               "lines": [{"category": l.category, "description": l.description, "amount": l.amount,
                          "date": str(l.occurred_date) if l.occurred_date else None, "days": l.days,
                          "attachment_no": l.attachment_no} for l in c.lines]}
        if c.contract_id:
            k = s.get(db.Contract, c.contract_id)
            sup = s.get(db.Supplier, k.supplier_id)
            pays = s.scalars(select(db.Payment).where(db.Payment.contract_id == k.id)).all()
            out["contract"] = {"contract_no": k.contract_no, "title": k.title, "supplier": sup.name,
                               "supplier_tax_id": sup.tax_id, "total": k.total_amount, "signed_date": str(k.signed_date),
                               "payment_terms": k.payment_terms,
                               "payments": [{"stage": p.stage, "amount": p.amount, "date": str(p.paid_date)} for p in pays]}
        atts = []
        for a in c.attachments:
            path = DATA / a.file_path
            w, h = image_size(str(path))
            item = {"att_no": a.att_no, "url": f"/api/attachments/{a.att_no}/image", "width": w, "height": h,
                    "parsed": parsed(a.att_no), "kind": None, "kind_label": "未识别", "fields": []}
            if item["parsed"]:
                d = parse_doc(a.att_no, str(path))
                item["kind"], item["kind_label"], item["fields"] = d.kind, KIND_ZH.get(d.kind, d.kind), doc_fields(d)
            atts.append(item)
        out["attachments"] = atts
        kinds = {a["att_no"]: a["kind"] for a in atts}
        reviews = s.scalars(select(db.ReviewRecord).where(db.ReviewRecord.claim_id == c.id)
                            .order_by(db.ReviewRecord.id.desc())).all()
        out["reviews"] = [{"id": r.id, "mode": r.mode, "mode_zh": MODE_ZH.get(r.mode), "decision": r.decision,
                           "decision_label": H.DECISION_ZH.get(r.decision), "reason": r.reason,
                           "reason_zh": H.text(r.reason, claim_no_of), "headline": H.headline(r.decision, r.worksheet, r.reason, claim_no_of), "worksheet": H.worksheet(r.worksheet, claim_no_of, kinds),
                           "trace": [{**ev, "zh": H.narrate(ev, claim_no_of)} for ev in r.trace], "seconds": r.seconds,
                           "llm_calls": len(r.usage), "tokens": sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0)
                                                                     for u in r.usage),
                           "created_at": str(r.created_at)} for r in reviews]
        logs = s.scalars(select(db.AuditLog).where(db.AuditLog.claim_id == c.id).order_by(db.AuditLog.id)).all()
        out["audit_logs"] = [{"from": l.from_status, "to": l.to_status, "from_label": STATUS_ZH.get(l.from_status),
                              "to_label": STATUS_ZH.get(l.to_status), "actor": l.actor, "actor_zh": actor_zh(l.actor, l.actor_type),
                              "actor_type": l.actor_type, "reason": l.reason, "at": str(l.created_at)} for l in logs]
        hr = s.scalars(select(db.HumanReview).where(db.HumanReview.claim_id == c.id).order_by(db.HumanReview.id)).all()
        out["human_reviews"] = [{"agent_decision": h.agent_decision, "human_decision": h.human_decision,
                                 "comment": h.comment, "reviewer": h.reviewer, "changed_status": h.changed_status,
                                 "at": str(h.created_at)} for h in hr]
        out["running_job"] = running_jobs().get(claim_no)
        return out


@app.get("/api/attachments/{att_no}/image")
def attachment_image(att_no: str):
    with store.session() as s:
        a = s.scalar(select(db.Attachment).where(db.Attachment.att_no == att_no))
        if a is None:
            raise HTTPException(404, "没有这个附件")
        path = (DATA / a.file_path).resolve()
    if DATA.resolve() not in path.parents or not path.exists():
        raise HTTPException(404, "附件文件不存在")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


class ReviewIn(BaseModel):
    mode: str = PField("agent", pattern="^(agent|rules)$")


@app.post("/api/claims/{claim_no}/review")
def start_review(claim_no: str, body: ReviewIn):
    with store.session() as s:
        c = claim_or_404(s, claim_no)
        if c.status != Status.SUBMITTED.value:
            raise HTTPException(409, f"单据当前状态为“{STATUS_ZH.get(c.status)}”，只有待初审的单据可以发起初审")
        if not reviewable(c):
            raise HTTPException(409, "单据附件还没有识别结果")
    if body.mode == "agent" and not llm_configured():
        raise HTTPException(409, "未配置大模型（.env 中的 LLM_API_KEY），只能使用“规则初审”")
    if claim_no in running_jobs():
        raise HTTPException(409, "这张单据正在初审")
    return {"job_id": start_job(claim_no, body.mode)}


def start_job(claim_no: str, mode: str) -> str:
    job = Job(claim_no, mode)
    JOBS[job.id] = job
    for old in [k for k, j in JOBS.items() if j.done and time.time() - j.created > 3600]:
        JOBS.pop(old, None)
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return job.id


class QueueIn(BaseModel):
    mode: str = PField("agent", pattern="^(agent|rules)$")
    n: int = PField(10, ge=1, le=50)


@app.post("/api/review-queue")
def review_queue(body: QueueIn):
    """演示环境：给最早提交、还没初审的 n 张单据发起初审（正式环境提交后自动初审）。"""
    if body.mode == "agent" and not llm_configured():
        raise HTTPException(409, "未配置大模型，只能使用“规则初审”")
    run = running_jobs()
    with store.session() as s:
        cs = s.scalars(select(db.Claim).where(db.Claim.is_history.is_(False), db.Claim.status == Status.SUBMITTED.value)
                       .order_by(db.Claim.submit_date, db.Claim.id)).all()
        nos = [c.claim_no for c in cs if reviewable(c) and c.claim_no not in run][:body.n]
    return {"jobs": {no: start_job(no, body.mode) for no in nos}}


@app.get("/api/jobs/{job_id}/events")
def job_events(job_id: str):
    job = JOBS.get(job_id)
    if job is None:
        raise HTTPException(404, "没有这个审核任务")

    def stream():
        i = 0
        while True:
            with job.cond:
                while i >= len(job.events) and not job.done:
                    if not job.cond.wait(timeout=15):
                        break
                batch, done = job.events[i:], job.done
            if not batch and not done:
                yield ": keep-alive\n\n"
                continue
            for ev in batch:
                yield f"data: {json.dumps(ev, ensure_ascii=False)}\n\n"
            i += len(batch)
            if done and i >= len(job.events):
                return

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class HumanIn(BaseModel):
    decision: str = PField(..., pattern="^(approve|reject|request_materials)$")
    comment: str = PField("", max_length=1000)
    reviewer: str = PField("审核员", min_length=1, max_length=32)
    tag: str | None = PField(None, pattern="^(misread|written_rule|missing_experience|exception)$")
    learn: bool = True


@app.post("/api/claims/{claim_no}/human")
def human_review(claim_no: str, body: HumanIn):
    """审核员下结论：待确认、待复核的单据按结论流转（经状态机）；已有结论的单据只记录意见，状态不变。

    同意初审建议时可以不写理由；结论与建议不同时必须写理由，系统从中学习。
    """
    with store.lock, store.session() as s:
        c = claim_or_404(s, claim_no)
        last = latest_reviews(s, [c.id]).get(c.id)
        cur = c.status
        changed = cur in (Status.PENDING_HUMAN.value, Status.PENDING_CONFIRM.value)
        if not changed and (last is None or cur not in (Status.APPROVED.value, Status.REJECTED.value,
                                                        Status.PENDING_MATERIALS.value)):
            raise HTTPException(409, "只有待确认、待复核的单据，或已有结论的单据，可以提交意见")
        comment = body.comment.strip()
        if not comment:
            if cur == Status.PENDING_CONFIRM.value and last and last.decision == body.decision:
                comment = AGREE
            else:
                raise HTTPException(422, "请写明理由：你的结论与初审建议不同时，系统会从理由中学习"
                                    if last and last.decision != "escalate" else "请写明判断依据")
        elif len(comment) < 2:
            raise HTTPException(422, "理由太短")
        if changed:
            try:
                transition(s, claim_no, TO_STATUS[body.decision], actor=body.reviewer, actor_type=Actor.HUMAN,
                           reason=comment, expected_from=cur)
            except WorkflowError as e:
                raise HTTPException(409, str(e))
            if body.decision == "approve":
                register_invoices(s, load_context(s, claim_no, cached_parser, DATA))
        s.add(db.HumanReview(claim_id=c.id, review_id=last.id if last else None,
                             agent_decision=last.decision if last else None, human_decision=body.decision,
                             comment=comment, reviewer=body.reviewer, changed_status=changed))
        s.commit()
        status = s.get(db.Claim, c.id).status
        result = {"decision": last.decision, "reason": last.reason, "worksheet": last.worksheet} if last else None
    job_id = None
    if result is not None and (llm_configured() or result["decision"] == body.decision):
        job = Job(claim_no, "evolve")
        JOBS[job.id] = job
        hint = body.tag if body.learn else "nolearn"
        threading.Thread(target=run_evolve, args=(job, result, body.decision, comment, hint), daemon=True).start()
        job_id = job.id
    return {"ok": True, "changed_status": changed, "status": status, "learn_job": job_id}


class ConfirmIn(BaseModel):
    claim_nos: list[str] = PField(..., min_length=1, max_length=100)
    reviewer: str = PField("审核员", min_length=1, max_length=32)


@app.post("/api/claims/confirm")
def confirm_batch(body: ConfirmIn):
    """批量确认：按初审建议处理勾选的待确认单据。"""
    done = []
    for no in dict.fromkeys(body.claim_nos):
        with store.session() as s:
            c = s.scalar(select(db.Claim).where(db.Claim.claim_no == no))
            r = latest_reviews(s, [c.id]).get(c.id) if c and c.status == Status.PENDING_CONFIRM.value else None
            high = r is not None and risk_of(c, r)[0] == "high"
        if r is None or r.decision == "escalate" or high:  # 高风险单据必须逐张打开确认
            continue
        try:
            human_review(no, HumanIn(decision=r.decision, reviewer=body.reviewer))
            done.append(no)
        except HTTPException:
            pass
    return {"ok": True, "confirmed": done}


@app.post("/api/claims/{claim_no}/reset")
def reset_claim(claim_no: str):
    """演示用：把单据恢复为待审核（保留审核记录），并撤销它登记的票号。"""
    if claim_no in running_jobs():
        raise HTTPException(409, "这张单据正在审核中")
    with store.lock, store.session() as s:
        c = claim_or_404(s, claim_no)
        if c.status == Status.SUBMITTED.value:
            return {"ok": True, "status": c.status}
        old = c.status
        s.execute(update(db.Claim).where(db.Claim.id == c.id)
                  .values(status=Status.SUBMITTED.value, version=db.Claim.version + 1))
        s.query(db.ReimbursedInvoice).filter(db.ReimbursedInvoice.claim_id == c.id).delete()
        s.add(db.AuditLog(claim_id=c.id, from_status=old, to_status=Status.SUBMITTED.value, actor="演示重置",
                          actor_type=Actor.SYSTEM.value, reason="演示环境：恢复为待审核"))
        s.commit()
        return {"ok": True, "status": Status.SUBMITTED.value}


@app.post("/api/admin/reset")
def reset_all():
    """演示用：丢弃演示库，从原始数据重新复制（新建的报销单也会清除）。"""
    if running_jobs():
        raise HTTPException(409, "有审核任务正在进行")
    EVO.forget()
    store.reset()
    parse_doc.cache_clear()
    EVO.ensure()
    return {"ok": True}


# ───────────────────────── 经验库 ─────────────────────────
def claim_titles(s: Session, nos: set) -> dict:
    if not nos:
        return {}
    return dict(s.execute(select(db.Claim.claim_no, db.Claim.title).where(db.Claim.claim_no.in_(nos))).all())


@app.get("/api/evolution")
def evolution():
    out = EVO.overview(claim_titles)
    for e in out["experiences"]:
        e["action_zh"] = H.DECISION_ZH.get(e["action"], e["action"])
        e["subtypes_zh"] = [SUBTYPE_ZH.get(x, x) for x in e["subtypes"]]
    for e in out["events"]:
        e["system_zh"], e["final_zh"] = H.DECISION_ZH.get(e["system"]), H.DECISION_ZH.get(e["final"])
    out["learning"] = [j.id for j in JOBS.values() if j.mode == "evolve" and not j.done]
    return out


class ExpStatusIn(BaseModel):
    status: str = PField(..., pattern="^(active|retired)$")


@app.post("/api/evolution/experiences/{code}/status")
def experience_status(code: str, body: ExpStatusIn):
    try:
        EVO.set_status(code, body.status)
    except KeyError:
        raise HTTPException(404, "没有这条经验")
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/evolution/rollback/{version}")
def evolution_rollback(version: int):
    try:
        EVO.rollback(version)
    except KeyError:
        raise HTTPException(404, "没有这个版本")
    return {"ok": True}


@app.post("/api/evolution/preset/{kind}")
def evolution_preset(kind: str):
    if kind not in ("learned", "empty"):
        raise HTTPException(404, "没有这种预置")
    try:
        EVO.preset(kind)
    except FileNotFoundError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


# ───────────────────────── 上传与识别 ─────────────────────────
def ingest(raw: bytes) -> dict:
    try:
        no, _, _ = intake.save(raw)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not vlm_online() and not llm_configured():
        raise HTTPException(409, "没有可用的识别模型：视觉模型服务未启动，也未配置文本大模型")
    try:
        return upload_view(intake.parse(no))
    except Exception as e:
        raise HTTPException(502, f"识别失败：{type(e).__name__}: {e}")


@app.post("/api/uploads")
async def upload(request: Request):
    """请求体为图片本身（JPG / PNG）。保存并识别，返回识别结果。"""
    raw = await request.body()
    if not raw:
        raise HTTPException(400, "没有收到文件")
    return await _in_pool(ingest, raw)


async def _in_pool(fn, *args):
    import asyncio
    return await asyncio.get_running_loop().run_in_executor(POOL, fn, *args)


@app.get("/api/uploads/{no}")
def upload_info(no: str):
    """已上传并识别的票据（票据快检转为报销单时用）。"""
    if not intake.parsed(no):
        raise HTTPException(404, "没有这张票据的识别结果")
    return upload_view(intake.parse(no))


@app.get("/api/uploads/{no}/image")
def upload_image(no: str):
    p = intake.path(no)
    if p is None:
        raise HTTPException(404, "没有这张票据")
    return FileResponse(p, media_type="image/jpeg", headers={"Cache-Control": "max-age=86400"})


@app.post("/api/quickcheck/{no}")
def quickcheck(no: str, date: dt.date | None = None):
    """对一张已上传并识别的票据做快检：抬头、查验、查重、时限（按 date 计算，默认今天）。"""
    d = intake.doc(no)
    if d is None:
        raise HTTPException(404, "没有这张票据的识别结果")
    day = date or dt.date.today()
    with store.session() as s:
        return {"att_no": no, "date": str(day), "checks": quick_checks(s, d, day),
                "is_invoice": d.kind in INVOICE_KINDS}


# 示例票据：从测试集挑几张，方便没有票据照片时体验
@lru_cache(maxsize=1)
def samples() -> dict:
    labels = [json.loads(l) for l in open(DATA / "dataset" / "labels.jsonl", encoding="utf-8")]
    kinds = {}
    for l in open(DATA / "dataset" / "attachments_truth.jsonl", encoding="utf-8"):
        a = json.loads(l)
        kinds[a["att_no"]] = (a["kind"], a["claim_no"])
    test = [l for l in labels if l["split"] == "test"]
    out = {"quick": [], "claims": []}

    with store.session() as s:
        submit = {c.claim_no: str(c.submit_date) for c in s.scalars(select(db.Claim).where(db.Claim.is_history.is_(False)))}

    def pick(code, title, desc):
        for l in test:
            for v in l["violations"]:
                if v["code"] == code and v["evidence"] and kinds.get(v["evidence"][0], ("",))[0] in INVOICE_KINDS:
                    return {"key": v["evidence"][0], "title": title, "desc": desc, "date": submit[l["claim_no"]]}

    clean = next(l for l in test if l["expected_outcome"] == "approve" and l["subtype"] == "office")
    clean_inv = next(a for a, (k, c) in kinds.items() if c == clean["claim_no"] and k == "vat_invoice")
    out["quick"] = [x for x in [
        {"key": clean_inv, "title": "正常发票", "desc": "一张合规的办公用品发票", "date": submit[clean["claim_no"]]},
        pick("C_DUPLICATE", "已报销过的发票", "这张发票以前报销过"),
        pick("C_TITLE_WRONG", "抬头不对的发票", "购买方不是本公司"),
        pick("C_OVERDUE", "过期的发票", "开票超过 180 天"),
    ] if x]
    for sub, title in (("office", "办公用品报销"), ("travel", "差旅报销")):
        c = next(l for l in test if l["expected_outcome"] == "approve" and l["subtype"] == sub
                 and sum(1 for _, (k, cn) in kinds.items() if cn == l["claim_no"]) <= 8)
        out["claims"].append({"key": c["claim_no"], "title": title,
                              "attachments": [a for a, (k, cn) in kinds.items() if cn == c["claim_no"]]})
    return out


@app.get("/api/samples")
def list_samples():
    return {"quick": samples()["quick"], "claims": [{"key": c["key"], "title": c["title"], "count": len(c["attachments"])}
                                                    for c in samples()["claims"]]}


def sample_image(att_no: str) -> bytes:
    with store.session() as s:
        a = s.scalar(select(db.Attachment).where(db.Attachment.att_no == att_no))
        if a is None:
            raise HTTPException(404, "没有这个示例")
        return (DATA / a.file_path).read_bytes()


@app.post("/api/samples/quick/{att_no}")
async def sample_quick(att_no: str):
    if att_no not in {q["key"] for q in samples()["quick"]}:
        raise HTTPException(404, "没有这个示例")
    return await _in_pool(ingest, sample_image(att_no))


@app.get("/api/samples/claims/{key}")
def sample_claim(key: str):
    """示例报销单：返回报销人、类型、事由、行程，以及要上传的附件编号（前端逐张上传识别，可看到进度）。"""
    c = next((x for x in samples()["claims"] if x["key"] == key), None)
    if c is None:
        raise HTTPException(404, "没有这个示例")
    with store.session() as s:
        cl = s.scalar(select(db.Claim).where(db.Claim.claim_no == key))
        e = s.get(db.Employee, cl.employee_id)
        return {"emp_no": e.emp_no, "subtype": cl.subtype, "title": cl.title, "trip": cl.trip,
                "submit_date": str(cl.submit_date),
                "attachments": c["attachments"],
                "allowance": [{"category": l.category, "description": l.description, "amount": l.amount,
                               "date": str(l.occurred_date) if l.occurred_date else None, "days": l.days}
                              for l in cl.lines if not l.attachment_no]}


@app.post("/api/samples/attachment/{att_no}")
async def sample_attachment(att_no: str):
    if not any(att_no in c["attachments"] for c in samples()["claims"]):
        raise HTTPException(404, "没有这个示例")
    return await _in_pool(ingest, sample_image(att_no))


# ───────────────────────── 新建报销单 ─────────────────────────
@app.get("/api/employees")
def employees(q: str = ""):
    with store.session() as s:
        stmt = select(db.Employee, db.Department).join(db.Department, db.Employee.department_id == db.Department.id)
        if q:
            stmt = stmt.where(db.Employee.name.like(f"%{q}%") | db.Employee.emp_no.like(f"%{q}%"))
        rows = s.execute(stmt.order_by(db.Employee.emp_no).limit(30)).all()
        return [{"emp_no": e.emp_no, "name": e.name, "department": d.name, "title": e.title, "grade": e.grade,
                 "base_city": e.base_city} for e, d in rows]


@app.post("/api/suggest-line/{no}")
def suggest(no: str, subtype: str = "office"):
    d = intake.doc(no)
    if d is None:
        raise HTTPException(404, "没有这张票据的识别结果")
    return {"line": suggest_line(d, subtype)}


class LineIn(BaseModel):
    category: str = PField(..., min_length=1, max_length=32)
    description: str = PField("", max_length=128)
    amount: float = PField(..., ge=0, le=10_000_000)
    date: dt.date | None = None
    days: int | None = PField(None, ge=0, le=365)
    attachment_no: str | None = None


class TripIn(BaseModel):
    destination: str = PField(..., min_length=1, max_length=16)
    start: dt.date
    end: dt.date
    purpose: str = PField("", max_length=128)


class ClaimIn(BaseModel):
    emp_no: str
    subtype: str = PField(..., pattern="^(travel|office|entertain|meeting|telecom|taxi)$")
    title: str = PField(..., min_length=2, max_length=128)
    trip: TripIn | None = None
    submit_date: dt.date | None = None
    lines: list[LineIn] = PField(..., min_length=1, max_length=50)
    attachments: list[str] = PField(..., min_length=1, max_length=30)


@app.post("/api/claims")
def create_claim(body: ClaimIn):
    """新建报销单（状态为待审核）。附件须是已上传并识别的票据。"""
    if body.subtype == "travel" and body.trip is None:
        raise HTTPException(422, "差旅报销须填写出差地点和日期")
    if body.trip and body.trip.end < body.trip.start:
        raise HTTPException(422, "出差结束日期早于开始日期")
    atts = list(dict.fromkeys(body.attachments))
    for no in atts:
        if not intake.parsed(no):
            raise HTTPException(422, f"附件 {no} 还没有识别结果")
    for l in body.lines:
        if l.attachment_no and l.attachment_no not in atts:
            raise HTTPException(422, f"明细引用的附件 {l.attachment_no} 不在附件列表中")
    with store.lock, store.session() as s:
        e = s.scalar(select(db.Employee).where(db.Employee.emp_no == body.emp_no))
        if e is None:
            raise HTTPException(422, "没有这个员工")
        dept = s.get(db.Department, e.department_id)
        if s.scalar(select(func.count(db.Attachment.id)).where(db.Attachment.att_no.in_(atts))):
            raise HTTPException(409, "有附件已经提交过，请重新上传")
        n = s.scalar(select(func.count(db.Claim.id)).where(db.Claim.claim_no.like("BXU%"))) + 1
        claim_no = f"BXU{dt.date.today():%y%m%d}{n:04d}"
        c = db.Claim(claim_no=claim_no, claim_type="travel" if body.subtype == "travel" else "expense",
                     subtype=body.subtype, employee_id=e.id, cost_center_id=dept.cost_center_id,
                     budget_subject=SUBJECT[body.subtype], title=body.title,
                     submit_date=body.submit_date or dt.date.today(),
                     total_amount=round(sum(l.amount for l in body.lines), 2),
                     trip=jsonable(body.trip.model_dump()) if body.trip else None, is_history=False,
                     status=Status.SUBMITTED.value)
        s.add(c)
        s.flush()
        for no in atts:
            p = intake.path(no)
            s.add(db.Attachment(att_no=no, claim_id=c.id, file_path=str(p.relative_to(DATA)),
                                sha256=hashlib.sha256(p.read_bytes()).hexdigest()))
        for l in body.lines:
            s.add(db.ClaimLine(claim_id=c.id, category=l.category, description=l.description or l.category,
                               amount=round(l.amount, 2), occurred_date=l.date, days=l.days, attachment_no=l.attachment_no))
        s.add(db.AuditLog(claim_id=c.id, from_status=Status.DRAFT.value, to_status=Status.SUBMITTED.value,
                          actor=e.name, actor_type=Actor.HUMAN.value, reason="提交报销单"))
        s.commit()
        return {"claim_no": claim_no}


@app.exception_handler(WorkflowError)
def workflow_error(_, exc: WorkflowError):
    return JSONResponse(status_code=409, content={"detail": str(exc)})


# ───────────────────────── 前端 ─────────────────────────
if WEB_DIST.exists():
    app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404)
        f = (WEB_DIST / path).resolve()
        if path and WEB_DIST.resolve() in f.parents and f.is_file():
            return FileResponse(f)
        return FileResponse(WEB_DIST / "index.html")
