"""Small provider-independent LLM client using the Python standard library."""
import json
import urllib.error
import urllib.request


class LLMError(RuntimeError):
    pass


def _post(url, payload, headers, timeout=75):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:1000]
        raise LLMError(f"LLM provider returned HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise LLMError(f"Could not reach LLM provider: {exc}") from exc


def generate_text(prompt, config, system="You are an evidence-grounded site reliability engineer."):
    provider = (config.get("llm_provider") or "openai").lower()
    api_key = config.get("llm_api_key")
    model = config.get("llm_model")
    if not api_key and provider != "ollama":
        raise LLMError("Set LLM_API_KEY and LLM_PROVIDER in .env to enable AI recovery planning. Ollama can run locally without a key.")
    if provider == "openai":
        model = model or "gpt-4.1-mini"
        base = (config.get("llm_base_url") or "https://api.openai.com/v1").rstrip("/")
        result = _post(base + "/chat/completions", {"model": model, "temperature": 0.2, "response_format": {"type": "json_object"},
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]},
                       {"Authorization": "Bearer " + api_key})
        return result["choices"][0]["message"]["content"]
    if provider == "anthropic":
        model = model or "claude-3-7-sonnet-latest"
        base = (config.get("llm_base_url") or "https://api.anthropic.com").rstrip("/")
        result = _post(base + "/v1/messages", {"model": model, "max_tokens": 2200, "temperature": 0.2,
                       "system": system, "messages": [{"role": "user", "content": prompt}]},
                       {"x-api-key": api_key, "anthropic-version": "2023-06-01"})
        return "\n".join(x.get("text", "") for x in result.get("content", []) if x.get("type") == "text")
    if provider == "gemini":
        model = model or "gemini-2.5-flash"
        base = (config.get("llm_base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        result = _post(base + f"/models/{model}:generateContent?key={api_key}",
                       {"systemInstruction": {"parts": [{"text": system}]},
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json"}}, {})
        return "\n".join(p.get("text", "") for p in result["candidates"][0]["content"].get("parts", []))
    if provider == "ollama":
        model = model or "llama3.1"
        base = (config.get("llm_base_url") or "http://localhost:11434").rstrip("/")
        result = _post(base + "/api/chat", {"model": model, "stream": False, "format": "json",
                       "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}, {})
        return result.get("message", {}).get("content", "")
    raise LLMError("Unsupported LLM_PROVIDER. Choose openai, anthropic, gemini or ollama.")
