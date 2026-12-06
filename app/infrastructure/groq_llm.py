from groq import AsyncGroq

from app.domain.models import ChatTurn, LLMResult, ToolCall


class GroqLLM:
    """LLM adapter over Groq's chat completions API."""

    def __init__(self, model: str, temperature: float = 0.3) -> None:
        self._client = AsyncGroq()  # يقرأ GROQ_API_KEY من البيئة
        self._model = model
        self._temperature = temperature

    @property
    def model(self) -> str:
        return self._model

    async def complete(self, prompt: str) -> LLMResult:
        raw = await self._client.chat.completions.with_raw_response.create(
            model=self._model,
            temperature=self._temperature,
            messages=[{"role": "user", "content": prompt}],
        )
        completion = await raw.parse()
        usage = completion.usage
        return LLMResult(
            answer=completion.choices[0].message.content or "",
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
            total_tokens=usage.total_tokens,
            remaining_requests=raw.headers.get("x-ratelimit-remaining-requests"),
            remaining_tokens=raw.headers.get("x-ratelimit-remaining-tokens"),
        )

    async def chat(self, messages: list[dict], tools: list[dict]) -> ChatTurn:
        """One turn of a tool-calling conversation (OpenAI-compatible function calling)."""
        kwargs: dict = {"model": self._model, "temperature": 0.2, "messages": messages}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"
        completion = await self._client.chat.completions.create(**kwargs)
        msg = completion.choices[0].message
        calls = tuple(
            ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments or "{}")
            for tc in (msg.tool_calls or [])
        )
        usage = completion.usage
        return ChatTurn(
            content=msg.content or "",
            tool_calls=calls,
            total_tokens=usage.total_tokens if usage else 0,
        )
