
"""LLM providers: Ollama, OpenAI, xAI (Grok), and Groq."""

import os
import requests
from . import config


def get_llm(model: str | None = None, provider: str | None = None):
    provider = provider or config.LLM_PROVIDER
    model = model or config.CHAT_MODELS[provider]

    if provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=model,
            base_url=config.OLLAMA_URL,
            temperature=0,
            num_ctx=config.OLLAMA_NUM_CTX,
        )

    from langchain_openai import ChatOpenAI

    if provider == "xai":
        return ChatOpenAI(
            model=model,
            api_key=os.getenv("XAI_API_KEY"),
            base_url=config.XAI_BASE_URL,
            temperature=0,
        )

    if provider == "groq":
        return ChatOpenAI(
            model=model,
            api_key=os.getenv("GROQ_API_KEY"),
            base_url=config.GROQ_BASE_URL,
            temperature=0,
            max_retries=0,
        )

    return ChatOpenAI(model=model, temperature=0)


def structured(llm, schema, provider: str | None = None):
    """Return structured output for providers supporting tool calling."""
    provider = provider or config.LLM_PROVIDER

    if provider in ("xai", "groq"):
        return llm.with_structured_output(
            schema, method="function_calling"
        )

    return llm.with_structured_output(schema)


def get_embeddings():
    if config.EMBEDDING_PROVIDER == "ollama":
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(
            model=config.EMBEDDING_MODEL,
            base_url=config.OLLAMA_URL,
        )

    from langchain_openai import OpenAIEmbeddings

    return OpenAIEmbeddings(model=config.EMBEDDING_MODEL)


def api_models(base_url: str, api_key: str, provider_name: str) -> list[str]:
    """List models available through an OpenAI-compatible API."""
    try:
        r = requests.get(
            f"{base_url.rstrip('/')}/models",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=15,
        )
        if r.status_code in (401, 403):
            raise RuntimeError(
                f"{provider_name} rejected the API key. "
                "Check the key in your .env file."
            )
        r.raise_for_status()
        return sorted(m["id"] for m in r.json().get("data", []))
    except RuntimeError:
        raise
    except Exception as e:
        raise RuntimeError(
            f"Cannot reach the {provider_name} API at {base_url}: {e}"
        ) from e


def xai_models() -> list[str]:
    return api_models(
        config.XAI_BASE_URL,
        os.getenv("XAI_API_KEY", ""),
        "xAI",
    )


def groq_models() -> list[str]:
    return api_models(
        config.GROQ_BASE_URL,
        os.getenv("GROQ_API_KEY", ""),
        "Groq",
    )



def _validate_credentials(chat_providers: set[str], all_providers: set[str]) -> None:
    """Validate API credentials required by configured providers."""
    required_keys = {
        "openai": "OPENAI_API_KEY",
        "groq": "GROQ_API_KEY",
        "xai": "XAI_API_KEY",
    }

    for provider in all_providers:
        key_name = required_keys.get(provider)
        if key_name and not os.getenv(key_name):
            raise RuntimeError(
                f"{provider} is configured but {key_name} is empty. "
                "Set it in .env."
            )

    if "xai" in chat_providers and not os.getenv("XAI_API_KEY"):
        raise RuntimeError(
            "xAI is configured but XAI_API_KEY is empty. "
            "Set it in .env."
        )


def _validate_remote_models(chat_providers: set[str]) -> None:
    """Verify configured xAI and Groq model IDs."""
    api_providers = {
        "groq": (config.GROQ_BASE_URL, groq_models),
        "xai": (config.XAI_BASE_URL, xai_models),
    }

    for provider in ("groq", "xai"):
        if provider not in chat_providers:
            continue

        _, list_models = api_providers[provider]
        available = list_models()
        wanted = {config.CHAT_MODELS[provider]}

        if config.JUDGE_PROVIDER == provider:
            wanted.add(config.JUDGE_MODEL)

        for model in wanted:
            if model not in available:
                raise RuntimeError(
                    f"{provider} model '{model}' was not found in "
                    f"the API model list. Check "
                    f"{provider.upper()}_CHAT_MODEL and verify "
                    "the model is available to your account."
                )


def _required_ollama_models(chat_providers: set[str]) -> list[str]:
    """Collect the local models required by chat and embeddings."""
    needed = []

    if "ollama" in chat_providers:
        needed.append(config.CHAT_MODELS["ollama"])

    if config.EMBEDDING_PROVIDER == "ollama":
        needed.append(config.EMBEDDING_MODEL)

    return needed


def _validate_ollama_models(needed: list[str]) -> None:
    """Check Ollama connectivity and required downloaded models."""
    if not needed:
        return

    try:
        response = requests.get(
            f"{config.OLLAMA_URL.rstrip('/')}/api/tags",
            timeout=5,
        )
        response.raise_for_status()
        available = {
            model["name"]
            for model in response.json().get("models", [])
        }
    except Exception as exc:
        raise RuntimeError(
            f"Cannot reach Ollama at {config.OLLAMA_URL}. "
            "Start Ollama and verify it is running."
        ) from exc

    for model in needed:
        if model not in available and f"{model}:latest" not in available:
            raise RuntimeError(
                f"Ollama model '{model}' is not downloaded. "
                f"Run: ollama pull {model}"
            )


def preflight(include_judge: bool = False) -> None:
    """Validate credentials, model availability, and local Ollama models."""
    chat_providers = {config.LLM_PROVIDER}

    if include_judge:
        chat_providers.add(config.JUDGE_PROVIDER)

    all_providers = chat_providers | {config.EMBEDDING_PROVIDER}

    _validate_credentials(chat_providers, all_providers)
    _validate_remote_models(chat_providers)

    needed = _required_ollama_models(chat_providers)
    _validate_ollama_models(needed)
