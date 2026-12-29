"""制度条款检索：按【条款号】切分，BM25 + 向量（bge-large-zh）用 RRF 融合，再用 bge-reranker 重排。

向量和重排模型在 CPU 上运行；条款向量缓存在 data/cache/kb/。模型不可用时退化为只用 BM25。
"""
from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
MODEL_HUB = Path(os.getenv("MODELSCOPE_CACHE", Path.home() / ".cache/modelscope/hub")) / "models"
EMBED_MODEL = os.getenv("KB_EMBED_MODEL", str(MODEL_HUB / "BAAI/bge-large-zh-v1.5"))
RERANK_MODEL = os.getenv("KB_RERANK_MODEL", str(MODEL_HUB / "BAAI/bge-reranker-v2-m3"))
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："
_CLAUSE = re.compile(r"【([A-Z]{2}-\d{2})】")


@dataclass
class Clause:
    id: str
    doc: str
    chapter: str
    text: str

    def render(self) -> str:
        return f"【{self.id}】（{self.doc}）{self.text}"


def load_clauses(policy_dir: Path = ROOT / "corpus" / "policies") -> list[Clause]:
    out = []
    for p in sorted(policy_dir.glob("*.md")):
        doc, chapter, cur = p.stem.split("-", 1)[-1], "", None
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                chapter = line[3:].strip()
                continue
            if line.startswith("#") or line.startswith(">"):
                continue
            m = _CLAUSE.match(line)
            if m:
                cur = Clause(m[1], doc, chapter, line[m.end():].strip())
                out.append(cur)
            elif cur is not None and line.strip():
                cur.text += "\n" + line.strip()
    return out


class PolicyKB:
    def __init__(self, use_dense: bool = True, use_rerank: bool = True, cache_dir: Path = ROOT / "data" / "cache" / "kb"):
        import jieba
        from rank_bm25 import BM25Okapi
        jieba.setLogLevel(60)
        self.clauses = load_clauses()
        self.by_id = {c.id: c for c in self.clauses}
        self._tok = lambda s: [w for w in jieba.lcut(s) if w.strip() and not re.fullmatch(r"[\W_]+", w)]
        self.bm25 = BM25Okapi([self._tok(f"{c.doc} {c.chapter} {c.text}") for c in self.clauses])
        self.cache = cache_dir
        self.dense = self.rerank = None
        self._lock = threading.Lock()
        self._memo: dict = {}
        if use_dense:
            try:
                self.dense = _Embedder(EMBED_MODEL)
                self.mat = self._clause_vectors()
            except Exception as e:  # 模型或 torch 不可用：只用 BM25
                print(f"[kb] 向量模型不可用，只用 BM25：{e}")
                self.dense = None
        if use_rerank:
            try:
                self.rerank = _Reranker(RERANK_MODEL)
            except Exception as e:
                print(f"[kb] 重排模型不可用：{e}")

    def _clause_vectors(self):
        import hashlib

        import numpy as np
        self.cache.mkdir(parents=True, exist_ok=True)
        texts = [c.render() for c in self.clauses]
        key = hashlib.md5(("\n".join(texts) + EMBED_MODEL).encode()).hexdigest()[:12]  # 条款或模型变了就重算
        path = self.cache / f"clauses-{key}.npy"
        if path.exists():
            return np.load(path)
        mat = self.dense.encode(texts)
        np.save(path, mat)
        return mat

    def get(self, clause_id: str) -> Clause | None:
        return self.by_id.get(clause_id)

    def search(self, query: str, k: int = 3, pool: int = 12) -> list[dict]:
        key = (query, k, pool, self.dense is not None, self.rerank is not None)
        if key not in self._memo:  # 重排在 CPU 上约 10 秒一次，相同查询直接复用
            self._memo[key] = self._search(query, k, pool)
        return self._memo[key]

    def _search(self, query: str, k: int, pool: int) -> list[dict]:
        import numpy as np
        bm = self.bm25.get_scores(self._tok(query))
        rank_lists = [list(np.argsort(-bm))[:pool]]
        if self.dense is not None:
            with self._lock:
                q = self.dense.encode([QUERY_PREFIX + query])[0]
            rank_lists.append(list(np.argsort(-(self.mat @ q)))[:pool])
        rrf: dict[int, float] = {}
        for lst in rank_lists:
            for r, i in enumerate(lst):
                rrf[int(i)] = rrf.get(int(i), 0.0) + 1.0 / (60 + r)
        cand = sorted(rrf, key=lambda i: -rrf[i])[:pool]
        if self.rerank is not None:
            with self._lock:
                scores = self.rerank.score(query, [self.clauses[i].render() for i in cand])
            cand = [i for _, i in sorted(zip(scores, cand), key=lambda x: -x[0])]
        return [{"id": self.clauses[i].id, "doc": self.clauses[i].doc, "text": self.clauses[i].text} for i in cand[:k]]


class _Embedder:
    def __init__(self, path: str):
        import torch
        from transformers import AutoModel, AutoTokenizer
        torch.set_num_threads(max(1, (os.cpu_count() or 4) - 1))
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModel.from_pretrained(path).eval()

    def encode(self, texts: list[str]):
        import torch
        out = []
        with torch.inference_mode():
            for i in range(0, len(texts), 16):
                b = self.tok(texts[i:i + 16], padding=True, truncation=True, max_length=512, return_tensors="pt")
                v = self.model(**b).last_hidden_state[:, 0]
                out.append(torch.nn.functional.normalize(v, dim=-1))
        return torch.cat(out).numpy()


class _Reranker:
    def __init__(self, path: str):
        from transformers import AutoModelForSequenceClassification, AutoTokenizer
        self.tok = AutoTokenizer.from_pretrained(path)
        self.model = AutoModelForSequenceClassification.from_pretrained(path).eval()

    def score(self, query: str, docs: list[str]) -> list[float]:
        import torch
        with torch.inference_mode():
            b = self.tok([[query, d] for d in docs], padding=True, truncation=True, max_length=512, return_tensors="pt")
            return self.model(**b).logits.view(-1).float().tolist()


_KB: PolicyKB | None = None


def get_kb(**kw) -> PolicyKB:
    global _KB
    if _KB is None:
        _KB = PolicyKB(**kw)
    return _KB
