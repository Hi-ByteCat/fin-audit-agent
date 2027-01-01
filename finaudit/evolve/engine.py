"""自进化引擎（E2 受控进化）。

每张单据审完、审核员确认或纠正后调用 on_feedback：
  1. 监控：本单触发了哪些经验，审核员最终是否认同，累计 helped / hurt；帮倒忙超过阈值的经验自动下线
  2. 结论一致：只记录，作为以后回放验证的样本
  3. 结论被改：先归因
       - 只因经验判为有问题、审核员却通过 → 经验判断有误，尝试修订这条经验
       - 其他情况由大模型判断：识别错误 / 成文制度已有规定 / 制度里没有的规矩 / 其他；只有“制度里没有的规矩”进入提炼
  4. 提炼：大模型根据纠正案例写出候选经验（检查内容 + 条件 + 处理方式 + 可执行检查），可以选择修订已有经验
  5. 回放验证：在已经审过、结论已确认的单据上按规则重跑，比较加入前后。准入条件：
       ① 修正了触发它的单据；② 没有让任何原本正确的单据变错；③ 净提升 ≥ min_net
     不满足时把回放结果反馈给大模型修改，最多 max_tries 次；仍不满足的候选记为“未通过”，不生效
  6. 生效：写入经验库，记一版快照，可回滚

回放只用规则引擎和经验下结论，不调用大模型，成本很低。
"""
from __future__ import annotations

import datetime as dt
import json
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

from finaudit import db
from finaudit.audit.agents import claim_summary, doc_view
from finaudit.audit.materials import ClaimContext
from finaudit.audit.rules import RULES
from finaudit.audit.worksheet import ACTION_ZH, APPROVE, ESCALATE, CheckItem, Worksheet, decide_by_rules

from . import library as L
from finaudit.docai.schemas import SCHEMAS, field_types

from .expr import GUIDE, ExprError, evaluate, validate

ATTR_ZH = {"misread": "附件识别错误", "written_rule": "成文制度已有规定", "missing_experience": "制度里没有的规矩",
           "experience_wrong": "经验判断有误", "other": "其他原因"}
Loader = Callable[[str], tuple[ClaimContext, list[CheckItem]]]  # 单据号 → (上下文, 不含经验的规则核验项)

ATTR_SYS = """你是财务审核系统的质量分析员。审核员改掉了系统的审核结论，请判断原因属于哪一类：
- misread：附件内容识别错了（读错、没读出），导致核验结果不对
- written_rule：审核员依据的是成文制度里已有的规定（属于下面“成文核验项”之一），只是系统没判对
- missing_experience：审核员依据的规矩，成文核验项和现有经验都没有覆盖（包括现有经验写得太窄、没有触发）
- other：其他，例如审核员的理由与单据内容无关
只输出 JSON 对象：{"category": "misread|written_rule|missing_experience|other", "explanation": "一句话说明"}"""

EXTRACT_SYS = """你是财务共享中心的审核经验提炼员。审核员纠正了系统的结论，依据的是一条成文制度里没有写的规矩。
请把它提炼成一条可以复用的审核经验，字段如下：
- title：检查内容，写成合规时的样子，8~20 字，例如“采购付款附验收单”
- condition：什么情况下有问题，一句话
- action：reject（驳回）或 request_materials（退回补充材料），与审核员的结论一致
- subtypes：适用的报销类型列表，只填这条规矩真正适用的类型
- check：可执行检查，一行表达式，值为 True 表示有问题
- revise：如果现有经验里已经有同一条规矩、只是写得太窄或有误，填它的编号并给出修改后的完整内容；否则为 null
提炼时抓住审核员理由里的通用规律，不要把本单的具体金额、日期、城市、人名写进条件，除非审核员的理由里明确给出了这个界限。

""" + GUIDE + """

只输出 JSON 对象：{"revise": null, "title": "...", "condition": "...", "action": "...", "subtypes": ["..."], "check": "..."}"""

REVISE_SYS = """你是财务共享中心的审核经验维护员。下面这条经验在一张单据上判为有问题，但审核员复核后认为这张单据应当通过。
请修改这条经验，让它不再误判这类情况，同时仍然能识别它原来针对的问题（来源单据见下）。如果你认为这条经验本身就不成立，
把 check 设为 null。

""" + GUIDE + """

只输出 JSON 对象：{"title": "...", "condition": "...", "check": "... 或 null"}"""


def why_none(uses) -> str:
    """结果为 None 时说明原因：最后用到的那个字段不存在或读不清。"""
    if not uses:
        return "结果 None 表示无法确认（数据缺失，无法比较）"
    d, n = uses[-1]
    have = "、".join(sorted(field_types(d.kind))) if d.kind in SCHEMAS else ""
    return (f"结果 None 表示无法确认：{d.att_no}（{d.kind}）的字段 {n} 不存在或读不清"
            f"（{d.kind} 的字段有：{have}）。字段不存在时整个检查都会记为无法确认、单据转人工，所以只能用该类附件确实有的字段")


def fmt_uses(uses) -> str:
    seen = {}
    for d, n in uses:
        seen.setdefault((d.att_no, n), f"{d.att_no}（{d.kind}）.{n}={d.f(n).value}")
    return "；".join(list(seen.values())[:12])


def _brief(rep: dict | None) -> dict | None:
    if rep is None:
        return None
    return {k: rep[k] for k in ("cases", "before_correct", "after_correct", "fired", "trigger_fixed", "net")} | {
        "fixed": len(rep["fixed"]), "broken": len(rep["broken"])}


def action_of(decision: str) -> str | None:
    return decision if decision in ("reject", "request_materials") else None


HINT_ZH = {"misread": "票据识别有误", "written_rule": "成文制度已有规定", "missing_experience": "制度没写、但应当遵守的规矩",
           "exception": "特殊审批或个案处理"}

class Evolver:
    def __init__(self, llm, loader: Loader, min_net: int = 1, max_tries: int = 3, retire_hurt: int = 2,
                 log: Callable[[str], None] | None = None, gate: bool = True, on: Callable | None = None):
        self.llm, self.loader, self.gate = llm, loader, gate  # gate=False 为消融：不做回放验证
        self.on = on or (lambda kind, **kw: None)  # 进度回调，工作台用它实时显示学习过程
        self.min_net, self.max_tries, self.retire_hurt = min_net, max_tries, retire_hurt
        self.log = log or (lambda s: None)
        self.usage: list[dict] = []

    # ───────────── 回放 ─────────────
    @staticmethod
    def decide(ctx: ClaimContext, base: list[CheckItem], exps: list[L.Exp]) -> tuple[str, Worksheet]:
        ws = Worksheet(ctx.claim.claim_no, ctx.claim.subtype, items=list(base))
        L.apply(ctx, ws, exps)
        return decide_by_rules(ws)[0], ws

    @staticmethod
    def cases(session: Session) -> dict[str, str]:
        """已确认结论的单据：单据号 → 最终结论（同一单据以最后一次为准）。"""
        out = {}
        for no, final in session.execute(select(db.EvolutionEvent.claim_no, db.EvolutionEvent.final_decision)
                                         .order_by(db.EvolutionEvent.id)):
            out[no] = final
        return out

    def replay(self, session: Session, before: list[L.Exp], after: list[L.Exp], code: str, trigger: str) -> dict:
        fixed, broken, fired = [], [], []
        bc = ac = 0
        cases = self.cases(session)
        for no, final in cases.items():
            ctx, base = self.loader(no)
            b, _ = self.decide(ctx, base, before)
            a, ws = self.decide(ctx, base, after)
            bc += b == final
            ac += a == final
            if any(i.code == code and i.status == "fail" for i in ws.items):
                fired.append(no)
            if b != final and a == final:
                fixed.append(no)
            elif b == final and a != final:
                broken.append({"claim_no": no, "final": final, "after": a})
        return {"cases": len(cases), "before_correct": bc, "after_correct": ac, "fixed": fixed, "broken": broken,
                "fired": len(fired), "fired_cases": fired[:50], "trigger_fixed": trigger in fixed,
                "net": len(fixed) - len(broken)}

    def admitted(self, rep: dict) -> bool:
        if not self.gate:
            return rep["trigger_fixed"]
        return rep["trigger_fixed"] and not rep["broken"] and rep["net"] >= self.min_net

    # ───────────── 大模型 ─────────────
    def chat_json(self, msgs: list) -> dict | None:
        for _ in range(2):
            res = self.llm.chat(msgs, json_mode=True, max_tokens=900)
            self.usage.append(res["usage"])
            text = res["message"].get("content") or ""
            try:
                out = json.loads(text)
                msgs.append({"role": "assistant", "content": text})
                return out
            except json.JSONDecodeError:
                msgs.append({"role": "assistant", "content": text})
                msgs.append({"role": "user", "content": "输出不是合法的 JSON 对象，请只输出 JSON。"})
        return None

    @staticmethod
    def material(ctx: ClaimContext) -> str:
        docs = json.dumps([doc_view(d) for d in ctx.docs], ensure_ascii=False)
        return f"{claim_summary(ctx)}\n\n附件识别结果：\n{docs}"

    def explain_case(self, check: str, no: str, final: str, after: str) -> str:
        ctx, _ = self.loader(no)
        res, uses = evaluate(check, ctx)
        vals = fmt_uses(uses)
        return (f"- {ctx.claim.subtype}「{ctx.claim.title}」：审核员结论为{ACTION_ZH[final]}，加入后变为{ACTION_ZH[after]}"
                f"（表达式结果 {res}；用到 {vals or '无'}）" + (f"。{why_none(uses)}" if res is None else ""))

    # ───────────── 入口 ─────────────
    def on_feedback(self, session: Session, claim_no: str, result: dict, final: str, comment: str = "",
                    processed: int = 0, hint: str | None = None) -> db.EvolutionEvent:
        """hint：审核员在页面上标注的原因。misread / written_rule / exception 不提炼经验，
        missing_experience 跳过大模型归因直接提炼，nolearn 表示审核员选择不交给系统学习。"""
        items = result["worksheet"]["items"]
        fired = [i["code"] for i in items if i.get("source") == "experience" and i["status"] == "fail"]
        self.monitor(session, fired, final)
        ev = db.EvolutionEvent(claim_no=claim_no, system_decision=result["decision"], final_decision=final,
                               comment=comment or "", fired=fired, created_at=dt.datetime.now())
        session.add(ev)
        session.flush()
        revised = set()
        if result["decision"] == final:
            ev.outcome = "结论一致"
            self.on("consistent", fired=fired)
        else:
            ctx, base = self.loader(claim_no)
            blocking = [i for i in items if i["status"] == "fail"]
            if result["decision"] == ESCALATE and final == APPROVE and not blocking:
                ev.attribution = "misread"
                ev.outcome = "系统因内容识别不确定转人工，审核员核对原件后确认无误；不需要新增经验"
                self.on("attributed", category="misread", explanation="系统因内容识别不确定转人工，审核员核对后确认无误")
            elif final == APPROVE and fired and all(i.get("source") == "experience" for i in blocking):
                ev.attribution = "experience_wrong"
                self.on("attributed", category="experience_wrong",
                        explanation=f"系统只因经验 {'、'.join(fired)} 判为有问题，审核员认为应当通过")
                for code in fired:
                    if self.revise(session, ctx, code, comment, ev, processed):
                        revised.add(code)
            elif hint == "nolearn":
                ev.attribution = "other"
                ev.outcome = "审核员选择不交给系统学习"
                self.on("attributed", category="other", explanation="审核员选择不交给系统学习")
            else:
                if hint in HINT_ZH:
                    cat, why = ("other" if hint == "exception" else hint), f"审核员标注：{HINT_ZH[hint]}"
                else:
                    cat, why = self.attribute(session, ctx, result, final, comment)
                ev.attribution = cat
                self.on("attributed", category=cat, explanation=why)
                if cat == "missing_experience" and action_of(final):
                    self.learn(session, ctx, final, comment, ev, processed)
                else:
                    ev.outcome = f"归因为{ATTR_ZH.get(cat, cat)}，不提炼经验：{why}"
        self.retire(session, [c for c in fired if c not in revised], ev, processed)
        session.flush()
        return ev

    def monitor(self, session: Session, fired: list[str], final: str):
        for code in fired:
            e = session.scalar(select(db.Experience).where(db.Experience.code == code))
            if e is None:
                continue
            e.applied += 1
            if final == APPROVE:
                e.hurt += 1
            else:
                e.helped += 1

    def retire(self, session: Session, codes: list[str], ev: db.EvolutionEvent, processed: int):
        for code in codes:
            e = session.scalar(select(db.Experience).where(db.Experience.code == code))
            if e is None or e.status != L.ACTIVE:
                continue
            if e.hurt >= self.retire_hurt and e.hurt >= 0.25 * e.applied:
                e.status, e.updated_at = L.RETIRED, dt.datetime.now()
                session.flush()
                L.snapshot(session, f"{e.code} 帮倒忙 {e.hurt} 次（共触发 {e.applied} 次），自动下线", processed)
                ev.outcome = (ev.outcome + "；" if ev.outcome else "") + f"{e.code} 自动下线"
                self.on("retired", code=e.code, title=e.title, hurt=e.hurt, applied=e.applied)
                self.log(f"  下线 {e.code}：hurt {e.hurt}/{e.applied}")

    def attribute(self, session: Session, ctx: ClaimContext, result: dict, final: str, comment: str) -> tuple[str, str]:
        ws = Worksheet(ctx.claim.claim_no, ctx.claim.subtype)
        ws.items = [CheckItem(**i) for i in result["worksheet"]["items"]]
        ws.notes = list(result["worksheet"].get("notes") or [])
        written = "\n".join(f"- {t}（{ref}）" for t, ref, _ in RULES.values())
        exps = "\n".join(f"- {e.code} {e.title}：{e.condition}（适用 {'、'.join(e.subtypes)}）"
                         for e in L.load(session)) or "（无）"
        msgs = [{"role": "system", "content": ATTR_SYS},
                {"role": "user", "content":
                 f"{claim_summary(ctx)}\n\n系统结论：{ACTION_ZH[result['decision']]}。理由：{result.get('reason', '')}\n"
                 f"审核员结论：{ACTION_ZH[final]}。理由：{comment or '（未填写）'}\n\n工作底稿：\n{ws.brief()}\n"
                 f"材料解析提示：{'；'.join(ws.notes) or '无'}\n\n成文核验项：\n{written}\n\n现有经验：\n{exps}"}]
        out = self.chat_json(msgs) or {}
        cat = out.get("category") if out.get("category") in ATTR_ZH else "other"
        return cat, str(out.get("explanation", ""))[:200]

    def learn(self, session: Session, ctx: ClaimContext, final: str, comment: str, ev: db.EvolutionEvent,
              processed: int):
        sub = ctx.claim.subtype
        active = L.load(session)
        mine = [e for e in active if sub in e.subtypes]
        existing = "\n".join(f"- {e.code}（第 {e.version} 版）{e.title}：{e.condition}；处理 {e.action}；"
                             f"适用 {e.subtypes}；check: {e.check}" for e in mine) or "（无）"
        msgs = [{"role": "system", "content": EXTRACT_SYS},
                {"role": "user", "content":
                 f"{self.material(ctx)}\n\n审核员结论：{ACTION_ZH[final]}（{final}）。理由：{comment}\n\n"
                 f"本类型的现有经验：\n{existing}"}]
        last = None
        for attempt in range(self.max_tries):
            out = self.chat_json(msgs)
            if out is None:
                break
            self.on("candidate", attempt=attempt + 1, title=out.get("title"), condition=out.get("condition"),
                    check=out.get("check"), revise=out.get("revise"))
            problem, cand, rep = self.try_candidate(session, ctx, out, final, active)
            last = (out, rep, problem)
            self.on("checked", attempt=attempt + 1, ok=problem is None, problem=problem, replay=_brief(rep))
            if problem is None:
                self.persist(session, cand, out.get("revise"), ctx.claim.claim_no, rep, processed, ev, attempt)
                return
            self.log(f"  候选第 {attempt + 1} 次未通过：{problem[:120]}")
            msgs.append({"role": "user", "content": f"这条经验没有通过检验：{problem}\n请修改后重新输出 JSON。"})
        out, rep, problem = last or ({}, None, "大模型没有给出有效结果")
        code = L.next_code(session)
        session.add(db.Experience(code=code, version=1, title=str(out.get("title") or "未命名")[:120],
                                  condition=str(out.get("condition") or ""), action=action_of(final),
                                  subtypes=list(out.get("subtypes") or [sub]), check=out.get("check"),
                                  status=L.REJECTED, source_cases=[ctx.claim.claim_no], replay=rep,
                                  history=[{"why": f"未通过：{problem}"}], created_at=dt.datetime.now(),
                                  updated_at=dt.datetime.now()))
        ev.outcome = f"候选经验 {code} 未通过检验，不生效：{problem[:150]}"
        self.on("rejected", code=code, problem=problem)
        ev.detail = {"candidate": out, "replay": rep}

    def try_candidate(self, session: Session, ctx: ClaimContext, out: dict, final: str, active: list[L.Exp]):
        """检查一条候选经验。返回 (问题说明或 None, 候选, 回放报告)。"""
        sub = ctx.claim.subtype
        action = out.get("action")
        if action != action_of(final):
            return f"action 应为 {action_of(final)}，与审核员结论一致", None, None
        subtypes = [s for s in (out.get("subtypes") or []) if isinstance(s, str)]
        if sub not in subtypes:
            return f"subtypes 必须包含本单类型 {sub}", None, None
        check = out.get("check")
        if not check:
            return "check 不能为空，请写成可执行检查", None, None
        try:
            validate(check)
        except ExprError as e:
            return f"check 不合法：{e}", None, None
        res, uses = evaluate(check, ctx)
        if res is not True:
            vals = fmt_uses(uses)
            return (f"check 在本单上的结果是 {res}（应为 True；用到的字段 {vals or '无'}）"
                    + (f"。{why_none(uses)}" if res is None else "")), None, None
        revise = out.get("revise")
        if revise and not any(e.code == revise for e in active):
            return f"revise 填写的 {revise} 不是生效中的经验", None, None
        code = revise or "CANDIDATE"
        cand = L.Exp(code, 0, str(out.get("title") or "")[:120], str(out.get("condition") or ""), action, subtypes, check)
        before = active
        after = [e for e in active if e.code != revise] + [cand]
        rep = self.replay(session, before, after, code, ctx.claim.claim_no)
        if self.admitted(rep):
            return None, cand, rep
        reasons = []
        if not rep["trigger_fixed"]:
            reasons.append("没有修正触发它的这张单据")
        if rep["broken"]:
            lines = [self.explain_case(check, b["claim_no"], b["final"], b["after"]) for b in rep["broken"][:3]]
            reasons.append(f"在已审单据上回放，让 {len(rep['broken'])} 张原本判对的单据判错了，例如：\n" + "\n".join(lines))
        if rep["trigger_fixed"] and not rep["broken"] and rep["net"] < self.min_net:
            reasons.append(f"净提升 {rep['net']} 低于要求的 {self.min_net}")
        return "；".join(reasons), cand, rep

    def persist(self, session: Session, cand: L.Exp, revise: str | None, claim_no: str, rep: dict, processed: int,
                ev: db.EvolutionEvent, attempt: int):
        now = dt.datetime.now()
        if revise:
            e = session.scalar(select(db.Experience).where(db.Experience.code == revise))
            e.history = list(e.history or []) + [L._hist(e, f"由 {claim_no} 的复核扩展")]
            e.title, e.condition, e.subtypes, e.check = cand.title, cand.condition, cand.subtypes, cand.check
            e.version += 1
            e.source_cases = list(e.source_cases or []) + [claim_no]
            e.replay, e.updated_at = rep, now
            note = f"{e.code} 修订为第 {e.version} 版（来自 {claim_no}）"
        else:
            e = db.Experience(code=L.next_code(session), version=1, title=cand.title, condition=cand.condition,
                              action=cand.action, subtypes=cand.subtypes, check=cand.check, status=L.ACTIVE,
                              source_cases=[claim_no], replay=rep, history=[], created_at=now, updated_at=now)
            session.add(e)
            note = f"新增 {e.code}「{cand.title}」（来自 {claim_no}）"
        session.flush()
        L.snapshot(session, note, processed)
        ev.outcome = f"{note}；回放 {rep['cases']} 张已审单据：修正 {len(rep['fixed'])} 张，变错 0 张" + \
            (f"（第 {attempt + 1} 次提炼通过）" if attempt else "")
        ev.detail = {"experience": e.code, "version": e.version, "replay": rep}
        self.on("admitted", code=e.code, version=e.version, title=e.title, note=note, replay=_brief(rep))
        self.log(f"  {note}，check: {cand.check}")

    def revise(self, session: Session, ctx: ClaimContext, code: str, comment: str, ev: db.EvolutionEvent,
               processed: int) -> bool:
        e = session.scalar(select(db.Experience).where(db.Experience.code == code))
        if e is None or e.status != L.ACTIVE:
            return False
        active = L.load(session)
        srcs = "、".join(e.source_cases[-5:])
        msgs = [{"role": "system", "content": REVISE_SYS},
                {"role": "user", "content":
                 f"经验 {e.code}（第 {e.version} 版）{e.title}：{e.condition}\n适用 {e.subtypes}，处理 {e.action}\n"
                 f"check: {e.check}\n来源单据：{srcs}\n\n误判的单据：\n{self.material(ctx)}\n\n审核员结论：通过。理由：{comment}"}]
        for attempt in range(self.max_tries):
            out = self.chat_json(msgs)
            if out is None:
                break
            check = out.get("check")
            if not check:
                break
            try:
                validate(check)
            except ExprError as err:
                msgs.append({"role": "user", "content": f"check 不合法：{err}。请修改后重新输出 JSON。"})
                continue
            self.on("candidate", attempt=attempt + 1, title=out.get("title"), condition=out.get("condition"),
                    check=check, revise=e.code)
            res, _ = evaluate(check, ctx)
            if res is not False:
                msgs.append({"role": "user", "content": f"修改后的 check 在这张单据上的结果是 {res}，应为 False。请修改。"})
                continue
            cand = L.Exp(e.code, e.version + 1, str(out.get("title") or e.title)[:120],
                         str(out.get("condition") or e.condition), e.action, list(e.subtypes), check)
            after = [x for x in active if x.code != e.code] + [cand]
            rep = self.replay(session, active, after, e.code, ctx.claim.claim_no)
            if rep["trigger_fixed"] and not rep["broken"]:
                e.history = list(e.history or []) + [L._hist(e, f"在 {ctx.claim.claim_no} 上误判，修订")]
                e.title, e.condition, e.check = cand.title, cand.condition, cand.check
                e.version += 1
                e.replay, e.updated_at = rep, dt.datetime.now()
                session.flush()
                note = f"{e.code} 在 {ctx.claim.claim_no} 上误判，修订为第 {e.version} 版"
                L.snapshot(session, note, processed)
                ev.outcome = note
                ev.detail = {"experience": e.code, "version": e.version, "replay": rep}
                self.on("admitted", code=e.code, version=e.version, title=e.title, note=note, replay=_brief(rep))
                self.log(f"  {note}，check: {check}")
                return True
            lines = [self.explain_case(check, b["claim_no"], b["final"], b["after"]) for b in rep["broken"][:3]]
            msgs.append({"role": "user", "content": "修改后回放没有通过：" +
                         ("没有修正这张单据；" if not rep["trigger_fixed"] else "") +
                         (f"让 {len(rep['broken'])} 张原本判对的单据判错了，例如：\n" + "\n".join(lines) if lines else "") +
                         "\n请修改后重新输出 JSON。"})
        ev.outcome = f"{e.code} 误判，未能修订（帮倒忙 {e.hurt} 次）"
        self.on("rejected", code=e.code, problem="没有找到既能排除这张单据、又不让其他单据判错的修改")
        return False
