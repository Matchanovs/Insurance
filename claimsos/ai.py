"""AI providers for reading claim documents, chosen on the dashboard's Settings page.

- gemini:    Google Gemini (REST, see gemini.py)
- openai:    OpenAI and every service with an OpenAI-compatible API
             (DeepSeek, Groq, OpenRouter, Mistral, xAI, a local server ...)
- anthropic: Claude, through the official Anthropic SDK

Every provider answers the same two questions (which document is this file,
and what data does it hold) through DocumentAI in gemini.py.

Privacy: with AI on, claim documents (personal and medical data) are sent to
the chosen provider for processing.
"""
from __future__ import annotations

import base64
import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from .gemini import DocumentAI, GeminiClassifier, GeminiError, json_schema, normal_mime, scrub

log = logging.getLogger(__name__)

AIError = GeminiError
MAX_FILE_BYTES = 15 * 1024 * 1024
IMAGE_MIME = {"image/jpeg", "image/png", "image/webp", "image/gif"}

# shown on the Settings page; "kind" says which client talks to it
PROVIDERS = {
    "gemini": {"label": "Google Gemini", "kind": "gemini", "base_url": "",
               "model": "gemini-flash-latest", "keys": "https://aistudio.google.com/apikey"},
    "openai": {"label": "OpenAI (ChatGPT)", "kind": "openai", "base_url": "https://api.openai.com/v1",
               "model": "", "keys": "https://platform.openai.com/api-keys"},
    "anthropic": {"label": "Anthropic (Claude)", "kind": "anthropic", "base_url": "",
                  "model": "claude-opus-5-5", "keys": "https://platform.claude.com/settings/keys"},
    "openrouter": {"label": "OpenRouter (ko'p modellar)", "kind": "openai", "base_url": "https://openrouter.ai/api/v1",
                   "model": "", "keys": "https://openrouter.ai/keys"},
    "deepseek": {"label": "DeepSeek", "kind": "openai", "base_url": "https://api.deepseek.com/v1",
                 "model": "", "keys": "https://platform.deepseek.com/api_keys"},
    "groq": {"label": "Groq", "kind": "openai", "base_url": "https://api.groq.com/openai/v1",
             "model": "", "keys": "https://console.groq.com/keys"},
    "mistral": {"label": "Mistral", "kind": "openai", "base_url": "https://api.mistral.ai/v1",
                "model": "", "keys": "https://console.mistral.ai/api-keys"},
    "custom": {"label": "Boshqa (OpenAI'ga mos API)", "kind": "openai", "base_url": "",
               "model": "", "keys": ""},
}

_JSON_RULE = ("\n\nAnswer with one JSON object only, no other text. It must follow this JSON Schema "
              "(use null for anything the document does not show):\n")


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        text = text[start:end + 1] if start >= 0 < end else text
    try:
        out = json.loads(text)
    except json.JSONDecodeError as exc:
        raise AIError("the AI gave no usable answer") from exc
    if not isinstance(out, dict):
        raise AIError("the AI gave no usable answer")
    return out


class OpenAICompatible(DocumentAI):
    """Chat Completions API, spoken by OpenAI and many other services."""
    provider = "openai"

    def __init__(self, api_key: str, model: str, base_url: str = "https://api.openai.com/v1",
                 timeout: int = 60, retries: int = 2):
        if not model:
            raise AIError("model is not set")
        self.api_key, self.model, self.timeout, self.retries = api_key, model, timeout, retries
        self.base_url = (base_url or "https://api.openai.com/v1").rstrip("/")
        host = urllib.parse.urlparse(self.base_url).hostname or ""
        # PDFs go as files where the service reads them; elsewhere their text is sent
        self.pdf_files = host.endswith(("openai.com", "openrouter.ai"))
        self.reads = ("image", "pdf") if self.pdf_files else ("image",)
        self.temperature = True

    def _post(self, payload: dict) -> dict:  # pragma: no cover - network
        req = urllib.request.Request(
            self.base_url + "/chat/completions", data=json.dumps(payload).encode(), method="POST",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.api_key}"})
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read())

    def _call(self, payload: dict) -> dict:
        last = None
        for attempt in range(self.retries + 1):
            try:
                return self._post(payload)
            except urllib.error.HTTPError as exc:
                last = exc
                if exc.code not in (429, 500, 502, 503, 504):
                    try:
                        detail = exc.read().decode("utf-8", "replace")[:300]
                    except Exception:
                        detail = ""
                    raise AIError(scrub(f"AI HTTP {exc.code} {detail}".strip(), self.api_key)) from exc
            except (urllib.error.URLError, TimeoutError) as exc:
                last = exc
            time.sleep(2 * (attempt + 1))
        raise AIError(scrub(f"AI not reachable: {last}", self.api_key))

    def _file_part(self, filename: str, data: bytes, mime: str | None, text: str) -> dict:
        mime = normal_mime(filename, mime)
        if data and len(data) <= MAX_FILE_BYTES:
            b64 = base64.b64encode(data).decode()
            if mime in IMAGE_MIME:
                return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}}
            if mime == "application/pdf" and self.pdf_files:
                return {"type": "file", "file": {"filename": filename, "file_data": f"data:{mime};base64,{b64}"}}
        if text.strip():
            return {"type": "text", "text": "File text:\n" + text[:30000]}
        raise AIError("this AI service can't read this file type")

    def _ask(self, content: list[dict], schema: dict) -> dict:
        payload = {"model": self.model, "messages": [{"role": "user", "content": content}],
                   "response_format": {"type": "json_object"}}
        if self.temperature:
            payload["temperature"] = 0
        try:
            resp = self._call(payload)
        except AIError as exc:
            msg = str(exc).lower()
            if " 400 " not in f" {exc} ":
                raise
            if self.temperature and "temperature" in msg:
                self.temperature = False          # some reasoning models take only the default
                payload.pop("temperature", None)
            elif "response_format" in msg:
                payload.pop("response_format", None)
            else:
                raise
            resp = self._call(payload)
        try:
            return _parse_json(resp["choices"][0]["message"]["content"])
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("the AI gave no usable answer") from exc

    def _ask_doc(self, prompt, filename, data, mime, text, schema) -> dict:
        rule = _JSON_RULE + json.dumps(json_schema(schema), ensure_ascii=False)
        content = [{"type": "text", "text": prompt + rule}, self._file_part(filename, data, mime, text)]
        return self._ask(content, schema)

    def ping(self) -> str:
        out = self._ask([{"type": "text", "text": 'Reply with the JSON object {"ok": true}.'}], {})
        return "javob keldi" if out.get("ok") else "javob g'alati"


class ClaudeReader(DocumentAI):
    """Claude through the official Anthropic SDK, with structured outputs."""
    provider = "anthropic"

    def __init__(self, api_key: str, model: str = "claude-opus-5-5", timeout: int = 120):
        import anthropic
        self._anthropic = anthropic
        self.api_key = api_key
        self.model = model or "claude-opus-5-5"
        self.client = anthropic.Anthropic(api_key=api_key, timeout=timeout, max_retries=2)

    def _file_block(self, filename: str, data: bytes, mime: str | None, text: str) -> dict:
        mime = normal_mime(filename, mime)
        if data and len(data) <= MAX_FILE_BYTES:
            b64 = base64.standard_b64encode(data).decode()
            if mime in IMAGE_MIME:
                return {"type": "image", "source": {"type": "base64", "media_type": mime, "data": b64}}
            if mime == "application/pdf":
                return {"type": "document", "source": {"type": "base64", "media_type": mime, "data": b64}}
        if text.strip():
            return {"type": "text", "text": "File text:\n" + text[:30000]}
        raise AIError("Claude can't read this file type")

    def _create(self, content: list[dict], schema: dict) -> dict:
        a = self._anthropic
        kwargs = dict(
            model=self.model, max_tokens=16000,
            messages=[{"role": "user", "content": content}],
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
        )
        try:
            if self.model.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")):
                # if a safety check declines, the API retries on a suitable model itself
                resp = self.client.beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs)
            else:
                resp = self.client.messages.create(**kwargs)
        except a.AuthenticationError as exc:
            raise AIError("Claude: the API key was not accepted") from exc
        except a.PermissionDeniedError as exc:
            raise AIError("Claude: this key may not use this model") from exc
        except a.NotFoundError as exc:
            raise AIError(f"Claude: model {self.model!r} not found") from exc
        except a.RateLimitError as exc:
            raise AIError("Claude: rate limit reached, try again later") from exc
        except a.BadRequestError as exc:
            raise AIError(scrub(f"Claude: request refused: {exc.message}"[:300], self.api_key)) from exc
        except a.APIStatusError as exc:
            raise AIError(f"Claude: API error {exc.status_code}") from exc
        except a.APIConnectionError as exc:
            raise AIError("Claude: not reachable") from exc
        if resp.stop_reason == "refusal":
            raise AIError("Claude declined to read this file")
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
        return _parse_json(text)

    def _ask_doc(self, prompt, filename, data, mime, text, schema) -> dict:
        block = self._file_block(filename, data, mime, text)
        return self._create([block, {"type": "text", "text": prompt}], json_schema(schema))

    def ping(self) -> str:
        out = self._create([{"type": "text", "text": "Reply with ok set to true."}],
                           {"type": "object", "properties": {"ok": {"type": "boolean"}},
                            "required": ["ok"], "additionalProperties": False})
        return "javob keldi" if out.get("ok") else "javob g'alati"


def build_reader(provider: str, api_key: str, model: str = "", base_url: str = "") -> DocumentAI | None:
    """The AI reader for these settings, or None when AI is off (no key)."""
    if not api_key:
        return None
    preset = PROVIDERS.get(provider or "gemini", PROVIDERS["custom"])
    kind = preset["kind"]
    model = (model or preset["model"]).strip()
    if kind == "gemini":
        return GeminiClassifier(api_key, model or "gemini-flash-latest")
    if kind == "anthropic":
        return ClaudeReader(api_key, model)
    return OpenAICompatible(api_key, model, (base_url or preset["base_url"]).strip())
