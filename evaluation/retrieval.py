"""制度条款检索评测：BM25 / 向量 / 混合 / 混合 + 重排的 Hit@1、Hit@3、MRR@10。

查询集 evaluation/policy_queries.jsonl：48 条按审单员口吻写的问题，刻意避开条款原文措辞。
用法：python -m evaluation.retrieval
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from finaudit.kb.policy import PolicyKB

HERE = Path(__file__).resolve().parent


def evaluate(kb: PolicyKB, queries: list[dict], name: str, dense_only: bool = False) -> dict:
    import numpy as np
    hit1 = hit3 = mrr = 0.0
    misses = []
    t0 = time.time()
    for q in queries:
        if dense_only:
            from finaudit.kb.policy import QUERY_PREFIX
            v = kb.dense.encode([QUERY_PREFIX + q["q"]])[0]
            ids = [kb.clauses[i].id for i in np.argsort(-(kb.mat @ v))[:10]]
        else:
            ids = [r["id"] for r in kb.search(q["q"], k=10)]
        gold = set(q["gold"])
        rank = next((i + 1 for i, x in enumerate(ids) if x in gold), None)
        hit1 += rank == 1
        hit3 += rank is not None and rank <= 3
        mrr += 1 / rank if rank else 0
        if rank != 1:
            misses.append((q["q"], q["gold"], ids[:3]))
    n = len(queries)
    return {"config": name, "hit@1": round(hit1 / n, 4), "hit@3": round(hit3 / n, 4), "mrr@10": round(mrr / n, 4),
            "ms_per_query": round(1000 * (time.time() - t0) / n), "misses": misses}


def main():
    queries = [json.loads(l) for l in open(HERE / "policy_queries.jsonl", encoding="utf-8")]
    full = PolicyKB(use_dense=True, use_rerank=True)
    rows = []
    bm25 = PolicyKB(use_dense=False, use_rerank=False)
    rows.append(evaluate(bm25, queries, "BM25"))
    rows.append(evaluate(full, queries, "向量（bge-large-zh）", dense_only=True))
    rerank, full.rerank = full.rerank, None
    rows.append(evaluate(full, queries, "BM25 + 向量（RRF）"))
    full.rerank = rerank
    rows.append(evaluate(full, queries, "BM25 + 向量 + 重排"))
    for r in rows:
        print(json.dumps({k: v for k, v in r.items() if k != "misses"}, ensure_ascii=False))
    print("最后一种配置未排第一的查询：")
    for m in rows[-1]["misses"]:
        print("  ", m)


if __name__ == "__main__":
    main()
