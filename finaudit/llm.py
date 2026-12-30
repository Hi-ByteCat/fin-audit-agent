"""文本大模型客户端（OpenAI 兼容接口，默认 DeepSeek），支持工具调用。

配置读 .env：LLM_API_KEY、LLM_BASE_URL、LLM_MODEL。
请求结果按请求内容的哈希缓存到磁盘：同样的输入重跑不再计费，结果也可复现。
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent


def load_env(path: Path = ROOT / ".env") -> dict:
    env = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return {**env, **{k: v for k, v in os.environ.items() if k.startswith("LLM_")}}


class LLM:
    def __init__(self, cache_dir: Path | None = ROOT / "data" / "cache" / "llm", timeout: float = 120):
        env = load_env()
        self.model = env.get("LLM_MODEL", "deepseek-chat")
        self.base = env.get("LLM_BASE_URL", "https://api.deepseek.com").rstrip("/")
        key = env.get("LLM_API_KEY")
        self.client = httpx.Client(timeout=timeout, headers={"Authorization": f"Bearer {key}"} if key else {})
        self.cache = cache_dir
        if self.cache:
            self.cache.mkdir(parents=True, exist_ok=True)

    def chat(self, messages: list, tools: list | None = None, tool_choice: str | None = None,
             max_tokens: int = 1500, temperature: float = 0.0, json_mode: bool = False) -> dict:
        """返回 {message, usage, cached}。message 是 assistant 消息（可能带 tool_calls）。json_mode 要求输出 JSON 对象。"""
        body = {"model": self.model, "messages": messages, "temperature": temperature, "max_tokens": max_tokens}
        if json_mode:
            body["response_format"] = {"type": "json_object"}
        if tools:
            body["tools"] = tools
            if tool_choice:
                body["tool_choice"] = tool_choice
        key = hashlib.sha256(json.dumps(body, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
        path = self.cache / f"{key[:2]}/{key}.json" if self.cache else None
        if path and path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            return {"message": data["message"], "usage": dict(data["usage"], cached=True), "cached": True}
        last = None
        for attempt in range(4):
            try:
                r = self.client.post(f"{self.base}/chat/completions", json=body)
                if r.status_code in (429, 500, 502, 503, 504):
                    raise httpx.HTTPStatusError(f"HTTP {r.status_code}", request=r.request, response=r)
                r.raise_for_status()
                data = r.json()
                break
            except (httpx.HTTPError, json.JSONDecodeError) as e:
                last = e
                time.sleep(2 * (attempt + 1))
        else:
            raise RuntimeError(f"大模型请求失败：{last}")
        msg = data["choices"][0]["message"]
        msg = {k: v for k, v in msg.items() if k in ("role", "content", "tool_calls") and v is not None}
        usage = {k: data.get("usage", {}).get(k, 0) for k in ("prompt_tokens", "completion_tokens")}
        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"message": msg, "usage": usage}, ensure_ascii=False), encoding="utf-8")
        return {"message": msg, "usage": usage, "cached": False}


def tool(name: str, description: str, properties: dict, required: list[str] | None = None) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required or list(properties)}}}


def run_tools(llm: LLM, messages: list, tools: list, handlers: dict, *, final: set[str], max_turns: int,
              usage: list, trace: list, max_tokens: int = 1500) -> tuple[str | None, dict | None]:
    """工具调用循环。调用到 final 中的工具并且处理函数返回 ok 时结束，返回 (工具名, 参数)。
    最后两轮只提供 final 中的工具，并提示必须给出结论。"""
    final_tools = [t for t in tools if t["function"]["name"] in final]
    for turn in range(max_turns):
        last = turn >= max_turns - 2
        if last and turn == max_turns - 2:
            messages.append({"role": "user", "content": "核实次数已到上限，请根据现有信息立即调用一个结论工具。"})
        res = llm.chat(messages, final_tools if last else tools, max_tokens=max_tokens)
        usage.append(res["usage"])
        msg = res["message"]
        messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            trace.append({"type": "text", "content": (msg.get("content") or "")[:500]})
            messages.append({"role": "user", "content": "请调用一个工具继续：要么继续核实，要么调用审核动作工具给出结论。"})
            continue
        done = None
        for call in calls:
            name = call["function"]["name"]
            try:
                args = json.loads(call["function"].get("arguments") or "{}")
            except json.JSONDecodeError:
                args, out = {}, {"ok": False, "error": "参数不是合法 JSON"}
            else:
                fn = handlers.get(name)
                try:
                    out = fn(**args) if fn else {"ok": False, "error": f"没有工具 {name}"}
                except TypeError as e:  # 参数名不对：把错误告诉模型，让它重试
                    out = {"ok": False, "error": f"参数错误：{e}"}
            trace.append({"type": "tool", "name": name, "args": args, "result": out})
            messages.append({"role": "tool", "tool_call_id": call["id"],
                             "content": json.dumps(out, ensure_ascii=False, default=str)})
            if name in final and out.get("ok") and done is None:
                done = (name, args)
        if done:
            return done
    return None, None
