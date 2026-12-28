"""调用本地 vLLM 提供的 OpenAI 兼容接口。模型地址可用环境变量覆盖。"""
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import httpx

BASE_URL = os.getenv("VLM_BASE_URL", "http://127.0.0.1:18710/v1")
MODEL = os.getenv("VLM_MODEL", "qwen3-vl-8b")


class VLM:
    def __init__(self, base_url: str = BASE_URL, model: str = MODEL, timeout: float = 300):
        self.model = model
        self.client = httpx.Client(base_url=base_url, timeout=timeout)

    @staticmethod
    def image(path: str | Path) -> dict:
        b64 = base64.b64encode(Path(path).read_bytes()).decode()
        return {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}}

    def chat(self, messages: list, schema: dict | None = None, max_tokens: int = 3000) -> dict:
        body = {"model": self.model, "messages": messages, "temperature": 0, "max_tokens": max_tokens}
        if schema is not None:
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": "result", "schema": schema}}
        r = self.client.post("/chat/completions", json=body)
        r.raise_for_status()
        data = r.json()
        content = data["choices"][0]["message"]["content"]
        return {"content": content, "usage": data.get("usage", {}),
                "finish_reason": data["choices"][0].get("finish_reason")}

    def chat_json(self, messages: list, schema: dict | None = None, max_tokens: int = 3000) -> tuple[dict | None, dict]:
        res = self.chat(messages, schema, max_tokens)
        text = res["content"].strip()
        if text.startswith("```"):
            text = text.strip("`").removeprefix("json").strip()
        try:
            return json.loads(text), res
        except json.JSONDecodeError:
            return None, res
