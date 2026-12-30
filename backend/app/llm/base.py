from abc import ABC, abstractmethod
from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T", bound=BaseModel)


class LLMProviderError(Exception):
    """Sanitized exception raised on LLM configuration, transport, or output errors."""

    def __init__(
        self,
        category: str,
        message: str,
        *,
        provider: str = "openai",
        model: str | None = None,
        latency_ms: int = 0,
    ):
        super().__init__(message)
        self.category = category
        self.message = message
        self.provider = provider
        self.model = model
        self.latency_ms = latency_ms


class LLMUsage(BaseModel):
    provider: str
    model: str
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    latency_ms: int = 0
    status: str = "completed"
    error_category: str | None = None


class LLMResult(BaseModel, Generic[T]):
    parsed: T
    usage: LLMUsage


class QuestionInterpretationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: str = Field(..., min_length=1)
    metric: str | None = None
    dimensions: list[str] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    group_by: list[str] = Field(default_factory=list)
    sort_by: str | None = None
    sort_direction: Literal["ASC", "DESC"] | None = None
    limit: int | None = None
    relative_time_expression: str | None = None
    aggregation: str | None = None
    entities: list[str] = Field(default_factory=list)
    is_ambiguous: bool = False
    ambiguity_reasons: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    is_answerable: bool = True
    unanswerable_reason: str | None = None


SQLParameterValue = int | float | bool | str | None


class SQLGenerationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["generated", "clarification_required", "unanswerable"]
    sql: str | None = None
    parameters: list[SQLParameterValue] = Field(default_factory=list)
    used_tables: list[str] = Field(default_factory=list)
    used_columns: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    clarification_question: str | None = None
    unanswerable_reason: str | None = None


class ResultExplanationOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    explanation: str = Field(..., min_length=1)
    assumptions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class RAGAnswerOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    answer: str = Field(..., min_length=1)
    insufficient_evidence: bool = False
    cited_chunk_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class CombinedSynthesisOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str = Field(..., min_length=1)
    agreements: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    possible_explanations: list[str] = Field(default_factory=list)
    unsupported_hypotheses: list[str] = Field(default_factory=list)
    causation_established: bool = False
    cited_query_execution_ids: list[str] = Field(default_factory=list)
    cited_chunk_ids: list[str] = Field(default_factory=list)
    uncertainty: str | None = None
    limitations: list[str] = Field(default_factory=list)


class QuestionRouteOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    route: str
    reason: str = Field(..., min_length=1)
    clarification_question: str | None = None


class ClaimSemanticOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    verdict: Literal["supported", "partially_supported", "unsupported", "contradicted", "unverifiable"]
    explanation: str = Field(..., min_length=1)
    supporting_evidence_ids: list[str] = Field(default_factory=list)
    contradicting_evidence_ids: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)


class LLMProvider(ABC):
    """Provider-independent interface for Phase 7 NL-to-SQL operations."""

    provider_name: str

    @abstractmethod
    def interpret_question(
        self, *, question: str, context_summary: str | None = None
    ) -> LLMResult[QuestionInterpretationOutput]:
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    @abstractmethod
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
        raise NotImplementedError

    def answer_from_documents(
        self,
        *,
        question: str,
        passages_json: str,
    ) -> LLMResult[RAGAnswerOutput]:
        raise NotImplementedError("answer_from_documents is not implemented by this provider")

    def synthesize_combined_investigation(
        self,
        *,
        question: str,
        evidence_json: str,
    ) -> LLMResult[CombinedSynthesisOutput]:
        raise NotImplementedError("synthesize_combined_investigation is not implemented by this provider")

    def classify_question_route(
        self,
        *,
        question: str,
        has_database: bool,
        has_documents: bool,
    ) -> LLMResult[QuestionRouteOutput]:
        raise NotImplementedError("classify_question_route is not implemented by this provider")

    def verify_claim_semantics(
        self,
        *,
        claim_text: str,
        evidence_json: str,
    ) -> LLMResult[ClaimSemanticOutput]:
        raise NotImplementedError("verify_claim_semantics is not implemented by this provider")
