from langchain.chat_models import init_chat_model

from june_backend import config
from june_backend.agent.tools import tools

_options = {"base_url": config.OLLAMA_BASE_URL} if config.OLLAMA_BASE_URL else {}

model = init_chat_model(
    f"ollama:{config.MODEL}",
    temperature=0,
    # With reasoning on, thinking arrives in `additional_kwargs["reasoning_content"]`
    # instead of inline in the text.
    reasoning=config.REASONING,
    **_options,
)

model_with_tools = model.bind_tools(tools)
