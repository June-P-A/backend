from langchain.chat_models import init_chat_model

from june_backend.agent.tools import tools

model = init_chat_model(
    "ollama:qwen3.5:0.8b",
    temperature=0,
)

model_with_tools = model.bind_tools(tools)
