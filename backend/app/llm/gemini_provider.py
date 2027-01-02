import logging
import random
import re
import time
from typing import Any, TypeVar

from google import genai
from google.genai import _transformers as genai_transformers, errors as genai_errors, types
import httpx2
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.llm.base import (
    ClaimSemanticOutput,
    CombinedSynthesisOutput,
    LLMProvider,
    LLMProviderError,
    LLMResult,
    LLMUsage,
    QuestionInterpretationOutput,
    QuestionRouteOutput,
    RAGAnswerOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.llm.prompts import (
    ANSWER_GENERATION_SYSTEM_PROMPT,
    CLAIM_VERIFICATION_SYSTEM_PROMPT,
    COMBINED_INVESTIGATION_SYSTEM_PROMPT,
    QUESTION_UNDERSTANDING_SYSTEM_PROMPT,
    RAG_ANSWER_SYSTEM_PROMPT,
    SQL_GENERATION_SYSTEM_PROMPT,
    build_answer_generation_input,
    build_claim_verification_input,
    build_combined_investigation_input,
    build_question_understanding_input,
    build_rag_answer_input,
    build_sql_generation_input,
)

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)

_REFUSAL_FINISH_REASONS = frozenset({"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"})
_RETRY_AFTER_RE = re.compile(r"(?:retry\s+(?:in|after)\s+)(\d+(?:\.\d+)?)\s*s", re.IGNORECASE)
_PERMANENT_QUOTA_MARKERS = (
    "billing",
    "credit",
    "insufficient",
    "perday",
    "per_day",
    "daily",
    "monthly",
    "limit: 0",
    "plan",
)


class GeminiProvider(LLMProvider):
    """Google Gemini API adapter using google-genai and Pydantic Structured Outputs."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        max_output_tokens: int | None = None,
        client: genai.Client | None = None,
    ):
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model = model or settings.GEMINI_MODEL
        self.timeout_seconds = timeout_seconds or settings.GEMINI_TIMEOUT_SECONDS
        self.max_retries = settings.GEMINI_MAX_RETRIES if max_retries is None else max_retries
        self.max_output_tokens = max_output_tokens or settings.GEMINI_MAX_OUTPUT_TOKENS
        self._client = client

    def _get_client(self) -> genai.Client:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise LLMProviderError(
                "configuration_error",
                "Gemini API key is not configured (GEMINI_API_KEY).",
                provider=self.provider_name,
                model=self.model,
            )
        self._client = genai.Client(
            api_key=self.api_key.strip(),
            http_options=types.HttpOptions(timeout=int(self.timeout_seconds * 1000)),
        )
        return self._client

    def _extract_usage(self, response: Any, latency_ms: int) -> LLMUsage:
        raw_usage = getattr(response, "usage_metadata", None)
        input_tokens = getattr(raw_usage, "prompt_token_count", None) if raw_usage is not None else None
        output_tokens = getattr(raw_usage, "candidates_token_count", None) if raw_usage is not None else None
        total_tokens = getattr(raw_usage, "total_token_count", None) if raw_usage is not None else None
        return LLMUsage(
            provider=self.provider_name,
            model=str(getattr(response, "model_version", None) or self.model),
            input_tokens=input_tokens if isinstance(input_tokens, int) else None,
            output_tokens=output_tokens if isinstance(output_tokens, int) else None,
            total_tokens=total_tokens if isinstance(total_tokens, int) else None,
            latency_ms=latency_ms,
            status="completed",
        )

    def _check_response_status(self, response: Any, latency_ms: int) -> None:
        prompt_feedback = getattr(response, "prompt_feedback", None)
        if prompt_feedback is not None and getattr(prompt_feedback, "block_reason", None):
            raise LLMProviderError(
                "refusal",
                "Model blocked the prompt due to safety policy.",
                provider=self.provider_name,
                model=self.model,
                latency_ms=latency_ms,
            )
        candidates = getattr(response, "candidates", None) or ()
        if candidates:
            finish_reason = str(getattr(candidates[0], "finish_reason", "") or "").upper()
            # Normalize Enum-style strings like "FinishReason.STOP"
            finish_short = finish_reason.rsplit(".", 1)[-1]
            if finish_short in _REFUSAL_FINISH_REASONS:
                raise LLMProviderError(
                    "refusal",
                    f"Model refused request (finish_reason={finish_short}).",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            if finish_short == "MAX_TOKENS":
                raise LLMProviderError(
                    "incomplete_response",
                    "Model returned an incomplete structured response (max tokens reached).",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )

    @staticmethod
    def _extract_retry_after_seconds(exc: genai_errors.APIError, msg_lower: str) -> float | None:
        resp = getattr(exc, "response", None)
        headers = getattr(resp, "headers", None) if resp is not None else None
        if headers:
            raw_hdr = headers.get("retry-after") or headers.get("Retry-After")
            if raw_hdr is not None:
                try:
                    return max(0.0, float(raw_hdr))
                except (TypeError, ValueError):
                    pass
        match = _RETRY_AFTER_RE.search(msg_lower)
        if match:
            try:
                return max(0.0, float(match.group(1)))
            except ValueError:
                return None
        return None

    def _classify_api_error(
        self, exc: genai_errors.APIError, latency_ms: int
    ) -> tuple[LLMProviderError, bool, float | None]:
        """Map google-genai APIError to sanitized LLMProviderError, retryable flag, and retry-after hint."""
        code = int(getattr(exc, "code", 0) or 0)
        msg_lower = str(getattr(exc, "message", "") or str(exc)).lower()

        if code in (401, 403) or "api_key_invalid" in msg_lower or "api key not valid" in msg_lower:
            return (
                LLMProviderError(
                    "authentication_error",
                    "Gemini authentication failed. Check GEMINI_API_KEY.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ),
                False,
                None,
            )
        if code == 404 or ("not found" in msg_lower and "model" in msg_lower):
            return (
                LLMProviderError(
                    "model_unavailable",
                    f"Configured Gemini model '{self.model}' is unavailable.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ),
                False,
                None,
            )
        if code == 429:
            if any(k in msg_lower for k in _PERMANENT_QUOTA_MARKERS):
                return (
                    LLMProviderError(
                        "billing_quota_exceeded",
                        "Gemini API quota or billing limit is exhausted.",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    ),
                    False,
                    None,
                )
            retry_hint = self._extract_retry_after_seconds(exc, msg_lower)
            return (
                LLMProviderError(
                    "rate_limit",
                    "Gemini rate limit exceeded.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ),
                True,
                retry_hint,
            )
        if code == 400:
            return (
                LLMProviderError(
                    "invalid_request",
                    "Gemini rejected the request.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ),
                False,
                None,
            )
        if code >= 500 or code in (408,):
            return (
                LLMProviderError(
                    "provider_error",
                    f"Gemini experienced a server error ({code}).",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ),
                True,
                None,
            )
        return (
            LLMProviderError(
                "provider_error",
                f"Gemini returned an unexpected status ({code}).",
                provider=self.provider_name,
                model=self.model,
                latency_ms=latency_ms,
            ),
            False,
            None,
        )

    def _execute_with_retry(self, fn) -> tuple[Any, int]:
        attempts = self.max_retries + 1
        last_exc: LLMProviderError | None = None

        for attempt in range(1, attempts + 1):
            t0 = time.monotonic()
            retry_hint: float | None = None
            try:
                response = fn()
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                self._check_response_status(response, latency_ms)
                return response, latency_ms
            except LLMProviderError:
                raise
            except genai_errors.APIError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                mapped, retryable, retry_hint = self._classify_api_error(exc, latency_ms)
                if not retryable:
                    raise mapped from exc
                last_exc = mapped
            except (httpx2.TimeoutException, TimeoutError) as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                last_exc = LLMProviderError(
                    "timeout",
                    "Gemini request timed out.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            except (httpx2.TransportError, ConnectionError, OSError) as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                last_exc = LLMProviderError(
                    "network_error",
                    "Network error while contacting Gemini.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )

            logger.warning(
                "Transient LLM error attempt=%s/%s category=%s model=%s latency_ms=%s",
                attempt,
                attempts,
                last_exc.category if last_exc else "unknown",
                self.model,
                last_exc.latency_ms if last_exc else 0,
            )
            if attempt < attempts:
                base_delay = min(8.0, 0.5 * (2 ** (attempt - 1)))
                if retry_hint is not None:
                    base_delay = max(base_delay, min(retry_hint, 15.0))
                time.sleep(base_delay + random.uniform(0.0, 0.25))

        assert last_exc is not None
        raise last_exc

    def generate_text(
        self,
        *,
        instructions: str,
        user_input: str,
        tools: list[Any] | None = None,
    ) -> tuple[str, list[dict[str, Any]], LLMUsage]:
        """Generate text and optionally inspect proposed function calls without auto-executing them."""
        client = self._get_client()
        config_kwargs: dict[str, Any] = {
            "system_instruction": instructions,
            "max_output_tokens": self.max_output_tokens,
            "temperature": 0.0,
            "automatic_function_calling": types.AutomaticFunctionCallingConfig(disable=True),
        }
        if tools:
            config_kwargs["tools"] = tools

        response, latency_ms = self._execute_with_retry(
            lambda: client.models.generate_content(
                model=self.model,
                contents=user_input,
                config=types.GenerateContentConfig(**config_kwargs),
            )
        )
        text = getattr(response, "text", None) or ""
        function_calls: list[dict[str, Any]] = []
        for fc in getattr(response, "function_calls", None) or ():
            function_calls.append(
                {
                    "name": getattr(fc, "name", None),
                    "args": dict(getattr(fc, "args", None) or {}),
                }
            )
        usage = self._extract_usage(response, latency_ms)
        return text, function_calls, usage

    @staticmethod
    def _build_response_schema(text_format: type[T]) -> types.Schema:
        """Convert Pydantic model to Gemini types.Schema without unsupported additional_properties."""
        raw_schema = genai_transformers.t_schema(None, text_format)
        data = raw_schema.model_dump(exclude_none=True)

        def _strip_additional_properties(node: Any) -> None:
            if isinstance(node, dict):
                node.pop("additional_properties", None)
                for value in node.values():
                    _strip_additional_properties(value)
            elif isinstance(node, list):
                for item in node:
                    _strip_additional_properties(item)

        _strip_additional_properties(data)
        return types.Schema.model_validate(data)

    def _call_structured(
        self,
        *,
        instructions: str,
        user_input: str,
        text_format: type[T],
    ) -> LLMResult[T]:
        client = self._get_client()
        config = types.GenerateContentConfig(
            system_instruction=instructions,
            response_mime_type="application/json",
            response_schema=self._build_response_schema(text_format),
            max_output_tokens=self.max_output_tokens,
            temperature=0.0,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        response, latency_ms = self._execute_with_retry(
            lambda: client.models.generate_content(
                model=self.model,
                contents=user_input,
                config=config,
            )
        )

        parsed_obj = getattr(response, "parsed", None)
        if parsed_obj is None:
            raw_text = getattr(response, "text", None)
            if isinstance(raw_text, str) and raw_text.strip():
                try:
                    validated = text_format.model_validate_json(raw_text)
                except ValidationError as exc:
                    raise LLMProviderError(
                        "invalid_response",
                        "Model structured output failed local schema validation.",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    ) from exc
            else:
                raise LLMProviderError(
                    "invalid_response",
                    "Model did not return a parsed structured output.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
        else:
            try:
                validated = text_format.model_validate(parsed_obj)
            except ValidationError as exc:
                raise LLMProviderError(
                    "invalid_response",
                    "Model structured output failed local schema validation.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ) from exc

        usage = self._extract_usage(response, latency_ms)
        logger.info(
            "LLM structured call succeeded provider=%s model=%s latency_ms=%s total_tokens=%s",
            usage.provider,
            usage.model,
            usage.latency_ms,
            usage.total_tokens,
        )
        return LLMResult[text_format](parsed=validated, usage=usage)

    def interpret_question(
        self, *, question: str, context_summary: str | None = None
    ) -> LLMResult[QuestionInterpretationOutput]:
        return self._call_structured(
            instructions=QUESTION_UNDERSTANDING_SYSTEM_PROMPT,
            user_input=build_question_understanding_input(question, context_summary),
            text_format=QuestionInterpretationOutput,
        )

    def generate_sql(
        self,
        *,
        question: str,
        interpretation_json: str,
        context_json: str,
        resolved_dates_json: str,
        correction_error: str | None = None,
        previous_sql: str | None = None,
    ) -> LLMResult[SQLGenerationOutput]:
        return self._call_structured(
            instructions=SQL_GENERATION_SYSTEM_PROMPT,
            user_input=build_sql_generation_input(
                question=question,
                interpretation_json=interpretation_json,
                context_json=context_json,
                resolved_dates_json=resolved_dates_json,
                correction_error=correction_error,
                previous_sql=previous_sql,
            ),
            text_format=SQLGenerationOutput,
        )

    def explain_results(
        self,
        *,
        question: str,
        sql: str,
        columns_json: str,
        rows_json: str,
        row_count: int,
        truncated: bool,
        assumptions: list[str],
    ) -> LLMResult[ResultExplanationOutput]:
        return self._call_structured(
            instructions=ANSWER_GENERATION_SYSTEM_PROMPT,
            user_input=build_answer_generation_input(
                question=question,
                sql=sql,
                columns_json=columns_json,
                rows_json=rows_json,
                row_count=row_count,
                truncated=truncated,
                assumptions=assumptions,
            ),
            text_format=ResultExplanationOutput,
        )

    def answer_from_documents(
        self,
        *,
        question: str,
        passages_json: str,
    ) -> LLMResult[RAGAnswerOutput]:
        return self._call_structured(
            instructions=RAG_ANSWER_SYSTEM_PROMPT,
            user_input=build_rag_answer_input(
                question=question,
                passages_json=passages_json,
            ),
            text_format=RAGAnswerOutput,
        )

    def synthesize_combined_investigation(
        self,
        *,
        question: str,
        evidence_json: str,
    ) -> LLMResult[CombinedSynthesisOutput]:
        return self._call_structured(
            instructions=COMBINED_INVESTIGATION_SYSTEM_PROMPT,
            user_input=build_combined_investigation_input(
                question=question,
                evidence_json=evidence_json,
            ),
            text_format=CombinedSynthesisOutput,
        )

    def classify_question_route(
        self,
        *,
        question: str,
        has_database: bool,
        has_documents: bool,
    ) -> LLMResult[QuestionRouteOutput]:
        instructions = (
            "Classify the user question into one route: sql_only, document_only, "
            "combined, or clarification_required."
        )
        user_input = (
            f"Question: {question}\n"
            f"has_database: {has_database}\n"
            f"has_documents: {has_documents}"
        )
        return self._call_structured(
            instructions=instructions,
            user_input=user_input,
            text_format=QuestionRouteOutput,
        )

    def verify_claim_semantics(
        self,
        *,
        claim_text: str,
        evidence_json: str,
    ) -> LLMResult[ClaimSemanticOutput]:
        return self._call_structured(
            instructions=CLAIM_VERIFICATION_SYSTEM_PROMPT,
            user_input=build_claim_verification_input(
                claim_text=claim_text,
                evidence_json=evidence_json,
            ),
            text_format=ClaimSemanticOutput,
        )
