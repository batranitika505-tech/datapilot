from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import re
from typing import Callable

from dateutil.relativedelta import relativedelta

from app.llm.base import LLMProvider, LLMUsage, QuestionInterpretationOutput


@dataclass(frozen=True)
class ResolvedDateRange:
    expression: str
    start_date: str
    end_date: str
    interval_type: str = "half_open"
    timezone_name: str = "UTC"

    def to_dict(self) -> dict[str, str]:
        return {
            "expression": self.expression,
            "start_date": self.start_date,
            "end_date": self.end_date,
            "interval_type": self.interval_type,
            "timezone": self.timezone_name,
        }


def resolve_relative_date_range(
    expression: str | None,
    *,
    now_fn: Callable[[], datetime] | None = None,
) -> ResolvedDateRange | None:
    """
    Deterministically resolve relative date phrases into UTC half-open [start_date, end_date)
    calendar intervals using an injectable clock.
    """
    if not expression or not expression.strip():
        return None

    expr = " ".join(expression.strip().lower().split())
    now = (now_fn() if now_fn else datetime.now(timezone.utc)).astimezone(timezone.utc)
    today: date = now.date()
    first_of_this_month = today.replace(day=1)

    if "last month" in expr or "previous month" in expr or "last calendar month" in expr:
        start = first_of_this_month - relativedelta(months=1)
        end = first_of_this_month
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "this month" in expr or "current month" in expr:
        start = first_of_this_month
        end = first_of_this_month + relativedelta(months=1)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "last quarter" in expr or "previous quarter" in expr:
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        this_q_start = today.replace(month=q_start_month, day=1)
        start = this_q_start - relativedelta(months=3)
        end = this_q_start
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "this quarter" in expr or "current quarter" in expr:
        q_start_month = ((today.month - 1) // 3) * 3 + 1
        start = today.replace(month=q_start_month, day=1)
        end = start + relativedelta(months=3)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "last year" in expr or "previous year" in expr:
        start = date(today.year - 1, 1, 1)
        end = date(today.year, 1, 1)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "this year" in expr or "current year" in expr:
        start = date(today.year, 1, 1)
        end = date(today.year + 1, 1, 1)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if "year to date" in expr or "ytd" in expr:
        start = date(today.year, 1, 1)
        end = today + timedelta(days=1)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if expr == "today":
        start = today
        end = today + timedelta(days=1)
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    if expr == "yesterday":
        start = today - timedelta(days=1)
        end = today
        return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    m = re.search(r"last\s+(\d+)\s+days?", expr)
    if m:
        days = int(m.group(1))
        if 1 <= days <= 3650:
            end = today + timedelta(days=1)
            start = end - timedelta(days=days)
            return ResolvedDateRange(expression=expression.strip(), start_date=start.isoformat(), end_date=end.isoformat())

    return None


def interpret_user_question(
    provider: LLMProvider,
    *,
    question: str,
    context_summary: str | None = None,
    now_fn: Callable[[], datetime] | None = None,
) -> tuple[QuestionInterpretationOutput, ResolvedDateRange | None, LLMUsage]:
    """Interpret the question via LLMProvider and resolve any relative date range deterministically."""
    result = provider.interpret_question(question=question, context_summary=context_summary)
    resolved_date = resolve_relative_date_range(
        result.parsed.relative_time_expression,
        now_fn=now_fn,
    )
    return result.parsed, resolved_date, result.usage
