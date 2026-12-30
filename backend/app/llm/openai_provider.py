import logging
import time
from typing import TypeVar

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    InternalServerError,
    NotFoundError,
    OpenAI,
    PermissionDeniedError,
    RateLimitError,
)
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
    RAGAnswerOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.llm.prompts import (
    CLAIM_VERIFICATION_SYSTEM_PROMPT,
    COMBINED_INVESTIGATION_SYSTEM_PROMPT,
    build_claim_verification_input,
    build_combined_investigation_input,
    ANSWER_GENERATION_SYSTEM_PROMPT,
    QUESTION_UNDERSTANDING_SYSTEM_PROMPT,
    RAG_ANSWER_SYSTEM_PROMPT,
    SQL_GENERATION_SYSTEM_PROMPT,
    build_answer_generation_input,
    build_question_understanding_input,
    build_rag_answer_input,
    build_sql_generation_input,
)

logger = logging.getLogger(__name__)
T = TypeVar("T", bound=BaseModel)


class OpenAIProvider(LLMProvider):
    """OpenAI Responses API adapter using Pydantic Structured Outputs."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        max_output_tokens: int | None = None,
        client: OpenAI | None = None,
    ):
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self.model = model or settings.OPENAI_MODEL
        self.timeout_seconds = timeout_seconds or settings.OPENAI_TIMEOUT_SECONDS
        self.max_retries = settings.OPENAI_MAX_RETRIES if max_retries is None else max_retries
        self.max_output_tokens = max_output_tokens or settings.OPENAI_MAX_OUTPUT_TOKENS
        self._client = client

    def _get_client(self) -> OpenAI:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise LLMProviderError(
                "configuration_error",
                "OpenAI API key is not configured (OPENAI_API_KEY).",
                provider=self.provider_name,
                model=self.model,
            )
        self._client = OpenAI(
            api_key=self.api_key.strip(),
            timeout=float(self.timeout_seconds),
            max_retries=0,  # Controlled bounded retry loop in _call_structured
        )
        return self._client

    def _extract_refusal(self, response) -> str | None:
        for item in getattr(response, "output", None) or ():
            for content in getattr(item, "content", None) or ():
                if getattr(content, "type", None) == "refusal" or getattr(content, "refusal", None):
                    return str(getattr(content, "refusal", None) or "Model refused the request.")
        return None

    def _extract_usage(self, response, latency_ms: int) -> LLMUsage:
        raw_usage = getattr(response, "usage", None)
        input_tokens = getattr(raw_usage, "input_tokens", None) if raw_usage is not None else None
        output_tokens = getattr(raw_usage, "output_tokens", None) if raw_usage is not None else None
        total_tokens = getattr(raw_usage, "total_tokens", None) if raw_usage is not None else None
        return LLMUsage(
            provider=self.provider_name,
            model=str(getattr(response, "model", None) or self.model),
            input_tokens=input_tokens if isinstance(input_tokens, int) else None,
            output_tokens=output_tokens if isinstance(output_tokens, int) else None,
            total_tokens=total_tokens if isinstance(total_tokens, int) else None,
            latency_ms=latency_ms,
            status="completed",
        )

    def _call_structured(
        self,
        *,
        instructions: str,
        user_input: str,
        text_format: type[T],
    ) -> LLMResult[T]:
        client = self._get_client()
        attempts = self.max_retries + 1
        last_exc: LLMProviderError | None = None

        for attempt in range(1, attempts + 1):
            t0 = time.monotonic()
            try:
                response = client.responses.parse(
                    model=self.model,
                    instructions=instructions,
                    input=user_input,
                    text_format=text_format,
                    max_output_tokens=self.max_output_tokens,
                )
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))

                refusal = self._extract_refusal(response)
                if refusal is not None:
                    raise LLMProviderError(
                        "refusal",
                        f"Model refused request: {refusal}",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    )

                if getattr(response, "status", None) == "incomplete":
                    raise LLMProviderError(
                        "incomplete_response",
                        "Model returned an incomplete structured response.",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    )

                parsed_obj = getattr(response, "output_parsed", None)
                if parsed_obj is None:
                    raise LLMProviderError(
                        "invalid_response",
                        "Model did not return a parsed structured output.",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    )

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

            except LLMProviderError:
                # Never retry refusals, incomplete, or invalid structured responses
                raise
            except (AuthenticationError, PermissionDeniedError) as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                raise LLMProviderError(
                    "authentication_error",
                    "OpenAI authentication failed. Check OPENAI_API_KEY.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ) from exc
            except NotFoundError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                raise LLMProviderError(
                    "model_unavailable",
                    f"Configured OpenAI model '{self.model}' is unavailable.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ) from exc
            except BadRequestError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                raise LLMProviderError(
                    "invalid_request",
                    "OpenAI rejected the structured request.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ) from exc
            except APITimeoutError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                last_exc = LLMProviderError(
                    "timeout",
                    "OpenAI request timed out.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            except RateLimitError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                err_code = getattr(exc, "code", None)
                if not err_code and isinstance(getattr(exc, "body", None), dict):
                    body = exc.body
                    err_code = body.get("code") or (
                        body.get("error", {}).get("code")
                        if isinstance(body.get("error"), dict)
                        else None
                    )
                if err_code in (
                    "credit_balance_exhausted",
                    "insufficient_quota",
                    "billing_hard_limit_reached",
                ):
                    raise LLMProviderError(
                        "billing_quota_exceeded",
                        "OpenAI API credit balance or billing quota is exhausted.",
                        provider=self.provider_name,
                        model=self.model,
                        latency_ms=latency_ms,
                    ) from exc
                last_exc = LLMProviderError(
                    "rate_limit",
                    "OpenAI rate limit exceeded.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            except APIConnectionError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                last_exc = LLMProviderError(
                    "network_error",
                    "Network error while contacting OpenAI.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            except InternalServerError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                last_exc = LLMProviderError(
                    "provider_error",
                    "OpenAI experienced an internal server error.",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                )
            except APIStatusError as exc:
                latency_ms = max(0, int((time.monotonic() - t0) * 1000))
                raise LLMProviderError(
                    "provider_error",
                    f"OpenAI returned an unexpected status ({exc.status_code}).",
                    provider=self.provider_name,
                    model=self.model,
                    latency_ms=latency_ms,
                ) from exc

            logger.warning(
                "Transient LLM error attempt=%s/%s category=%s model=%s latency_ms=%s",
                attempt,
                attempts,
                last_exc.category if last_exc else "unknown",
                self.model,
                last_exc.latency_ms if last_exc else 0,
            )

        assert last_exc is not None
        raise last_exc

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
