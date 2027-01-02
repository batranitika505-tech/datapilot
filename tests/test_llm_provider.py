import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from google.genai import errors as genai_errors, types
import httpx2
from pydantic import BaseModel, ConfigDict

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
from app.llm import (
    ClaimSemanticOutput,
    CombinedSynthesisOutput,
    GeminiProvider,
    LLMProviderError,
    QuestionInterpretationOutput,
    QuestionRouteOutput,
    RAGAnswerOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.services.sql_validation import validate_read_only_sql


def _live_gemini_enabled() -> bool:
    has_key = bool(
        (os.getenv("GEMINI_API_KEY") or "").strip()
        or (settings.GEMINI_API_KEY or "").strip()
    )
    return has_key and os.getenv("RUN_LIVE_GEMINI_TESTS") == "1"


def _api_error(code: int, message: str, status: str = "") -> genai_errors.APIError:
    return genai_errors.APIError(
        code,
        {"error": {"code": code, "message": message, "status": status}},
    )


def _mock_gemini_response(
    parsed,
    *,
    text: str | None = None,
    model: str = "gemini-3.5-flash-lite",
    tokens: tuple[int, int, int] = (10, 20, 30),
    finish_reason: str = "STOP",
    block_reason: str | None = None,
    function_calls: list | None = None,
):
    return SimpleNamespace(
        model_version=model,
        parsed=parsed,
        text=text,
        candidates=[SimpleNamespace(finish_reason=finish_reason)],
        prompt_feedback=SimpleNamespace(block_reason=block_reason) if block_reason else None,
        function_calls=function_calls,
        usage_metadata=SimpleNamespace(
            prompt_token_count=tokens[0],
            candidates_token_count=tokens[1],
            total_token_count=tokens[2],
        ),
    )


class TestGeminiProvider(unittest.TestCase):
    def test_missing_api_key_raises_configuration_error(self):
        provider = GeminiProvider(api_key="", model="gemini-3.5-flash-lite")
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="How many observations?")
        self.assertEqual(ctx.exception.category, "configuration_error")
        self.assertIn("GEMINI_API_KEY", ctx.exception.message)

    def test_generate_text_and_function_call_inspection_without_auto_execution(self):
        client = MagicMock()
        fc = SimpleNamespace(name="run_sql", args={"sql": "SELECT 1"})
        client.models.generate_content.return_value = _mock_gemini_response(
            None,
            text="Proposed a read-only check.",
            function_calls=[fc],
            tokens=(50, 15, 65),
        )
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=0)
        text, calls, usage = provider.generate_text(
            instructions="Be concise.",
            user_input="Check observations.",
        )
        self.assertEqual(text, "Proposed a read-only check.")
        self.assertEqual(calls, [{"name": "run_sql", "args": {"sql": "SELECT 1"}}])
        self.assertEqual(usage.provider, "gemini")
        self.assertEqual(usage.total_tokens, 65)

    def test_interpret_question_valid_structured_output_and_usage(self):
        client = MagicMock()
        parsed = QuestionInterpretationOutput(
            intent="count observations",
            aggregation="count",
            is_ambiguous=False,
            is_answerable=True,
        )
        client.models.generate_content.return_value = _mock_gemini_response(
            parsed, tokens=(120, 35, 155)
        )
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=1)

        res = provider.interpret_question(question="How many observations?")
        self.assertEqual(res.parsed.intent, "count observations")
        self.assertEqual(res.usage.provider, "gemini")
        self.assertEqual(res.usage.model, "gemini-3.5-flash-lite")
        self.assertEqual(res.usage.input_tokens, 120)
        self.assertEqual(res.usage.output_tokens, 35)
        self.assertEqual(res.usage.total_tokens, 155)
        self.assertGreaterEqual(res.usage.latency_ms, 0)

    def test_structured_response_schema_omits_additional_properties_including_nested(self):
        class _NestedChild(BaseModel):
            model_config = ConfigDict(extra="forbid")
            name: str

        class _NestedParent(BaseModel):
            model_config = ConfigDict(extra="forbid")
            items: list[_NestedChild]

        for model_cls in (
            QuestionInterpretationOutput,
            SQLGenerationOutput,
            ResultExplanationOutput,
            RAGAnswerOutput,
            CombinedSynthesisOutput,
            QuestionRouteOutput,
            ClaimSemanticOutput,
            _NestedParent,
        ):
            schema = GeminiProvider._build_response_schema(model_cls)
            self.assertIsInstance(schema, types.Schema)
            dumped = json.dumps(schema.model_dump(exclude_none=True))
            self.assertNotIn("additional_properties", dumped)
            self.assertNotIn("additionalProperties", dumped)

        client = MagicMock()
        parsed = QuestionInterpretationOutput(intent="count rows")
        client.models.generate_content.return_value = _mock_gemini_response(parsed)
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=0)
        provider.interpret_question(question="Count rows")

        sent_config = client.models.generate_content.call_args.kwargs["config"]
        self.assertEqual(sent_config.response_mime_type, "application/json")
        self.assertIsInstance(sent_config.response_schema, types.Schema)
        sent_dumped = json.dumps(sent_config.response_schema.model_dump(exclude_none=True))
        self.assertNotIn("additional_properties", sent_dumped)

    def test_local_pydantic_validation_still_rejects_extra_fields(self):
        client = MagicMock()
        raw_with_extra = json.dumps({"intent": "count rows", "unexpected_field": 123})
        client.models.generate_content.return_value = _mock_gemini_response(
            None, text=raw_with_extra
        )
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=0)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Count rows")
        self.assertEqual(ctx.exception.category, "invalid_response")

    def test_generate_sql_and_explain_results_valid(self):
        client = MagicMock()
        sql_out = SQLGenerationOutput(
            status="generated",
            sql="SELECT COUNT(*) AS cnt FROM public.observations WHERE status = $1",
            parameters=["active"],
            used_tables=["public.observations"],
            used_columns=["status"],
        )
        explain_out = ResultExplanationOutput(
            explanation="There are 5 active observations.",
            assumptions=["Filtered status = active"],
        )
        client.models.generate_content.side_effect = [
            _mock_gemini_response(sql_out),
            _mock_gemini_response(explain_out),
        ]
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=0)

        gen_res = provider.generate_sql(
            question="Count active observations",
            interpretation_json="{}",
            context_json="{}",
            resolved_dates_json="null",
        )
        self.assertEqual(gen_res.parsed.status, "generated")
        self.assertEqual(gen_res.parsed.parameters, ["active"])

        exp_res = provider.explain_results(
            question="Count active observations",
            sql=gen_res.parsed.sql,
            columns_json="[]",
            rows_json="[[5]]",
            row_count=1,
            truncated=False,
            assumptions=[],
        )
        self.assertIn("5 active observations", exp_res.parsed.explanation)

    def test_refusal_not_retried(self):
        client = MagicMock()
        client.models.generate_content.return_value = _mock_gemini_response(
            None, finish_reason="SAFETY"
        )
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "refusal")
        self.assertEqual(client.models.generate_content.call_count, 1)

    def test_incomplete_response_not_retried(self):
        client = MagicMock()
        client.models.generate_content.return_value = _mock_gemini_response(
            None, finish_reason="MAX_TOKENS"
        )
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "incomplete_response")
        self.assertEqual(client.models.generate_content.call_count, 1)

    def test_invalid_schema_or_none_parsed_not_retried(self):
        client = MagicMock()
        client.models.generate_content.return_value = _mock_gemini_response({"bad": "shape"})
        provider = GeminiProvider(api_key="gm-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "invalid_response")
        self.assertEqual(client.models.generate_content.call_count, 1)

    def test_authentication_error_never_leaks_key_and_not_retried(self):
        client = MagicMock()
        secret = "gm-super-secret-api-key-12345"
        client.models.generate_content.side_effect = _api_error(
            403, f"API_KEY_INVALID for key {secret}", status="PERMISSION_DENIED"
        )
        provider = GeminiProvider(api_key=secret, client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "authentication_error")
        self.assertNotIn(secret, ctx.exception.message)
        self.assertEqual(client.models.generate_content.call_count, 1)

    def test_model_unavailable_and_bad_request_not_retried(self):
        client = MagicMock()
        client.models.generate_content.side_effect = _api_error(
            404, "Model not found", status="NOT_FOUND"
        )
        provider = GeminiProvider(api_key="gm-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "model_unavailable")
        self.assertEqual(client.models.generate_content.call_count, 1)

        client.models.generate_content.reset_mock()
        client.models.generate_content.side_effect = _api_error(
            400, "Invalid argument", status="INVALID_ARGUMENT"
        )
        with self.assertRaises(LLMProviderError) as ctx2:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx2.exception.category, "invalid_request")
        self.assertEqual(client.models.generate_content.call_count, 1)

    @patch("app.llm.gemini_provider.time.sleep", return_value=None)
    def test_transient_errors_retried_and_exhausted(self, _mock_sleep):
        client = MagicMock()
        client.models.generate_content.side_effect = httpx2.TimeoutException("timed out")
        provider = GeminiProvider(api_key="gm-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "timeout")
        self.assertEqual(client.models.generate_content.call_count, 3)

        client.models.generate_content.reset_mock()
        client.models.generate_content.side_effect = httpx2.ConnectError("connection failed")
        with self.assertRaises(LLMProviderError) as ctx2:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx2.exception.category, "network_error")
        self.assertEqual(client.models.generate_content.call_count, 3)

    @patch("app.llm.gemini_provider.time.sleep", return_value=None)
    def test_rate_limit_retries_then_succeeds(self, _mock_sleep):
        client = MagicMock()
        parsed = QuestionInterpretationOutput(intent="list items")
        client.models.generate_content.side_effect = [
            _api_error(429, "Rate limit exceeded", status="RESOURCE_EXHAUSTED"),
            _mock_gemini_response(parsed),
        ]
        provider = GeminiProvider(api_key="gm-test", client=client, max_retries=1)
        res = provider.interpret_question(question="List items")
        self.assertEqual(res.parsed.intent, "list items")
        self.assertEqual(client.models.generate_content.call_count, 2)

    def test_billing_quota_exhausted_not_retried_and_not_auth_error(self):
        client = MagicMock()
        client.models.generate_content.side_effect = _api_error(
            429, "Billing hard limit reached: insufficient credit on plan", status="RESOURCE_EXHAUSTED"
        )
        provider = GeminiProvider(api_key="gm-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="List items")
        self.assertEqual(ctx.exception.category, "billing_quota_exceeded")
        self.assertEqual(client.models.generate_content.call_count, 1)

    @patch("app.llm.gemini_provider.random.uniform", return_value=0.0)
    @patch("app.llm.gemini_provider.time.sleep", return_value=None)
    def test_temporary_rpm_quota_exceeded_retries_with_retry_after_hint(self, mock_sleep, _mock_rand):
        client = MagicMock()
        parsed = QuestionInterpretationOutput(intent="list items")
        client.models.generate_content.side_effect = [
            _api_error(
                429,
                "Quota exceeded for metric: generate_content_free_tier_requests. Please retry in 1.2s.",
                status="RESOURCE_EXHAUSTED",
            ),
            _mock_gemini_response(parsed),
        ]
        provider = GeminiProvider(api_key="gm-test", client=client, max_retries=1)
        res = provider.interpret_question(question="List items")
        self.assertEqual(res.parsed.intent, "list items")
        self.assertEqual(client.models.generate_content.call_count, 2)
        mock_sleep.assert_called_once_with(1.2)

    @unittest.skipUnless(
        _live_gemini_enabled(),
        "Optional live Gemini smoke test requires GEMINI_API_KEY and RUN_LIVE_GEMINI_TESTS=1",
    )
    def test_optional_live_gemini_smoke(self):
        provider = GeminiProvider()

        try:
            # 1. Question interpretation
            interp = provider.interpret_question(
                question="How many orders were completed last month?"
            )
            self.assertIsInstance(interp.parsed, QuestionInterpretationOutput)
            self.assertTrue(bool(interp.parsed.intent))
            self.assertEqual(interp.usage.provider, "gemini")

            # 2. SQL generation + Phase 5 AST validation
            context_json = (
                '{"tables":[{"full_name":"public.orders","columns":['
                '{"column_name":"id","data_type":"integer"},'
                '{"column_name":"status","data_type":"text"},'
                '{"column_name":"amount","data_type":"numeric"}]}]}'
            )
            sql_res = provider.generate_sql(
                question="Count completed orders",
                interpretation_json=interp.parsed.model_dump_json(),
                context_json=context_json,
                resolved_dates_json="null",
            )
            self.assertIsInstance(sql_res.parsed, SQLGenerationOutput)
            self.assertEqual(sql_res.parsed.status, "generated")
            self.assertTrue(bool(sql_res.parsed.sql))
            validated = validate_read_only_sql(
                sql_res.parsed.sql,
                parameters=sql_res.parsed.parameters,
            )
            self.assertEqual(validated.statement_type, "SELECT")

            # 3. Result explanation
            exp_res = provider.explain_results(
                question="Count completed orders",
                sql=validated.sql,
                columns_json='[{"name":"cnt","data_type":"bigint"}]',
                rows_json="[[42]]",
                row_count=1,
                truncated=False,
                assumptions=[],
            )
            self.assertIsInstance(exp_res.parsed, ResultExplanationOutput)
            self.assertIn("42", exp_res.parsed.explanation)
        except LLMProviderError as exc:
            if exc.category == "billing_quota_exceeded":
                self.skipTest(
                    "Gemini API quota is unavailable (billing_quota_exceeded)."
                )
            raise


if __name__ == "__main__":
    unittest.main()
