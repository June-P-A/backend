"""DeepSeek's chat models (`deepseek-flash`, `deepseek-v4-pro`), with thinking mode on or off.

In thinking mode the reply carries the model's thinking as `reasoning_content`. When a request has tools, as every
agent's does, DeepSeek requires each earlier assistant message to send its `reasoning_content` back, or it answers
400. `ChatDeepSeek` keeps the thinking (in `additional_kwargs`) but doesn't send it back, so this does.
"""

from typing import Any
from urllib.parse import urlparse

from langchain_core.messages import AIMessage
from langchain_deepseek import ChatDeepSeek

from june_backend.exceptions import BusinessRuleError

API_BASE = "https://api.deepseek.com"


class DeepSeekChat(ChatDeepSeek):
    def _get_request_payload(self, input_: Any, *, stop: list[str] | None = None, **kwargs: Any) -> dict:
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        # The payload has one message per input message, in the same order.
        messages = self._convert_input(input_).to_messages()
        for original, sent in zip(messages, payload["messages"], strict=True):
            if isinstance(original, AIMessage):
                sent["reasoning_content"] = original.additional_kwargs.get("reasoning_content") or ""
        return payload


def deepseek_model(model_name: str, *, thinking: bool, api_key: str | None, base_url: str | None, temperature: float) -> DeepSeekChat:
    """Without a saved key, `DEEPSEEK_API_KEY` from the environment is used. DeepSeek ignores the temperature
    while thinking."""
    options: dict[str, Any] = {
        "model": model_name,
        "api_base": base_url or API_BASE,
        "temperature": temperature,
        "extra_body": {"thinking": {"type": "enabled" if thinking else "disabled"}},
    }
    if api_key:
        options["api_key"] = api_key
    elif (parsed := urlparse(options["api_base"])).scheme != "https" or parsed.hostname != urlparse(API_BASE).hostname:
        # DEEPSEEK_API_KEY from the environment is only ever sent to DeepSeek itself.
        raise BusinessRuleError("Save an API key for this model: the one in .env is only sent to api.deepseek.com.")
    return DeepSeekChat(**options)
