from abc import ABC, abstractmethod
from dataclasses import dataclass
import logging
import math
import time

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

from app.config import settings

logger = logging.getLogger(__name__)


class EmbeddingProviderError(Exception):
    """Sanitized exception raised on embedding configuration, transport, or validation errors."""

    def __init__(
        self,
        category: str,
        message: str,
        *,
        provider: str = "openai",
        model: str | None = None,
    ):
        super().__init__(message)
        self.category = category
        self.message = message
        self.provider = provider
        self.model = model


@dataclass(frozen=True)
class EmbeddingBatchResult:
    vectors: list[list[float]]
    model: str
    dimensions: int
    total_tokens: int | None = None


class EmbeddingProvider(ABC):
    """Provider-independent interface for document chunk and query embeddings."""

    provider_name: str
    model_name: str
    dimensions: int

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        raise NotImplementedError


def validate_embedding_vectors(
    vectors: list[list[float]],
    *,
    expected_count: int,
    expected_dimensions: int,
    provider: str = "unknown",
    model: str | None = None,
) -> list[list[float]]:
    """Validate response count, vector dimensionality, and finite float values."""
    if len(vectors) != expected_count:
        raise EmbeddingProviderError(
            "embedding_count_mismatch",
            f"Expected {expected_count} embedding vector(s), received {len(vectors)}.",
            provider=provider,
            model=model,
        )
    validated: list[list[float]] = []
    for idx, vec in enumerate(vectors):
        if not isinstance(vec, (list, tuple)) or len(vec) != expected_dimensions:
            got = len(vec) if isinstance(vec, (list, tuple)) else type(vec).__name__
            raise EmbeddingProviderError(
                "embedding_dimension_mismatch",
                f"Embedding vector {idx} has invalid dimension {got}; expected {expected_dimensions}.",
                provider=provider,
                model=model,
            )
        clean_vec: list[float] = []
        for val in vec:
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                raise EmbeddingProviderError(
                    "invalid_embedding_vector",
                    f"Embedding vector {idx} contains non-numeric or non-finite value.",
                    provider=provider,
                    model=model,
                )
            clean_vec.append(float(val))
        validated.append(clean_vec)
    return validated


class OpenAIEmbeddingProvider(EmbeddingProvider):
    """OpenAI Embeddings API adapter with bounded batching, retries, and vector validation."""

    provider_name = "openai"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        batch_size: int | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        client: OpenAI | None = None,
    ):
        self.api_key = api_key if api_key is not None else settings.OPENAI_API_KEY
        self.model_name = model or settings.OPENAI_EMBEDDING_MODEL
        self.dimensions = dimensions or settings.OPENAI_EMBEDDING_DIMENSIONS
        self.batch_size = batch_size or settings.DOCUMENT_EMBEDDING_BATCH_SIZE
        self.timeout_seconds = timeout_seconds or settings.OPENAI_TIMEOUT_SECONDS
        self.max_retries = settings.OPENAI_MAX_RETRIES if max_retries is None else max_retries
        self._client = client

    def _get_client(self) -> OpenAI:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise EmbeddingProviderError(
                "configuration_error",
                "OpenAI API key is not configured (OPENAI_API_KEY).",
                provider=self.provider_name,
                model=self.model_name,
            )
        self._client = OpenAI(
            api_key=self.api_key.strip(),
            timeout=float(self.timeout_seconds),
            max_retries=0,
        )
        return self._client

    def _embed_single_batch(self, batch: list[str]) -> tuple[list[list[float]], int]:
        client = self._get_client()
        attempts = self.max_retries + 1
        last_exc: EmbeddingProviderError | None = None

        for attempt in range(1, attempts + 1):
            try:
                resp = client.embeddings.create(
                    model=self.model_name,
                    input=batch,
                    dimensions=self.dimensions,
                )
                ordered = sorted(resp.data, key=lambda d: d.index)
                raw_vectors = [list(item.embedding) for item in ordered]
                validated = validate_embedding_vectors(
                    raw_vectors,
                    expected_count=len(batch),
                    expected_dimensions=self.dimensions,
                    provider=self.provider_name,
                    model=self.model_name,
                )
                tokens = int(getattr(getattr(resp, "usage", None), "total_tokens", 0) or 0)
                return validated, tokens
            except EmbeddingProviderError:
                raise
            except (AuthenticationError, PermissionDeniedError) as exc:
                raise EmbeddingProviderError(
                    "authentication_error",
                    "OpenAI authentication failed. Check OPENAI_API_KEY.",
                    provider=self.provider_name,
                    model=self.model_name,
                ) from exc
            except NotFoundError as exc:
                raise EmbeddingProviderError(
                    "model_unavailable",
                    f"Configured OpenAI embedding model '{self.model_name}' is unavailable.",
                    provider=self.provider_name,
                    model=self.model_name,
                ) from exc
            except BadRequestError as exc:
                raise EmbeddingProviderError(
                    "invalid_request",
                    "OpenAI rejected the embedding request.",
                    provider=self.provider_name,
                    model=self.model_name,
                ) from exc
            except RateLimitError as exc:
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
                    raise EmbeddingProviderError(
                        "billing_quota_exceeded",
                        "OpenAI API credit balance or billing quota is exhausted.",
                        provider=self.provider_name,
                        model=self.model_name,
                    ) from exc
                last_exc = EmbeddingProviderError(
                    "rate_limit",
                    "OpenAI embedding rate limit exceeded.",
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except APITimeoutError as exc:
                last_exc = EmbeddingProviderError(
                    "timeout",
                    "OpenAI embedding request timed out.",
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except APIConnectionError as exc:
                last_exc = EmbeddingProviderError(
                    "network_error",
                    "Network error while contacting OpenAI embeddings API.",
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except InternalServerError as exc:
                last_exc = EmbeddingProviderError(
                    "provider_error",
                    "OpenAI experienced an internal server error.",
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except APIStatusError as exc:
                raise EmbeddingProviderError(
                    "provider_error",
                    f"OpenAI returned an unexpected status ({exc.status_code}).",
                    provider=self.provider_name,
                    model=self.model_name,
                ) from exc

            logger.warning(
                "Transient embedding error attempt=%s/%s category=%s model=%s",
                attempt,
                attempts,
                last_exc.category if last_exc else "unknown",
                self.model_name,
            )
            if attempt < attempts:
                time.sleep(min(2.0, 0.25 * attempt))

        assert last_exc is not None
        raise last_exc

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        if not texts:
            return EmbeddingBatchResult(
                vectors=[],
                model=self.model_name,
                dimensions=self.dimensions,
                total_tokens=0,
            )
        all_vectors: list[list[float]] = []
        total_tokens = 0
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            vecs, tok = self._embed_single_batch(batch)
            all_vectors.extend(vecs)
            total_tokens += tok

        return EmbeddingBatchResult(
            vectors=all_vectors,
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=total_tokens,
        )
