"""Registry of OpenAI-compatible LLM providers a visitor can bring their own
key for.

This demo's speech-to-text (Deepgram), text-to-speech (Rime) and hosting costs
are covered by the project owner, but the conversational LLM calls are not —
they're the one cost that scales with how many strangers try the live demo.
So the web front end asks each visitor for their own API key from one of the
providers below and uses it for the LLM calls ONLY, for that call alone; nothing
is written to disk or logged. Terminal mode (`python agent.py`) is unaffected —
with no key supplied it keeps using DEEPSEEK_API_KEY from .env, exactly as
before.

Every provider here exposes an OpenAI-compatible `/chat/completions` endpoint,
so no new client library is needed — only base_url + model change.
"""
import os

PROVIDERS = {
    "deepseek": {
        "label": "DeepSeek",
        "base_url": "https://api.deepseek.com",
        "default_model": os.environ.get("DEEPSEEK_MODEL", "deepseek-chat"),
        "key_help_url": "https://platform.deepseek.com/api_keys",
        "needs_model_field": False,
    },
    "openai": {
        "label": "OpenAI",
        "base_url": None,  # client default (api.openai.com)
        "default_model": os.environ.get("OPENAI_MODEL", "gpt-4o-mini"),
        "key_help_url": "https://platform.openai.com/api-keys",
        "needs_model_field": False,
    },
    "gemini": {
        "label": "Gemini (Google AI Studio)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "default_model": os.environ.get("GEMINI_MODEL", "gemini-2.0-flash"),
        "key_help_url": "https://aistudio.google.com/apikey",
        "needs_model_field": False,
    },
    "groq": {
        "label": "Groq",
        "base_url": "https://api.groq.com/openai/v1",
        # openai/gpt-oss-120b: Groq's current lineup lists it (and the 20b
        # variant) under "Function Calling / Tool Use", which this agent
        # needs — it binds the booking/verify/intake tools to the LLM.
        # GROQ_MODEL=openai/gpt-oss-20b trades a little quality for speed.
        "default_model": os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        "key_help_url": "https://console.groq.com/keys",
        "needs_model_field": False,
    },
    "openrouter": {
        "label": "OpenRouter",
        "base_url": "https://openrouter.ai/api/v1",
        "default_model": os.environ.get("OPENROUTER_MODEL", "deepseek/deepseek-chat-v3.1:free"),
        "key_help_url": "https://openrouter.ai/keys",
        "needs_model_field": True,
    },
}


def resolve(provider, model=None):
    """Return (base_url, model) for a provider key. Raises KeyError for an
    unknown provider so callers fail loudly instead of silently falling back
    to the host's own DeepSeek key."""
    cfg = PROVIDERS[provider]
    chosen_model = (model or "").strip() if isinstance(model, str) else model
    return cfg["base_url"], (chosen_model or cfg["default_model"])


def public_list():
    """Provider metadata safe to hand to the browser (no keys, obviously)."""
    return {
        name: {
            "label": cfg["label"],
            "default_model": cfg["default_model"],
            "key_help_url": cfg["key_help_url"],
            "needs_model_field": cfg["needs_model_field"],
        }
        for name, cfg in PROVIDERS.items()
    }
