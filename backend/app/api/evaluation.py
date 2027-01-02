from __future__ import annotations

from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ValidationError

from app.api.deps import get_current_user
from app.evaluation.models import BaselineComparison, EvaluationReport
from app.evaluation.report_generator import compare_reports
from app.models.auth import User

router = APIRouter(prefix="/api/evaluation", tags=["Evaluation"])

_PROJECT_ROOT = Path(__file__).resolve().parents[3]
_REPORTS_DIR = _PROJECT_ROOT / "docs" / "evaluation" / "benchmark_results"


def _classify_run_status(
    report: EvaluationReport,
) -> Literal["live_passed", "live_quota_interrupted", "live_failed", "mock_deterministic"]:
    if report.mode == "mock":
        return "mock_deterministic"
    if report.unevaluable_cases > 0:
        return "live_quota_interrupted"
    if report.failed_cases > 0:
        return "live_failed"
    return "live_passed"


class EvaluationRunSummary(BaseModel):
    filename: str
    status_badge: Literal["live_passed", "live_quota_interrupted", "live_failed", "mock_deterministic"]
    report: EvaluationReport


class EvaluationReportsListResponse(BaseModel):
    reports: list[EvaluationRunSummary]


def _load_all_reports() -> list[tuple[str, EvaluationReport]]:
    if not _REPORTS_DIR.exists():
        return []
    loaded: list[tuple[str, EvaluationReport]] = []
    for path in sorted(_REPORTS_DIR.glob("*.json")):
        try:
            rep = EvaluationReport.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValidationError):
            continue
        loaded.append((path.name, rep))
    loaded.sort(key=lambda item: item[1].generated_at, reverse=True)
    return loaded


@router.get("/reports", response_model=EvaluationReportsListResponse)
def list_evaluation_reports(
    _current_user: User = Depends(get_current_user),
):
    items = [
        EvaluationRunSummary(
            filename=fname,
            status_badge=_classify_run_status(rep),
            report=rep,
        )
        for fname, rep in _load_all_reports()
    ]
    return EvaluationReportsListResponse(reports=items)


@router.get("/compare", response_model=BaselineComparison)
def compare_evaluation_runs(
    baseline_id: str = Query(..., min_length=1),
    current_id: str = Query(..., min_length=1),
    _current_user: User = Depends(get_current_user),
):
    by_id = {rep.run_id: rep for _, rep in _load_all_reports()}
    baseline = by_id.get(baseline_id)
    current = by_id.get(current_id)
    if baseline is None or current is None:
        raise HTTPException(status_code=404, detail="Evaluation report run_id not found.")
    return compare_reports(baseline, current)


@router.get("/reports/{run_id}", response_model=EvaluationRunSummary)
def get_evaluation_report(
    run_id: str,
    _current_user: User = Depends(get_current_user),
):
    for fname, rep in _load_all_reports():
        if rep.run_id == run_id:
            return EvaluationRunSummary(
                filename=fname,
                status_badge=_classify_run_status(rep),
                report=rep,
            )
    raise HTTPException(status_code=404, detail="Evaluation report not found.")
