from finsight.config import Settings


def make_model(settings: Settings):
    if settings.llm_provider == "ollama":
        from langchain_ollama import ChatOllama

        return ChatOllama(
            model=settings.llm_model,
            base_url=settings.ollama_base_url,
            temperature=0,
            num_ctx=32768,
        )
    from langchain_openai import ChatOpenAI

    api_key = settings.openai_api_key.strip() or settings.llm_api_key.strip()
    if not api_key:
        raise ValueError("Set OPENAI_API_KEY in .env to use OpenAI (or legacy LLM_API_KEY).")
    return ChatOpenAI(
        model=settings.llm_model,
        api_key=api_key,
        temperature=0,
        timeout=60,  # Normal answers take up to about 35 seconds; retry stuck ones sooner.
        max_retries=2,
    )
