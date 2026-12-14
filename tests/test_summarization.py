from langchain.agents.middleware import SummarizationMiddleware
from langchain_core.language_models.fake_chat_models import FakeListChatModel
from langchain_core.messages import AIMessage, HumanMessage


def test_long_conversation_summarizes_older_messages_and_preserves_recent():
    model = FakeListChatModel(
        responses=["Earlier research concerned FCF, debt and reporting periods."]
    )
    middleware = SummarizationMiddleware(
        model=model, trigger=("messages", 40), keep=("messages", 12)
    )
    history = []
    for i in range(24):
        history.extend(
            [
                HumanMessage(content=f"Explain FCF for period {i}"),
                AIMessage(content=f"Evidence {i}"),
            ]
        )
    result = middleware.before_model({"messages": history}, None)
    assert result is not None
    assert result["messages"][-12:] == history[-12:]
    assert any("Earlier research concerned" in str(m.content) for m in result["messages"])
    assert len(result["messages"]) < len(history)
