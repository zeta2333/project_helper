from __future__ import annotations

from langchain_openai import ChatOpenAI

from ..config import get_settings


def has_llm_config() -> bool:
    return bool(get_settings().deepseek_api_key.strip())


def chat_model(streaming: bool = False, temperature: float = 0.2) -> ChatOpenAI:
    settings = get_settings()
    if not settings.deepseek_api_key:
        raise RuntimeError("DEEPSEEK_API_KEY 未配置")
    return ChatOpenAI(
        model=settings.deepseek_model,
        api_key=settings.deepseek_api_key,
        base_url=settings.deepseek_base_url,
        temperature=temperature,
        streaming=streaming,
        timeout=120,
    )
