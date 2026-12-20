from finsight.config import Settings


def make_model(settings: Settings, timeout: int = 60, retries: int = 2, model: str = ""):
    """Research steps are short, so a stuck one is retried soon. Model overrides llm_model."""
    model = model.strip() or settings.llm_model
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=model,
            base_url=settings.ollama_base_url,
            temperature=0,
            num_ctx=32768,
        )
    from langchain_openai import ChatOpenAI

    api_key = settings.openai_api_key.strip() or settings.llm_api_key.strip()
    if not api_key:
        raise ValueError("Set OPENAI_API_KEY in .env to use OpenAI (or legacy LLM_API_KEY).")
    return ChatOpenAI(
        model=model,
        api_key=api_key,
        temperature=0,
        timeout=timeout,  # Normal research steps take up to about 35 seconds.
        max_retries=retries,
    )
