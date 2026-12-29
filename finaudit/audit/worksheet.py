"""审核工作底稿：所有 Agent 共享的结构化核验项清单。每项带状态、处理方式、制度依据和证据。"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field

PASS, FAIL, UNCERTAIN = "pass", "fail", "uncertain"
REJECT, MATERIALS, APPROVE, ESCALATE = "reject", "request_materials", "approve", "escalate"


@dataclass
class CheckItem:
    code: str              # 核验项编号，如 T_HOTEL_OVER
    title: str             # 核验内容
    ref: str               # 制度条款，如 CL-03
    action: str            # 不通过时的处理：reject / request_materials
    status: str            # pass / fail / uncertain
    detail: str = ""
    evidence: list[dict] = field(default_factory=list)
    source: str = "rule"   # rule（规则引擎）/ llm（大模型补充）
    highlight: bool = False  # 通过但走了例外（如有效特批），摘要里展示细节


@dataclass
class Worksheet:
    claim_no: str
    subtype: str
    items: list[CheckItem] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)       # 材料解析阶段的提示，如低置信度字段
    policies: dict[str, str] = field(default_factory=dict)  # 制度检索结果：条款号 → 原文

    def add(self, item: CheckItem):
        self.items.append(item)

    def failed(self, action: str | None = None) -> list[CheckItem]:
        return [i for i in self.items if i.status == FAIL and (action is None or i.action == action)]

    def uncertain(self) -> list[CheckItem]:
        return [i for i in self.items if i.status == UNCERTAIN]

    def to_dict(self) -> dict:
        return asdict(self)

    def brief(self) -> str:
        """给大模型看的底稿摘要。"""
        lines = []
        for i in self.items:
            if i.status == PASS:
                continue
            ev = "；".join(f"{e['att_no']}.{e['field']}={e['value']}({e['conf']})" for e in i.evidence[:4] if e.get("field"))
            lines.append(f"- [{i.status}] {i.code}（{i.ref}，不通过时{ACTION_ZH[i.action]}）{i.title}：{i.detail}"
                         + (f"。证据：{ev}" if ev else ""))
        for i in self.items:
            if i.status == PASS and i.highlight:
                lines.append(f"- [pass（例外通过）] {i.code}（{i.ref}）{i.title}：{i.detail}")
        passed = [i.code for i in self.items if i.status == PASS]
        lines.append(f"- 已通过的核验项 {len(passed)} 项：{'、'.join(sorted(set(passed)))}")
        return "\n".join(lines)


ACTION_ZH = {REJECT: "驳回", MATERIALS: "退回补充材料", APPROVE: "通过", ESCALATE: "转人工"}


def decide_by_rules(ws: Worksheet) -> tuple[str, str]:
    """只按规则底稿下结论（FY-13：驳回优先于补材料）。有拿不准的项，且没有确定的驳回理由时转人工。"""
    rej, mat, unc = ws.failed(REJECT), ws.failed(MATERIALS), ws.uncertain()
    if rej:
        return REJECT, "；".join(f"{i.title}（{i.ref}）：{i.detail}" for i in rej)
    if unc:
        return ESCALATE, "存在无法确认的核验项：" + "；".join(f"{i.title}：{i.detail}" for i in unc)
    if mat:
        return MATERIALS, "；".join(f"{i.title}（{i.ref}）：{i.detail}" for i in mat)
    return APPROVE, f"全部 {len(ws.items)} 项核验通过"
