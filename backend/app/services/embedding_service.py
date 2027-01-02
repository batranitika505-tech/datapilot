from abc import ABC, abstractmethod
from dataclasses import dataclass
import logging
import math
import time

from google import genai
from google.genai import errors as genai_errors, types
import httpx2

from app.config import settings

logger = logging.getLogger(__name__)


class EmbeddingProviderError(Exception):
    """Sanitized exception raised on embedding configuration, transport, or validation errors."""

    def __init__(
        self,
        category: str,
        message: str,
        *,
        provider: str = "gemini",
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

    def embed_query(self, query: str) -> EmbeddingBatchResult:
        """Embed a single retrieval query; defaults to embed_texts for stub compatibility."""
        return self.embed_texts([query])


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


class GeminiEmbeddingProvider(EmbeddingProvider):
    """Google Gemini Embeddings API adapter with bounded batching, task types, retries, and vector validation."""

    provider_name = "gemini"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model: str | None = None,
        dimensions: int | None = None,
        batch_size: int | None = None,
        timeout_seconds: int | None = None,
        max_retries: int | None = None,
        client: genai.Client | None = None,
    ):
        self.api_key = api_key if api_key is not None else settings.GEMINI_API_KEY
        self.model_name = model or settings.GEMINI_EMBEDDING_MODEL
        self.dimensions = dimensions or settings.GEMINI_EMBEDDING_DIMENSIONS
        self.batch_size = batch_size or settings.DOCUMENT_EMBEDDING_BATCH_SIZE
        self.timeout_seconds = timeout_seconds or settings.GEMINI_TIMEOUT_SECONDS
        self.max_retries = settings.GEMINI_MAX_RETRIES if max_retries is None else max_retries
        self._client = client

    def _get_client(self) -> genai.Client:
        if self._client is not None:
            return self._client
        if not self.api_key or not self.api_key.strip():
            raise EmbeddingProviderError(
                "configuration_error",
                "Gemini API key is not configured (GEMINI_API_KEY).",
                provider=self.provider_name,
                model=self.model_name,
            )
        self._client = genai.Client(
            api_key=self.api_key.strip(),
            http_options=types.HttpOptions(timeout=int(self.timeout_seconds * 1000)),
        )
        return self._client

    def _classify_api_error(self, exc: genai_errors.APIError) -> tuple[EmbeddingProviderError, bool]:
        code = int(getattr(exc, "code", 0) or 0)
        msg_lower = str(getattr(exc, "message", "") or str(exc)).lower()

        if code in (401, 403) or "api_key_invalid" in msg_lower or "api key not valid" in msg_lower:
            return (
                EmbeddingProviderError(
                    "authentication_error",
                    "Gemini authentication failed. Check GEMINI_API_KEY.",
                    provider=self.provider_name,
                    model=self.model_name,
                ),
                False,
            )
        if code == 404 or ("not found" in msg_lower and "model" in msg_lower):
            return (
                EmbeddingProviderError(
                    "model_unavailable",
                    f"Configured Gemini embedding model '{self.model_name}' is unavailable.",
                    provider=self.provider_name,
                    model=self.model_name,
                ),
                False,
            )
        if code == 429:
            if any(
                k in msg_lower
                for k in ("billing", "credit", "insufficient", "perday", "per_day", "daily", "monthly", "limit: 0", "plan")
            ):
                return (
                    EmbeddingProviderError(
                        "billing_quota_exceeded",
                        "Gemini API quota or billing limit is exhausted.",
                        provider=self.provider_name,
                        model=self.model_name,
                    ),
                    False,
                )
            return (
                EmbeddingProviderError(
                    "rate_limit",
                    "Gemini embedding rate limit exceeded.",
                    provider=self.provider_name,
                    model=self.model_name,
                ),
                True,
            )
        if code == 400:
            return (
                EmbeddingProviderError(
                    "invalid_request",
                    "Gemini rejected the embedding request.",
                    provider=self.provider_name,
                    model=self.model_name,
                ),
                False,
            )
        if code >= 500 or code == 408:
            return (
                EmbeddingProviderError(
                    "provider_error",
                    f"Gemini experienced a server error ({code}).",
                    provider=self.provider_name,
                    model=self.model_name,
                ),
                True,
            )
        return (
            EmbeddingProviderError(
                "provider_error",
                f"Gemini returned an unexpected status ({code}).",
                provider=self.provider_name,
                model=self.model_name,
            ),
            False,
        )

    def _embed_single_batch(self, batch: list[str], *, task_type: str) -> tuple[list[list[float]], int]:
        client = self._get_client()
        attempts = self.max_retries + 1
        last_exc: EmbeddingProviderError | None = None

        for attempt in range(1, attempts + 1):
            try:
                resp = client.models.embed_content(
                    model=self.model_name,
                    contents=batch,
                    config=types.EmbedContentConfig(
                        output_dimensionality=self.dimensions,
                        task_type=task_type,
                    ),
                )
                embeddings = getattr(resp, "embeddings", None) or ()
                raw_vectors = [list(getattr(item, "values", ())) for item in embeddings]
                validated = validate_embedding_vectors(
                    raw_vectors,
                    expected_count=len(batch),
                    expected_dimensions=self.dimensions,
                    provider=self.provider_name,
                    model=self.model_name,
                )
                meta = getattr(resp, "metadata", None)
                tokens = int(getattr(meta, "billable_character_count", 0) or 0) if meta is not None else 0
                return validated, tokens
            except EmbeddingProviderError:
                raise
            except genai_errors.APIError as exc:
                mapped, retryable = self._classify_api_error(exc)
                if not retryable:
                    raise mapped from exc
                last_exc = mapped
            except (httpx2.TimeoutException, TimeoutError) as exc:
                last_exc = EmbeddingProviderError(
                    "timeout",
                    "Gemini embedding request timed out.",
                    provider=self.provider_name,
                    model=self.model_name,
                )
            except (httpx2.TransportError, ConnectionError, OSError) as exc:
                last_exc = EmbeddingProviderError(
                    "network_error",
                    "Network error while contacting Gemini embeddings API.",
                    provider=self.provider_name,
                    model=self.model_name,
                )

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

    def embed_texts(self, texts: list[str], *, task_type: str = "RETRIEVAL_DOCUMENT") -> EmbeddingBatchResult:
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
            vecs, tok = self._embed_single_batch(batch, task_type=task_type)
            all_vectors.extend(vecs)
            total_tokens += tok

        return EmbeddingBatchResult(
            vectors=all_vectors,
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=total_tokens,
        )

    def embed_query(self, query: str) -> EmbeddingBatchResult:
        """Embed a single retrieval query using RETRIEVAL_QUERY task formatting."""
        return self.embed_texts([query], task_type="RETRIEVAL_QUERY")
