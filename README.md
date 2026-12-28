# FinAudit Agent

企业财务智能审单 Agent：多模态单据理解 + 有状态审核流程 + 从人工复核中受控自进化。

设计文档见 [docs/design.md](docs/design.md)。当前进度：第 1 阶段（数据与模拟财务系统）已完成；**第 2 阶段（单据理解 D0/D1/D2）代码已完成，待 GPU 跑评测**。

## 目录

```
corpus/                 企业制度（RAG 知识库）与费用标准
  policies/*.md         四份制度，条款带编号，如【CL-03】
  standards.yaml        费用标准，代码读取的唯一来源
finaudit/               主程序
  db.py                 模拟财务系统的数据模型
  workflow.py           单据状态机
  docai/                单据理解
    schemas.py          各类单据的抽取字段与关键字段
    ocr.py              OCR（RapidOCR）与缓存
    vlm.py              视觉大模型客户端（vLLM OpenAI 兼容接口）
    extract.py          D0 OCR+文本模型 / D1 视觉模型 / D2 视觉模型+OCR 交叉校验
datagen/                合成数据（Agent 代码不得导入）
  world.py              虚构企业：部门、员工、预算
  claims.py             生成单据真值并注入违规
  oracle.py             标准答案判定（含隐藏规则）
  render.py             把单据渲染成图片并记录字段坐标
  capture.py            模拟拍照
  build.py              一键构建数据集
evaluation/
  docai.py              单据理解评测：字段准确率、证据定位、置信度分层
  ocr_coverage.py       OCR 可召回率（D0/D2 的上限）
scripts/vlm.sh          启停本地视觉模型服务
tests/
```

## 构建数据集

```bash
conda activate fin-audit
python -m datagen.build          # 约几分钟，输出到 data/
pytest -q
```

## 单据理解评测

```bash
bash scripts/vlm.sh start        # Qwen3-VL-8B，需约 20GB 显存；VLM_GPU=编号 指定显卡
python -m evaluation.docai --split test --methods d0,d1,d2
bash scripts/vlm.sh stop
```

测试集 OCR 可召回率：整页能找到正确值 99.6%，在正确位置附近能找到 92.9%（拍照条件差时 89.0%）。

## 数据说明

- 企业、员工、酒店、航空公司、供应商均为虚构。
- 所有票据图片带"仿真样例 · 非真实票据"水印，不复刻真实发票的防伪特征和监制章；发票号码以 `YP` 开头，不与真实号段冲突。
- `data/finaudit.db` 只保存系统能看到的信息；标准答案在 `data/dataset/labels.jsonl`，只供评测使用。
