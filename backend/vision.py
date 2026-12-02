"""
vision.py - "Scan, then ask": the user shows a photo (webcam or upload) and asks a question about it.

  /api/vision/status    is a vision model available? which one?
  /api/vision/describe  photo -> what object it is + words seen on it (used to search the documents)
  /api/vision/chat      photo + prompt -> answer (the app sends the document excerpts in the prompt)

The photo is sent to Groq and NOT stored anywhere on disk.
Model: picked automatically from the Groq model list (override with vision_model.txt in the project folder).
"""
from net import HTTP, JSONB
import json
import re
import time

import requests
from fastapi import Request
from fastapi.responses import JSONResponse

# newest first; only models that the account's /models list actually returns are used
PREFERRED = ["meta-llama/llama-4-scout-17b-16e-instruct", "meta-llama/llama-4-maverick-17b-128e-instruct",
             "qwen/qwen3.8-27b", "qwen/qwen3.6-27b", "meta-models/muse-spark-open"]
LOOKS_VISION = re.compile(r"vision|llama-4|scout|maverick|qwen3\.\d+-27b|muse|llava", re.I)
DATA_URL = re.compile(r"^data:image/(jpeg|png|webp);base64,[A-Za-z0-9+/=]+$")
MAX_B64 = 4 * 1024 * 1024          # Groq's limit for base64 images

DESCRIBE_PROMPT = (
    "Look at this photo taken by a user wearing smart glasses. Reply with JSON only, no other text: "
    '{"object": "what the main object is, in a few words", '
    '"details": "2-3 sentences: type, brand or model if visible, colour, material, condition and notable features", '
    '"text_seen": "any words, numbers, labels, model numbers or logos you can read, else empty", '
    '"keywords": "6-10 search keywords for finding this object in documents"}'
)


def register(app, provider, get_key, list_models, root, auth=None, spend=None, ai=None):
    cache = {"model": None, "t": 0}
    override = root / "vision_model.txt"

    def vision_model():
        # A use-case can choose its own vision model; active_module is set by the pack route gate.
        if ai is not None and getattr(ai, "config", None) is not None:
            from core.data.tenancy import active_module
            module = active_module.get()
            scoped = ai.config.get("ai.vision_model", module=module) if module else ""
            if scoped:
                return str(scoped).strip()
        if override.exists() and override.read_text().strip():
            return override.read_text().strip().splitlines()[0]
        if cache["model"] and time.time() - cache["t"] < 3600:
            return cache["model"]
        ids = list_models()
        m = next((x for x in PREFERRED if x in ids), None) or next((x for x in ids if LOOKS_VISION.search(x)), None)
        cache.update(model=m, t=time.time())
        return m

    def _warm():                       # look the model up now, so the first "is photo available?" answers instantly
        try:
            vision_model()
        except Exception:
            pass
    import threading
    threading.Thread(target=_warm, daemon=True).start()

    def _supports_vision():
        if ai is not None:
            return ai.supports("vision")
        p = provider()
        return bool(p and p["name"] == "groq")

    def cached_available():
        """Read the local capability snapshot without waiting for model discovery."""
        return bool(cache["model"] or
                    (override.exists() and override.read_text(encoding="utf-8").strip()))

    def call(image, system, user, max_tokens=700):
        if not _supports_vision():
            raise RuntimeError("Photo questions need a Groq key (gsk_...) in grok_api_key.txt")
        model = vision_model()
        if not model:
            raise RuntimeError("No vision model is available on this Groq account")
        if ai is not None:
            return ai.vision(image, system=system, user=user, model=model, max_tokens=max_tokens, timeout=90)
        p = provider()
        msgs = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": [{"type": "text", "text": user},
                                         {"type": "image_url", "image_url": {"url": image}}]}]
        body = {"model": model, "messages": msgs, "temperature": 0.2, "max_tokens": max_tokens}
        if spend:
            spend()                                  # counts against the tenant's daily AI limit (Phase 4)
        for attempt in (1, 2):
            r = HTTP.post(f"{p['base']}/chat/completions", headers={"Authorization": f"Bearer {get_key()}"},
                              json=body, timeout=90)
            if r.status_code != 429 or attempt == 2:
                break
            m = re.search(r"try again in ([\d.]+)s", r.text)
            wait = float(m.group(1)) + 0.5 if m else 3.0
            if wait > 15:
                break
            time.sleep(wait)
        if r.status_code == 429:
            raise RuntimeError("Groq free-tier limit reached (tokens per minute). Wait a few seconds and scan again.")
        if r.status_code != 200:
            raise RuntimeError(f"groq vision ({model}): HTTP {r.status_code} - {r.text[:300]}")
        return r.json()["choices"][0]["message"]["content"] or "", model

    def check(image):
        if not isinstance(image, str) or not DATA_URL.fullmatch(image):
            return "photo must be a JPEG, PNG or WebP data URL"
        if len(image) > MAX_B64:
            return "photo too large (max 4 MB) - take it again at a lower resolution"
        return None

    @app.get("/api/vision/status")
    def vision_status():
        if not _supports_vision():
            return {"available": False, "reason": "needs a Groq key"}
        try:
            m = vision_model()
        except Exception as e:
            return {"available": False, "reason": str(e)[:200]}
        return {"available": bool(m), "model": m or "", "reason": "" if m else "no vision model on this account"}

    def describe(image, hint=""):
        """photo -> {object, details, text_seen, keywords, model}. Raises on a bad photo or an API error.
        Shared by /api/vision/describe and /api/v1/scan (glasses clients)."""
        bad = check(image)
        if bad:
            raise ValueError(bad)
        hint = str(hint or "")[:300]
        out, model = call(image, "", (hint + "\n" if hint else "") + DESCRIBE_PROMPT, 300)
        return _parse_description(out, model)

    @app.post("/api/vision/describe")
    def vision_describe(req: Request, _body=JSONB):
        if auth and not auth.require_user(req):
            return JSONResponse({"error": "sign in first: this uses the AI (paste your access token in Settings)"}, 401)
        b = (_body if _body is not None else {})
        bad = check(b.get("image"))
        if bad:
            return JSONResponse({"error": bad}, 400)
        try:
            return describe(b["image"], b.get("hint", ""))
        except Exception as e:
            return JSONResponse({"error": getattr(e, "reason", str(e))}, 429 if getattr(e, "status", 0) == 429 else 502)

    def _parse_description(out, model):
        txt = re.sub(r"^```(?:json)?|```$", "", out.strip(), flags=re.M).strip()
        m = re.search(r"\{.*\}", txt, re.S)
        d = {}
        if m:
            try:
                d = json.loads(m.group(0))
            except ValueError:
                d = {}
        if not d:                                    # model ignored the JSON instruction: use its text
            d = {"object": txt[:120], "text_seen": "", "keywords": txt[:200]}
        return {"object": str(d.get("object", ""))[:200], "details": str(d.get("details", ""))[:600], "text_seen": str(d.get("text_seen", ""))[:400],
                "keywords": str(d.get("keywords", ""))[:300], "model": model}

    @app.post("/api/vision/chat")
    def vision_chat(req: Request, _body=JSONB):
        if auth and not auth.require_user(req):
            return JSONResponse({"error": "sign in first: this uses the AI (paste your access token in Settings)"}, 401)
        b = (_body if _body is not None else {})
        bad = check(b.get("image"))
        if bad:
            return JSONResponse({"error": bad}, 400)
        try:
            out, model = call(b["image"], str(b.get("system", ""))[:4000], str(b.get("user", ""))[:16000])
        except Exception as e:
            return JSONResponse({"error": getattr(e, "reason", str(e))}, 429 if getattr(e, "status", 0) == 429 else 502)
        return {"text": out, "model": model}

    def read_image(image, prompt, max_tokens):
        bad = check(image)
        if bad:
            raise ValueError(bad)
        content, _ = call(image, "", prompt, max_tokens)
        return content

    # Internal clients share server-selected models and metering.
    return {"describe": describe, "check": check, "status": vision_status,
            "cached_available": cached_available, "read_image": read_image}
