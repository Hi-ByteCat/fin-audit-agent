# FinAudit Agent

企业财务智能审单 Agent：多模态单据理解 + 有状态审核流程 + 从人工复核中受控自进化。

设计文档见 [docs/design.md](docs/design.md)。当前进度：**第 1 阶段（数据与模拟财务系统）**。

## 目录

```
corpus/                 企业制度（RAG 知识库）与费用标准
  policies/*.md         四份制度，条款带编号，如【CL-03】
  standards.yaml        费用标准，代码读取的唯一来源
finaudit/               主程序
  db.py                 模拟财务系统的数据模型
  workflow.py           单据状态机
datagen/                合成数据（Agent 代码不得导入）
  world.py              虚构企业：部门、员工、预算
  claims.py             生成单据真值并注入违规
  oracle.py             标准答案判定（含隐藏规则）
  render.py             把单据渲染成图片并记录字段坐标
  capture.py            模拟拍照
  build.py              一键构建数据集
tests/
```

## 构建数据集

```bash
conda activate fin-audit
python -m datagen.build          # 约几分钟，输出到 data/
pytest -q
```

## 数据说明

- 企业、员工、酒店、航空公司、供应商均为虚构。
- 所有票据图片带"仿真样例 · 非真实票据"水印，不复刻真实发票的防伪特征和监制章；发票号码以 `YP` 开头，不与真实号段冲突。
- `data/finaudit.db` 只保存系统能看到的信息；标准答案在 `data/dataset/labels.jsonl`，只供评测使用。
