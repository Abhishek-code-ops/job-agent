import json
import urllib.request
from urllib.parse import urlparse

from .config import config


class OllamaClient:
    def __init__(self, base_url=None, model=None):
        self.base_url = (base_url or config.ollama_base_url).rstrip("/")
        self.model = model or config.ollama_model

    @property
    def is_local(self):
        host = (urlparse(self.base_url).hostname or "").lower()
        return host in {"localhost", "127.0.0.1", "::1"}

    def list_models(self):
        url = self.base_url.removesuffix("/v1") + "/api/tags"
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(url, timeout=8) as response:
            return json.load(response).get("models", [])

    def generate(self, prompt, *, model=None, temperature=0, presence_penalty=0, max_tokens=None, think=None, response_format=None, data_class="personal"):
        if data_class not in {"public", "personal"}:
            raise ValueError("data_class must be 'public' or 'personal'")
        if data_class == "personal" and not self.is_local:
            raise PermissionError("Personal data is restricted to a loopback LLM endpoint")
        chosen = model or self.model
        if not chosen:
            raise ValueError("Set LLM_MODEL or provide --model")
        if think is not None and self.is_local:
            # Ollama's OpenAI-compatible endpoint does not expose its thinking flag.
            url = self.base_url.removesuffix("/v1") + "/api/chat"
            options = {"temperature": temperature, "presence_penalty": presence_penalty}
            if max_tokens is not None:
                options["num_predict"] = max_tokens
            payload_data = {"model": chosen, "messages": [{"role": "user", "content": prompt}], "stream": False, "think": think, "options": options}
            if response_format == "json":
                payload_data["format"] = "json"
        else:
            url = self.base_url.rstrip("/") + "/chat/completions"
            payload_data = {"model": chosen, "messages": [{"role": "user", "content": prompt}], "stream": False, "temperature": temperature, "presence_penalty": presence_penalty}
            if max_tokens is not None:
                payload_data["max_tokens"] = max_tokens
            if response_format == "json":
                payload_data["response_format"] = {"type": "json_object"}
        payload = json.dumps(payload_data).encode()
        request = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({})) if data_class == "personal" else urllib.request.build_opener()
        with opener.open(request, timeout=900) as response:
            result = json.load(response)
            if "/api/chat" in url:
                content = result.get("message", {}).get("content", "")
                usage = {"prompt_tokens": result.get("prompt_eval_count"), "completion_tokens": result.get("eval_count")}
            else:
                content = result.get("choices", [{}])[0].get("message", {}).get("content", "")
                usage = result.get("usage", {})
            return {"response": content, "usage": usage}
