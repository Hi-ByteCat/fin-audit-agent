"""审单工作台后端。

- 使用独立的演示库 data/app.db（首次启动时从 data/finaudit.db 复制），演示操作不影响评测数据，可随时重置。
- 审核在后台线程中执行，过程（阶段、工具调用）经 SSE 实时推送；审核动作经状态机串行写入。
- 只能审核附件已有解析结果的单据（视觉模型的输出已缓存）；视觉模型服务未启动时不现场解析。
"""
from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from collections import Counter
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field as PField
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.agents import KIND_ZH, SUBTYPE_ZH
from finaudit.audit.materials import Doc, Field, d2_parser
from finaudit.audit.pipeline import TO_STATUS, apply_decision, review_claim
from finaudit.audit.worksheet import ACTION_ZH, APPROVE, MATERIALS, REJECT
from finaudit.docai.schemas import SCHEMAS
from finaudit.llm import load_env
from finaudit.workflow import Actor, Status, WorkflowError, transition

ROOT = Path(__file__).resolve().parent.parent.parent
DATA = ROOT / "data"
SOURCE_DB = DATA / "finaudit.db"
APP_DB = Path(os.getenv("FINAUDIT_APP_DB", DATA / "app.db"))  # 测试时指向临时文件
WEB_DIST = ROOT / "web" / "dist"
STATUS_ZH = {"draft": "草稿", "submitted": "待审核", "in_review": "审核中", "approved": "已通过", "rejected": "已驳回",
             "pending_materials": "待补材料", "pending_human": "待人工复核", "paid": "已付款"}
DECISION_ZH = {**ACTION_ZH}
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


# ───────────────────────── 附件解析结果 ─────────────────────────
@lru_cache(maxsize=1)
def extractor():
    from finaudit.docai.extract import Extractor
    from finaudit.docai.ocr import OCR
    return Extractor(None, OCR(DATA / "cache" / "ocr"), DATA / "cache")


def parsed(att_no: str) -> bool:
    return (DATA / "cache" / "d1" / f"{att_no}.json").exists() and (DATA / "cache" / "ocr" / f"{att_no}.json").exists()


@lru_cache(maxsize=4096)
def parse_doc(att_no: str, path: str) -> Doc:
    return d2_parser(extractor())(att_no, Path(path))


def cached_parser(att_no: str, path: Path) -> Doc:
    if not parsed(att_no):
        raise RuntimeError(f"附件 {att_no} 还没有解析结果（需要启动视觉模型服务）")
    d = parse_doc(att_no, str(path))
    return Doc(d.att_no, d.kind, {k: Field(f.value, f.bbox, f.conf) for k, f in d.fields.items()})  # 副本：审核可能更正字段


@lru_cache(maxsize=4096)
def image_size(path: str) -> tuple[int, int]:
    with Image.open(path) as im:
        return im.size


def field_label(kind: str, name: str) -> str:
    s = SCHEMAS.get(kind, {})
    parts = name.split(".")
    if len(parts) == 3:
        sub = s.get("lists", {}).get(parts[0], {})
        desc = sub.get(parts[2], (None, parts[2]))[1]
        return f"第 {int(parts[1]) + 1} 行 · {desc.split('（')[0]}"
    desc = s.get("fields", {}).get(name, (None, name))[1]
    return desc.split("（")[0].split("，")[0]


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
        with self.cond:
            self.events.append(jsonable(ev))
            self.cond.notify_all()

    def finish(self, ev: dict):
        with self.cond:
            self.events.append(jsonable(ev))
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
                r, ctx = review_claim(s, job.claim_no, cached_parser, DATA, job.mode, agents, trace=trace)
            with store.lock, store.session() as s:
                apply_decision(s, ctx, r["decision"], r["reason"], r["evidence"], actor=f"finaudit-{job.mode}")
                rec = db.ReviewRecord(claim_id=ctx.claim.id, mode=job.mode, decision=r["decision"], reason=r["reason"],
                                      worksheet=jsonable(r["worksheet"]), trace=jsonable(list(trace)),
                                      usage=jsonable(r["usage"]), seconds=r["seconds"])
                s.add(rec)
                s.commit()
                rid = rec.id
            job.finish({"type": "done", "review_id": rid, "decision": r["decision"],
                        "status": TO_STATUS[r["decision"]].value, "seconds": r["seconds"]})
        except Exception as e:  # 失败时单据状态不变（审核动作在最后一步才写入）
            job.finish({"type": "error", "message": f"{type(e).__name__}: {e}"})


@asynccontextmanager
async def lifespan(_app):
    if llm_configured() and not os.getenv("FINAUDIT_NO_WARMUP"):  # 后台预加载检索模型（CPU 上约半分钟），第一次审核不用等
        threading.Thread(target=get_agents, daemon=True).start()
    yield


app = FastAPI(title="FinAudit Agent", docs_url="/api/docs", openapi_url="/api/openapi.json", lifespan=lifespan)


# ───────────────────────── 接口 ─────────────────────────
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


@app.get("/api/health")
def health():
    return {"ok": True, "llm": llm_configured(), "agents_ready": _agents is not None}


@app.get("/api/overview")
def overview():
    with store.session() as s:
        claims = s.scalars(select(db.Claim).where(db.Claim.is_history.is_(False))).all()
        ok = [c for c in claims if reviewable(c)]
        by_status = Counter(c.status for c in ok)
        by_subtype = Counter(c.subtype for c in ok)
        n_reviewable = len(ok)
        n_reviews = s.scalar(select(func.count(db.ReviewRecord.id)))
        n_human = s.scalar(select(func.count(db.HumanReview.id)))
        modes = Counter(r for (r,) in s.execute(select(db.ReviewRecord.decision)))
    evals = {}
    for tag, label in (("rules-gt", "规则引擎 + 真值字段（上限）"), ("rules-d0l", "规则引擎 + D0-L 读单"),
                       ("rules-d2", "规则引擎 + D2 读单"), ("agent-d2-v3", "完整 Agent + D2 读单")):
        p = DATA / "eval" / "runs" / f"{tag}.json"
        if p.exists():
            m = json.loads(p.read_text(encoding="utf-8"))
            evals[tag] = {"label": label, "written": {k: v for k, v in m["written"].items() if k != "confusion"},
                          "all": {k: v for k, v in m["all"].items() if k != "confusion"},
                          "llm_calls_per_claim": m["llm_calls_per_claim"], "tokens_per_claim": m["tokens_per_claim"],
                          "seconds_per_claim": m["seconds_per_claim"]}
    return {"claims": len(claims), "reviewable": n_reviewable, "reviews": n_reviews, "human_reviews": n_human,
            "by_status": [{"status": k, "label": STATUS_ZH.get(k, k), "count": v} for k, v in by_status.most_common()],
            "by_subtype": [{"subtype": k, "label": SUBTYPE_ZH.get(k, k), "count": v} for k, v in by_subtype.most_common()],
            "review_decisions": [{"decision": k, "label": DECISION_ZH.get(k, k), "count": v} for k, v in modes.items()],
            "evals": evals, "llm": llm_configured()}


@app.get("/api/claims")
def list_claims(status: str | None = None, subtype: str | None = None, q: str | None = None,
                reviewable_only: bool = True, page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100)):
    with store.session() as s:
        stmt = (select(db.Claim, db.Employee, db.Department)
                .join(db.Employee, db.Claim.employee_id == db.Employee.id)
                .join(db.Department, db.Employee.department_id == db.Department.id)
                .where(db.Claim.is_history.is_(False)).order_by(db.Claim.claim_no))
        if status:
            stmt = stmt.where(db.Claim.status == status)
        if subtype:
            stmt = stmt.where(db.Claim.subtype == subtype)
        if q:
            like = f"%{q.strip()}%"
            stmt = stmt.where(db.Claim.claim_no.like(like) | db.Claim.title.like(like) | db.Employee.name.like(like))
        rows = [r for r in s.execute(stmt).all() if not reviewable_only or reviewable(r[0])]
        total = len(rows)
        rows = rows[(page - 1) * size: page * size]
        last = latest_reviews(s, [c.id for c, _, _ in rows])
        items = []
        for c, e, d in rows:
            r = last.get(c.id)
            items.append({"claim_no": c.claim_no, "subtype": c.subtype, "subtype_label": SUBTYPE_ZH.get(c.subtype),
                          "title": c.title, "employee": e.name, "department": d.name, "total": c.total_amount,
                          "submit_date": str(c.submit_date), "status": c.status, "status_label": STATUS_ZH.get(c.status),
                          "attachments": len(c.attachments), "reviewable": reviewable(c),
                          "last_decision": r.decision if r else None, "last_mode": r.mode if r else None})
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
                    "parsed": parsed(a.att_no), "kind": None, "kind_label": "未解析", "fields": []}
            if item["parsed"]:
                d = parse_doc(a.att_no, str(path))
                item["kind"], item["kind_label"] = d.kind, KIND_ZH.get(d.kind, d.kind)
                item["fields"] = [{"name": k, "label": field_label(d.kind, k), "value": f.value, "bbox": f.bbox,
                                   "conf": f.conf} for k, f in d.fields.items() if f.value not in (None, "")]
            atts.append(item)
        out["attachments"] = atts
        reviews = s.scalars(select(db.ReviewRecord).where(db.ReviewRecord.claim_id == c.id)
                            .order_by(db.ReviewRecord.id.desc())).all()
        out["reviews"] = [{"id": r.id, "mode": r.mode, "decision": r.decision, "decision_label": DECISION_ZH.get(r.decision),
                           "reason": r.reason, "worksheet": r.worksheet, "trace": r.trace, "seconds": r.seconds,
                           "llm_calls": len(r.usage), "tokens": sum(u.get("prompt_tokens", 0) + u.get("completion_tokens", 0)
                                                                     for u in r.usage),
                           "created_at": str(r.created_at)} for r in reviews]
        logs = s.scalars(select(db.AuditLog).where(db.AuditLog.claim_id == c.id).order_by(db.AuditLog.id)).all()
        out["audit_logs"] = [{"from": l.from_status, "to": l.to_status, "from_label": STATUS_ZH.get(l.from_status),
                              "to_label": STATUS_ZH.get(l.to_status), "actor": l.actor, "actor_type": l.actor_type,
                              "reason": l.reason, "at": str(l.created_at)} for l in logs]
        hr = s.scalars(select(db.HumanReview).where(db.HumanReview.claim_id == c.id).order_by(db.HumanReview.id)).all()
        out["human_reviews"] = [{"agent_decision": h.agent_decision, "human_decision": h.human_decision,
                                 "comment": h.comment, "reviewer": h.reviewer, "changed_status": h.changed_status,
                                 "at": str(h.created_at)} for h in hr]
        out["running_job"] = next((j.id for j in JOBS.values() if j.claim_no == claim_no and not j.done), None)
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
            raise HTTPException(409, f"单据当前状态为“{STATUS_ZH.get(c.status)}”，只有待审核的单据可以发起审核")
        if not reviewable(c):
            raise HTTPException(409, "单据附件还没有解析结果（需要启动视觉模型服务）")
    if body.mode == "agent" and not llm_configured():
        raise HTTPException(409, "未配置大模型（.env 中的 LLM_API_KEY），只能使用“仅规则”模式")
    if any(j.claim_no == claim_no and not j.done for j in JOBS.values()):
        raise HTTPException(409, "这张单据正在审核中")
    job = Job(claim_no, body.mode)
    JOBS[job.id] = job
    for old in [k for k, j in JOBS.items() if j.done and time.time() - j.created > 3600]:
        JOBS.pop(old, None)
    threading.Thread(target=run_job, args=(job,), daemon=True).start()
    return {"job_id": job.id}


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
    comment: str = PField(..., min_length=2, max_length=1000)
    reviewer: str = PField("审核员", min_length=1, max_length=32)


@app.post("/api/claims/{claim_no}/human")
def human_review(claim_no: str, body: HumanIn):
    """待人工复核的单据：人工给出结论（经状态机）。已有 Agent 结论的单据：记录抽检意见（不改变状态）。"""
    with store.lock, store.session() as s:
        c = claim_or_404(s, claim_no)
        last = latest_reviews(s, [c.id]).get(c.id)
        changed = c.status == Status.PENDING_HUMAN.value
        if not changed and (last is None or c.status not in (Status.APPROVED.value, Status.REJECTED.value,
                                                             Status.PENDING_MATERIALS.value)):
            raise HTTPException(409, "只有待人工复核的单据，或已由 Agent 给出结论的单据，可以提交人工意见")
        if changed:
            try:
                transition(s, claim_no, TO_STATUS[body.decision], actor=body.reviewer, actor_type=Actor.HUMAN,
                           reason=body.comment, expected_from=Status.PENDING_HUMAN)
            except WorkflowError as e:
                raise HTTPException(409, str(e))
        s.add(db.HumanReview(claim_id=c.id, review_id=last.id if last else None,
                             agent_decision=last.decision if last else None, human_decision=body.decision,
                             comment=body.comment, reviewer=body.reviewer, changed_status=changed))
        s.commit()
        return {"ok": True, "changed_status": changed, "status": s.get(db.Claim, c.id).status}


@app.post("/api/claims/{claim_no}/reset")
def reset_claim(claim_no: str):
    """演示用：把单据恢复为待审核（保留审核记录），并撤销它登记的票号。"""
    if any(j.claim_no == claim_no and not j.done for j in JOBS.values()):
        raise HTTPException(409, "这张单据正在审核中")
    with store.lock, store.session() as s:
        c = claim_or_404(s, claim_no)
        if c.status == Status.SUBMITTED.value:
            return {"ok": True, "status": c.status}
        s.execute(update(db.Claim).where(db.Claim.id == c.id)
                  .values(status=Status.SUBMITTED.value, version=db.Claim.version + 1))
        s.query(db.ReimbursedInvoice).filter(db.ReimbursedInvoice.claim_id == c.id).delete()
        s.add(db.AuditLog(claim_id=c.id, from_status=c.status, to_status=Status.SUBMITTED.value, actor="演示重置",
                          actor_type=Actor.SYSTEM.value, reason="演示环境：恢复为待审核"))
        s.commit()
        return {"ok": True, "status": Status.SUBMITTED.value}


@app.post("/api/admin/reset")
def reset_all():
    """演示用：丢弃演示库，从原始数据重新复制。"""
    if any(not j.done for j in JOBS.values()):
        raise HTTPException(409, "有审核任务正在进行")
    store.reset()
    parse_doc.cache_clear()
    return {"ok": True}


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
