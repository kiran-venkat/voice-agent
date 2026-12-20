"""Minimal client for a local Ollama server. Local only: any host other than localhost is refused,
so these evals can never reach a paid API."""
import hashlib
import json
import time
from urllib.parse import urlparse

import httpx

OLLAMA_URL = "http://localhost:11434"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}


def _check_local(url: str) -> None:
    """Refuse anything that is not a local Ollama."""
    if urlparse(url).hostname not in LOCAL_HOSTS:
        raise SystemExit(f"Refusing to call {url}: answer evals use a local Ollama only (no paid APIs).")


def sha(obj: object) -> str:
    """sha256 of a JSON-serialisable object (sorted keys) or a string."""
    data = obj if isinstance(obj, str) else json.dumps(obj, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(data.encode()).hexdigest()


async def model_info(model: str, url: str = OLLAMA_URL) -> dict:
    """{model, ollama_version, digest, quantization, parameter_size} of an installed model."""
    _check_local(url)
    async with httpx.AsyncClient(base_url=url, timeout=30) as client:
        version = (await client.get("/api/version")).json()["version"]
        tags = (await client.get("/api/tags")).json()["models"]
    entry = next((m for m in tags if m["name"] == model), None)
    if entry is None:
        raise SystemExit(f"Ollama model {model} is not installed")
    details = entry.get("details", {})
    return {"model": model, "ollama_version": version, "digest": entry["digest"],
            "quantization": details.get("quantization_level"), "parameter_size": details.get("parameter_size")}


async def chat(messages: list[dict], *, model: str, options: dict, tools: list[dict] | None = None,
               fmt: dict | None = None, url: str = OLLAMA_URL, timeout: float = 600) -> dict:
    """One non-streaming /api/chat call with thinking off. Returns the response plus wall_ms."""
    _check_local(url)
    body: dict = {"model": model, "messages": messages, "stream": False, "think": False, "options": options}
    if tools:
        body["tools"] = tools
    if fmt:
        body["format"] = fmt
    started = time.perf_counter()
    async with httpx.AsyncClient(base_url=url, timeout=timeout) as client:
        resp = await client.post("/api/chat", json=body)
    resp.raise_for_status()
    data = resp.json()
    data["wall_ms"] = round((time.perf_counter() - started) * 1000, 1)
    return data
