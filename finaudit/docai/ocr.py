"""OCR（RapidOCR，PP-OCR 模型的 ONNX 版），结果按图片缓存成 JSON。"""
from __future__ import annotations

import json
import threading
from pathlib import Path


class OCR:
    def __init__(self, cache_dir: str | Path):
        self.cache = Path(cache_dir)
        self.cache.mkdir(parents=True, exist_ok=True)
        self._engine = None
        self._lock = threading.Lock()

    def _get_engine(self):
        if self._engine is None:
            from rapidocr import RapidOCR
            self._engine = RapidOCR()
        return self._engine

    def lines(self, image_path: str | Path) -> list[dict]:
        """返回 [{text, box: [x0,y0,x1,y1], quad, score}]，按从上到下、从左到右排序。"""
        image_path = Path(image_path)
        cached = self.cache / f"{image_path.stem}.json"
        if cached.exists():
            return json.loads(cached.read_text(encoding="utf-8"))
        with self._lock:  # onnxruntime 会用满所有 CPU 核，串行跑即可
            r = self._get_engine()(str(image_path))
        out = []
        if r.boxes is not None:
            for quad, txt, score in zip(r.boxes, r.txts, r.scores):
                xs, ys = [p[0] for p in quad], [p[1] for p in quad]
                out.append(dict(text=txt, box=[int(min(xs)), int(min(ys)), int(max(xs)) + 1, int(max(ys)) + 1],
                                quad=[[float(x), float(y)] for x, y in quad], score=round(float(score), 4)))
        out.sort(key=lambda l: ((l["box"][1] + l["box"][3]) // 40, l["box"][0]))
        cached.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
        return out


def as_text(lines: list[dict]) -> str:
    """按行拼成文字：纵向位置相近的放在同一行，用空格分开。"""
    rows: list[list[dict]] = []
    for l in sorted(lines, key=lambda l: (l["box"][1] + l["box"][3]) / 2):
        cy = (l["box"][1] + l["box"][3]) / 2
        h = l["box"][3] - l["box"][1]
        if rows:
            last = rows[-1]
            lcy = sum((x["box"][1] + x["box"][3]) / 2 for x in last) / len(last)
            if abs(cy - lcy) < max(10, 0.5 * h):
                last.append(l)
                continue
        rows.append([l])
    return "\n".join("  ".join(x["text"] for x in sorted(r, key=lambda x: x["box"][0])) for r in rows)
