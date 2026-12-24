# SPDX-FileCopyrightText: 2026 GUDUUOS INC.
# SPDX-License-Identifier: AGPL-3.0-only
"""GuDuu-owned one-shot provider primitives, without an external agent runtime.

The existing runtime owns reservations, dispatch, settlement and cancellation.
This module only serializes a text request and performs one SDK call.
"""
from typing import Any

from openai import AsyncOpenAI
from pydantic import BaseModel, Field


class LLMSettings(BaseModel):
    provider: str = 'openai'
    base_url: str
    api_key: str
    model: str
    max_tokens: int = 2048
    timeout: float = 100
    max_retries: int = 0
    stream: bool = False
    vision: str = 'off'
    extra_body: dict[str, Any] = Field(default_factory=dict)
    extra_headers: dict[str, str] = Field(default_factory=dict)


class Message(BaseModel):
    role: str
    content: str


class LLMResponse(BaseModel):
    content: str | None = None
    usage: dict[str, Any] = Field(default_factory=dict)
    finish_reason: str | None = None
    tool_calls: list[Any] = Field(default_factory=list)


class OpenAIChatLLM:
    def __init__(self, settings):
        self.settings = settings
        self.client = AsyncOpenAI(
            api_key=settings.api_key, base_url=settings.base_url,
            timeout=settings.timeout, max_retries=0)
        from guduu_personal.privacy import privacy_boundary
        privacy_boundary.install_sdk_guard(self.client._client)

    def _wire_messages(self, messages, with_images=False):
        return [message.model_dump(exclude_none=True) for message in messages]

    async def ask(self, messages, **kwargs):
        if kwargs.get('tools'):
            raise RuntimeError('TOOLS_DISABLED')
        response = await self.client.chat.completions.create(
            model=self.settings.model,
            messages=self._wire_messages(messages, False),
            max_tokens=self.settings.max_tokens,
            extra_body=self.settings.extra_body or None,
            stream=False)
        usage = response.usage.model_dump(exclude_none=True) if response.usage else {}
        if not response.choices:
            return LLMResponse(usage=usage)
        choice = response.choices[0]
        message = choice.message
        calls = list(message.tool_calls or [])
        if message.function_call:
            calls.append(message.function_call)
        return LLMResponse(content=message.content, usage=usage,
                           finish_reason=choice.finish_reason, tool_calls=calls)

    async def close(self):
        await self.client.close()


class PromptAgent:
    def __init__(self, llm, audit):
        self.llm = llm
        self.audit = audit
        self.messages = []

    async def run(self, text):
        messages = [Message(role='system', content=self.build_system_prompt(text)),
                    *self.messages, Message(role='user', content=text)]
        result = await self.llm.ask(messages)
        self.audit.record('assistant_message', usage=result.usage)
        return result.content
