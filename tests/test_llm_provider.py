import os
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from openai import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    BadRequestError,
    NotFoundError,
    RateLimitError,
)

ROOT_DIR = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.config import settings
from app.llm import (
    LLMProviderError,
    OpenAIProvider,
    QuestionInterpretationOutput,
    ResultExplanationOutput,
    SQLGenerationOutput,
)
from app.services.sql_validation import validate_read_only_sql


def _live_openai_enabled() -> bool:
    has_key = bool(
        (os.getenv("OPENAI_API_KEY") or "").strip()
        or (settings.OPENAI_API_KEY or "").strip()
    )
    return has_key and os.getenv("RUN_LIVE_OPENAI_TESTS") == "1"


def _dummy_httpx_request():
    return SimpleNamespace(
        method="POST",
        url="https://api.openai.com/v1/responses",
        headers={},
    )


def _dummy_httpx_response(status_code: int):
    return SimpleNamespace(
        status_code=status_code,
        headers={},
        history=[],
        next_request=None,
        request=_dummy_httpx_request(),
    )


def _mock_parsed_response(parsed, *, status="completed", model="gpt-4o-mini", tokens=(10, 20, 30), refusal=None):
    output = []
    if refusal is not None:
        output = [
            SimpleNamespace(
                content=[SimpleNamespace(type="refusal", refusal=refusal)]
            )
        ]
    return SimpleNamespace(
        status=status,
        model=model,
        output=output,
        output_parsed=parsed,
        usage=SimpleNamespace(
            input_tokens=tokens[0],
            output_tokens=tokens[1],
            total_tokens=tokens[2],
        ),
    )


class TestOpenAIProvider(unittest.TestCase):
    def test_missing_api_key_raises_configuration_error(self):
        provider = OpenAIProvider(api_key="", model="gpt-4o-mini")
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="How many observations?")
        self.assertEqual(ctx.exception.category, "configuration_error")
        self.assertIn("OPENAI_API_KEY", ctx.exception.message)

    def test_interpret_question_valid_structured_output_and_usage(self):
        client = MagicMock()
        parsed = QuestionInterpretationOutput(
            intent="count observations",
            aggregation="count",
            is_ambiguous=False,
            is_answerable=True,
        )
        client.responses.parse.return_value = _mock_parsed_response(
            parsed, tokens=(120, 35, 155)
        )
        provider = OpenAIProvider(api_key="sk-test-secret", client=client, max_retries=1)

        res = provider.interpret_question(question="How many observations?")
        self.assertEqual(res.parsed.intent, "count observations")
        self.assertEqual(res.usage.provider, "openai")
        self.assertEqual(res.usage.model, "gpt-4o-mini")
        self.assertEqual(res.usage.input_tokens, 120)
        self.assertEqual(res.usage.output_tokens, 35)
        self.assertEqual(res.usage.total_tokens, 155)
        self.assertGreaterEqual(res.usage.latency_ms, 0)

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
        client.responses.parse.side_effect = [
            _mock_parsed_response(sql_out),
            _mock_parsed_response(explain_out),
        ]
        provider = OpenAIProvider(api_key="sk-test-secret", client=client, max_retries=0)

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
        client.responses.parse.return_value = _mock_parsed_response(
            None, refusal="I cannot comply with that request."
        )
        provider = OpenAIProvider(api_key="sk-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "refusal")
        self.assertEqual(client.responses.parse.call_count, 1)

    def test_incomplete_response_not_retried(self):
        client = MagicMock()
        client.responses.parse.return_value = _mock_parsed_response(
            None, status="incomplete"
        )
        provider = OpenAIProvider(api_key="sk-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "incomplete_response")
        self.assertEqual(client.responses.parse.call_count, 1)

    def test_invalid_schema_or_none_parsed_not_retried(self):
        client = MagicMock()
        client.responses.parse.return_value = _mock_parsed_response({"bad": "shape"})
        provider = OpenAIProvider(api_key="sk-test-secret", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "invalid_response")
        self.assertEqual(client.responses.parse.call_count, 1)

    def test_authentication_error_never_leaks_key_and_not_retried(self):
        client = MagicMock()
        secret = "sk-super-secret-api-key-12345"
        client.responses.parse.side_effect = AuthenticationError(
            message=f"Invalid key {secret}",
            response=_dummy_httpx_response(401),
            body=None,
        )
        provider = OpenAIProvider(api_key=secret, client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "authentication_error")
        self.assertNotIn(secret, ctx.exception.message)
        self.assertEqual(client.responses.parse.call_count, 1)

    def test_model_unavailable_and_bad_request_not_retried(self):
        client = MagicMock()
        client.responses.parse.side_effect = NotFoundError(
            message="Model not found",
            response=_dummy_httpx_response(404),
            body=None,
        )
        provider = OpenAIProvider(api_key="sk-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "model_unavailable")
        self.assertEqual(client.responses.parse.call_count, 1)

        client.responses.parse.reset_mock()
        client.responses.parse.side_effect = BadRequestError(
            message="Bad request",
            response=_dummy_httpx_response(400),
            body=None,
        )
        with self.assertRaises(LLMProviderError) as ctx2:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx2.exception.category, "invalid_request")
        self.assertEqual(client.responses.parse.call_count, 1)

    @patch("app.llm.openai_provider.time.sleep", return_value=None)
    def test_transient_errors_retried_and_exhausted(self, _mock_sleep):
        client = MagicMock()
        client.responses.parse.side_effect = APITimeoutError(request=_dummy_httpx_request())
        provider = OpenAIProvider(api_key="sk-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx.exception.category, "timeout")
        self.assertEqual(client.responses.parse.call_count, 3)

        client.responses.parse.reset_mock()
        client.responses.parse.side_effect = APIConnectionError(request=_dummy_httpx_request())
        with self.assertRaises(LLMProviderError) as ctx2:
            provider.interpret_question(question="Test")
        self.assertEqual(ctx2.exception.category, "network_error")
        self.assertEqual(client.responses.parse.call_count, 3)

    @patch("app.llm.openai_provider.time.sleep", return_value=None)
    def test_rate_limit_retries_then_succeeds(self, _mock_sleep):
        client = MagicMock()
        parsed = QuestionInterpretationOutput(intent="list items")
        client.responses.parse.side_effect = [
            RateLimitError(
                message="Rate limit",
                response=_dummy_httpx_response(429),
                body=None,
            ),
            _mock_parsed_response(parsed),
        ]
        provider = OpenAIProvider(api_key="sk-test", client=client, max_retries=1)
        res = provider.interpret_question(question="List items")
        self.assertEqual(res.parsed.intent, "list items")
        self.assertEqual(client.responses.parse.call_count, 2)

    def test_billing_quota_exhausted_not_retried_and_not_auth_error(self):
        client = MagicMock()
        client.responses.parse.side_effect = RateLimitError(
            message="Credit balance exhausted",
            response=_dummy_httpx_response(429),
            body={"code": "credit_balance_exhausted", "message": "Credit balance exhausted"},
        )
        provider = OpenAIProvider(api_key="sk-test", client=client, max_retries=2)
        with self.assertRaises(LLMProviderError) as ctx:
            provider.interpret_question(question="List items")
        self.assertEqual(ctx.exception.category, "billing_quota_exceeded")
        self.assertEqual(client.responses.parse.call_count, 1)

    @unittest.skipUnless(
        _live_openai_enabled(),
        "Optional live OpenAI smoke test requires OPENAI_API_KEY and RUN_LIVE_OPENAI_TESTS=1",
    )
    def test_optional_live_openai_smoke(self):
        provider = OpenAIProvider()

        try:
            # 1. Question interpretation
            interp = provider.interpret_question(
                question="How many orders were completed last month?"
            )
            self.assertIsInstance(interp.parsed, QuestionInterpretationOutput)
            self.assertTrue(bool(interp.parsed.intent))
            self.assertEqual(interp.usage.provider, "openai")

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
                    "OpenAI API billing credits are unavailable (billing_quota_exceeded)."
                )
            raise


if __name__ == "__main__":
    unittest.main()
