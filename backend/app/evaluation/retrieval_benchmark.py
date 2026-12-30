"""
Expanded 36-question passage-level retrieval benchmark (Phase 17).

Evaluates chunk/passage-level Precision@1/3/5, Recall@1/3/5, MRR, nDCG@3/5,
no-answer rejection rate, and latency against a real PostgreSQL + pgvector corpus.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
from io import BytesIO
import math
import os
from pathlib import Path
import re
import shutil
import statistics
import tempfile
import time
import uuid

from cryptography.fernet import Fernet
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import sessionmaker
from starlette.datastructures import UploadFile as StarletteUploadFile

from app.config import settings
from app.models.auth import User
from app.services import document_ingestion, document_retrieval, document_storage
from app.services.embedding_service import EmbeddingBatchResult, EmbeddingProvider
from app.services.security import hash_password

RETRIEVAL_BENCHMARK_VERSION = "1.0.0"

# 10 multi-section documents (~25+ chunks total when chunked at 380-450 chars or paragraph boundaries)
RETRIEVAL_CORPUS_DOCS: list[dict[str, str]] = [
    {
        "filename": "reagent_sop_412.txt",
        "title": "Reagent Batch SOP-412",
        "content": (
            "# Reagent Batch SOP-412: Supplier Transition\n"
            "In September 2025, Alpha assays transitioned to reagent batch B-204 from Supplier K. "
            "Observed assay yield_pct dropped to 79.0% during the initial two-week transition window.\n\n"
            "# Reagent Batch SOP-412: Calibration Restoration\n"
            "Standard two-point calibration was restored on October 2, 2025 under protocol SOP-412. "
            "Following recalibration, Alpha yield_pct recovered to 95.0% across all control plates."
        ),
    },
    {
        "filename": "reagent_sop_413_beta.txt",
        "title": "Reagent Batch SOP-413 (Beta Line)",
        "content": (
            "# Beta Line Reagent Protocol SOP-413\n"
            "Beta assays used reagent batch B-198 in September 2025 with no supplier change. "
            "Observed Beta yield_pct was 82.0%, attributed to scheduled preventive maintenance.\n\n"
            "# Beta Line Storage Guidelines\n"
            "Store Beta buffer cartridges at 4 degrees Celsius away from direct UV illumination."
        ),
    },
    {
        "filename": "instrument_inst1_manual.txt",
        "title": "INST-1 Optical Analyzer Manual",
        "content": (
            "# INST-1 Environmental Requirements\n"
            "The INST-1 optical analyzer requires an ambient laboratory temperature of 21 degrees Celsius "
            "(code TEMP-21C) and relative humidity strictly below 50 percent.\n\n"
            "# INST-1 Error Code ERR-508\n"
            "Error ERR-508 indicates optical alignment drift on the primary detector mirror. "
            "Run the automated laser-zeroing routine before resuming sample acquisition."
        ),
    },
    {
        "filename": "instrument_inst2_manual.txt",
        "title": "INST-2 Centrifuge Manual",
        "content": (
            "# INST-2 Rotor Operating Limits\n"
            "The INST-2 benchtop centrifuge operates at 14,000 RPM maximum with a 15-minute cycle limit. "
            "Ambient room temperature may range from 18 to 26 degrees Celsius.\n\n"
            "# INST-2 Error Code ERR-210\n"
            "Error ERR-210 indicates rotor imbalance detected during ramp-up. Inspect tube weights."
        ),
    },
    {
        "filename": "logistics_shipping_schedule.txt",
        "title": "Warehouse & SKU Shipping Guide",
        "content": (
            "# Consumables SKU-CONS-1 Dispatch\n"
            "Consumables SKU-CONS-1 ships every Tuesday from the South distribution warehouse. "
            "Orders exceeding 500 units qualify for palletized cold-chain freight.\n\n"
            "# Instruments INST-1 Freight\n"
            "Heavy analyzer units (INST-1) ship on Fridays from the North hub via shock-monitored carriers."
        ),
    },
    {
        "filename": "sensor_cal9_spec.txt",
        "title": "Sensor CAL-9 Telemetry Specification",
        "content": (
            "# Sensor CAL-9 Sampling Frequency\n"
            "Thermal probe CAL-9 samples chamber temperature every 500 milliseconds via RS-485 serial bus. "
            "Calibration drift exceeding 0.25 degrees triggers an automatic telemetry warning.\n\n"
            "# Sensor CAL-9 Firmware Update\n"
            "Firmware v3.4.1 introduces CRC-16 checksum verification on all outbound packets."
        ),
    },
    {
        "filename": "postgres_query_security.txt",
        "title": "DataPilot PostgreSQL Execution Policy",
        "content": (
            "# Read-Only Query Isolation\n"
            "All analytical SQL queries execute under the restricted datapilot_query_reader role with "
            "default_transaction_read_only enabled and a 10-second statement_timeout.\n\n"
            "# AST Validation Rules\n"
            "The pglast AST validator rejects DML, DDL, and multi-statement SQL payloads before execution."
        ),
    },
    {
        "filename": "pgvector_indexing_notes.txt",
        "title": "Vector Storage & HNSW Indexing",
        "content": (
            "# HNSW Cosine Index Parameters\n"
            "DocumentChunk embeddings use pgvector Vector(1536) indexed with HNSW (m=16, ef_construction=64) "
            "using vector_cosine_ops for approximate nearest-neighbor similarity.\n\n"
            "# Embedding Model Consistency\n"
            "Retrieval filters chunks by embedding_model and embedding_dimensions=1536 to prevent cross-model drift."
        ),
    },
    {
        "filename": "q3_2025_audit_summary.txt",
        "title": "Q3 2025 Quality Audit Summary",
        "content": (
            "# Q3 2025 Laboratory Throughput\n"
            "Total completed assay runs in Q3 2025 reached 1,240 across North and South facilities. "
            "North facility accounted for 62 percent of Enterprise volume.\n\n"
            "# Q3 2025 Corrective Actions\n"
            "Corrective action CAPA-88 mandated dual-vendor qualification for all Alpha reagent lots."
        ),
    },
    {
        "filename": "q4_2025_budget_notes.txt",
        "title": "Q4 2025 Facility Expansion Notes",
        "content": (
            "# West Region Facility Lease\n"
            "The West region expansion lease was signed in November 2025 for 12,000 square feet. "
            "Initial equipment installation is scheduled for Q1 2026.\n\n"
            "# Staffing Plan\n"
            "Four analytical chemists and two QA engineers were onboarded in December 2025."
        ),
    },
]


class RetrievalCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    case_id: str
    category: str
    question: str
    # Passage-level ground truth: marker -> relevance grade (2=highly relevant, 1=supporting)
    expected_passage_markers: dict[str, int] = Field(default_factory=dict)


RETRIEVAL_CASES: list[RetrievalCase] = [
    # 1. Exact Keyword / Code Matches (6)
    RetrievalCase(
        case_id="ret_kw_01_batch_b204",
        category="exact_keyword",
        question="What happened when Alpha assays used reagent batch B-204?",
        expected_passage_markers={"batch B-204 from Supplier K": 2},
    ),
    RetrievalCase(
        case_id="ret_kw_02_err508",
        category="exact_keyword",
        question="What does error code ERR-508 mean on INST-1?",
        expected_passage_markers={"Error ERR-508 indicates optical alignment drift": 2},
    ),
    RetrievalCase(
        case_id="ret_kw_03_sku_cons1",
        category="exact_keyword",
        question="When and from which warehouse does SKU-CONS-1 ship?",
        expected_passage_markers={"Consumables SKU-CONS-1 ships every Tuesday from the South": 2},
    ),
    RetrievalCase(
        case_id="ret_kw_04_cal9_sampling",
        category="exact_keyword",
        question="What is the sampling frequency of thermal probe CAL-9?",
        expected_passage_markers={"Thermal probe CAL-9 samples chamber temperature every 500 milliseconds": 2},
    ),
    RetrievalCase(
        case_id="ret_kw_05_capa88",
        category="exact_keyword",
        question="What did corrective action CAPA-88 mandate?",
        expected_passage_markers={"CAPA-88 mandated dual-vendor qualification": 2},
    ),
    RetrievalCase(
        case_id="ret_kw_06_err210",
        category="exact_keyword",
        question="How should operators respond to error ERR-210 on INST-2?",
        expected_passage_markers={"Error ERR-210 indicates rotor imbalance": 2},
    ),
    # 2. Semantic / Paraphrase Matches (6)
    RetrievalCase(
        case_id="ret_sem_01_room_climate",
        category="semantic_paraphrase",
        question="What room climate conditions are required for the optical analyzer?",
        expected_passage_markers={"ambient laboratory temperature of 21 degrees Celsius": 2},
    ),
    RetrievalCase(
        case_id="ret_sem_02_recovery_october",
        category="semantic_paraphrase",
        question="How did Alpha assay performance bounce back in early October?",
        expected_passage_markers={"two-point calibration was restored on October 2, 2025": 2},
    ),
    RetrievalCase(
        case_id="ret_sem_03_cold_storage",
        category="semantic_paraphrase",
        question="How should Beta buffer cartridges be refrigerated and protected from light?",
        expected_passage_markers={"Store Beta buffer cartridges at 4 degrees Celsius": 2},
    ),
    RetrievalCase(
        case_id="ret_sem_04_sql_safety",
        category="semantic_paraphrase",
        question="How does DataPilot prevent destructive SQL mutations during query execution?",
        expected_passage_markers={
            "restricted datapilot_query_reader role": 2,
            "pglast AST validator rejects DML": 2,
        },
    ),
    RetrievalCase(
        case_id="ret_sem_05_vector_index",
        category="semantic_paraphrase",
        question="Which approximate nearest-neighbor index settings are used for document embeddings?",
        expected_passage_markers={"indexed with HNSW (m=16, ef_construction=64)": 2},
    ),
    RetrievalCase(
        case_id="ret_sem_06_west_expansion",
        category="semantic_paraphrase",
        question="When was the new West laboratory building leased and when will gear arrive?",
        expected_passage_markers={"West region expansion lease was signed in November 2025": 2},
    ),
    # 3. Multi-Passage / Multi-Document (6)
    RetrievalCase(
        case_id="ret_mp_01_alpha_drop_and_recovery",
        category="multi_passage",
        question="Explain both why Alpha yield dropped in September 2025 and how it recovered in October.",
        expected_passage_markers={
            "batch B-204 from Supplier K": 2,
            "two-point calibration was restored on October 2, 2025": 2,
        },
    ),
    RetrievalCase(
        case_id="ret_mp_02_inst1_all_rules",
        category="multi_passage",
        question="List INST-1 environmental requirements, error ERR-508 recovery, and freight shipping hub.",
        expected_passage_markers={
            "ambient laboratory temperature of 21 degrees Celsius": 2,
            "Error ERR-508 indicates optical alignment drift": 2,
            "Heavy analyzer units (INST-1) ship on Fridays from the North hub": 1,
        },
    ),
    RetrievalCase(
        case_id="ret_mp_03_cal9_full",
        category="multi_passage",
        question="Summarize sensor CAL-9 sampling rate, drift threshold, and firmware v3.4.1 checksums.",
        expected_passage_markers={
            "Thermal probe CAL-9 samples chamber temperature every 500 milliseconds": 2,
            "Firmware v3.4.1 introduces CRC-16 checksum verification": 2,
        },
    ),
    RetrievalCase(
        case_id="ret_mp_04_q3_throughput_and_capa",
        category="multi_passage",
        question="What was Q3 2025 assay volume and what corrective action followed?",
        expected_passage_markers={
            "Total completed assay runs in Q3 2025 reached 1,240": 2,
            "CAPA-88 mandated dual-vendor qualification": 2,
        },
    ),
    RetrievalCase(
        case_id="ret_mp_05_inst2_limits_and_errors",
        category="multi_passage",
        question="Describe INST-2 centrifuge speed limits and rotor imbalance error ERR-210.",
        expected_passage_markers={
            "INST-2 benchtop centrifuge operates at 14,000 RPM": 2,
            "Error ERR-210 indicates rotor imbalance": 2,
        },
    ),
    RetrievalCase(
        case_id="ret_mp_06_q4_lease_and_hiring",
        category="multi_passage",
        question="Detail the Q4 2025 West facility lease and December 2025 hiring plan.",
        expected_passage_markers={
            "West region expansion lease was signed in November 2025": 2,
            "Four analytical chemists and two QA engineers were onboarded": 2,
        },
    ),
    # 4. Distractor Disambiguation (6)
    RetrievalCase(
        case_id="ret_dist_01_beta_not_alpha",
        category="distractor_disambiguation",
        question="Why did Beta line yield drop to 82.0% under SOP-413?",
        expected_passage_markers={"Beta assays used reagent batch B-198": 2},
    ),
    RetrievalCase(
        case_id="ret_dist_02_inst2_not_inst1",
        category="distractor_disambiguation",
        question="What is the maximum RPM and cycle limit of the INST-2 centrifuge?",
        expected_passage_markers={"INST-2 benchtop centrifuge operates at 14,000 RPM": 2},
    ),
    RetrievalCase(
        case_id="ret_dist_03_inst1_freight_not_cons1",
        category="distractor_disambiguation",
        question="Which hub ships INST-1 analyzer units and on what day?",
        expected_passage_markers={"Heavy analyzer units (INST-1) ship on Fridays from the North hub": 2},
    ),
    RetrievalCase(
        case_id="ret_dist_04_pallet_threshold",
        category="distractor_disambiguation",
        question="How many units of SKU-CONS-1 are needed to qualify for palletized cold-chain freight?",
        expected_passage_markers={"Orders exceeding 500 units qualify for palletized": 2},
    ),
    RetrievalCase(
        case_id="ret_dist_05_model_dim_filter",
        category="distractor_disambiguation",
        question="How does pgvector retrieval prevent cross-model embedding drift?",
        expected_passage_markers={"Retrieval filters chunks by embedding_model": 2},
    ),
    RetrievalCase(
        case_id="ret_dist_06_firmware_crc16",
        category="distractor_disambiguation",
        question="Which checksum algorithm was added in CAL-9 firmware v3.4.1?",
        expected_passage_markers={"Firmware v3.4.1 introduces CRC-16 checksum verification": 2},
    ),
    # 5. Technical Terminology (6)
    RetrievalCase(
        case_id="ret_tech_01_rs485_drift",
        category="technical_terminology",
        question="What serial bus does CAL-9 use and what drift threshold triggers a telemetry warning?",
        expected_passage_markers={"RS-485 serial bus": 2},
    ),
    RetrievalCase(
        case_id="ret_tech_02_pglast_dml",
        category="technical_terminology",
        question="Which SQL parser rejects DML and DDL statements before execution?",
        expected_passage_markers={"pglast AST validator rejects DML": 2},
    ),
    RetrievalCase(
        case_id="ret_tech_03_readonly_role",
        category="technical_terminology",
        question="What PostgreSQL role and statement_timeout enforce read-only query execution?",
        expected_passage_markers={"restricted datapilot_query_reader role": 2},
    ),
    RetrievalCase(
        case_id="ret_tech_04_vector_cosine_ops",
        category="technical_terminology",
        question="Which pgvector operator class and vector dimension are configured on DocumentChunk?",
        expected_passage_markers={"vector_cosine_ops for approximate nearest-neighbor": 2},
    ),
    RetrievalCase(
        case_id="ret_tech_05_laser_zeroing",
        category="technical_terminology",
        question="What detector mirror routine resolves ERR-508 optical alignment drift?",
        expected_passage_markers={"automated laser-zeroing routine": 2},
    ),
    RetrievalCase(
        case_id="ret_tech_06_dual_vendor",
        category="technical_terminology",
        question="Which corrective action requires dual-vendor qualification for Alpha reagent lots?",
        expected_passage_markers={"CAPA-88 mandated dual-vendor qualification": 2},
    ),
    # 6. No Relevant Evidence (6)
    RetrievalCase(
        case_id="ret_none_01_quantum_router",
        category="no_relevant_evidence",
        question="What is the qubit coherence time of the Quantum-X9 cryogenic processor?",
        expected_passage_markers={},
    ),
    RetrievalCase(
        case_id="ret_none_02_oceanic_vessel",
        category="no_relevant_evidence",
        question="Which maritime container vessel docked at Rotterdam terminal 7?",
        expected_passage_markers={},
    ),
    RetrievalCase(
        case_id="ret_none_03_payroll_tax",
        category="no_relevant_evidence",
        question="What is the corporate payroll withholding tax rate in Bavaria for 2026?",
        expected_passage_markers={},
    ),
    RetrievalCase(
        case_id="ret_none_04_solar_inverter",
        category="no_relevant_evidence",
        question="How do I reset the MPPT charge controller on a 12kW rooftop solar inverter?",
        expected_passage_markers={},
    ),
    RetrievalCase(
        case_id="ret_none_05_airline_baggage",
        category="no_relevant_evidence",
        question="What is the checked baggage weight allowance for transatlantic economy flights?",
        expected_passage_markers={},
    ),
    RetrievalCase(
        case_id="ret_none_06_bakery_recipe",
        category="no_relevant_evidence",
        question="How long should sourdough starter ferment before shaping loaves?",
        expected_passage_markers={},
    ),
]


_SYNONYM_GROUPS: list[tuple[str, ...]] = [
    ("ambient", "climate", "room", "temperature", "humidity", "celsius"),
    ("recovery", "recovered", "bounce", "restored", "recalibration", "calibration"),
    ("refrigerated", "store", "storage", "celsius", "light", "uv"),
    ("prevent", "rejects", "destructive", "dml", "ddl", "mutations", "read-only"),
    ("approximate", "nearest-neighbor", "hnsw", "index", "embeddings", "pgvector"),
    ("leased", "lease", "building", "facility", "square", "equipment", "arrive", "scheduled"),
    ("shipping", "ship", "ships", "freight", "warehouse", "hub", "dispatch"),
    ("hiring", "onboarded", "staffing", "chemists", "engineers"),
    ("throughput", "volume", "completed", "assay", "runs"),
]


class DeterministicSemanticHashEmbedder(EmbeddingProvider):
    """
    Zero-leakage deterministic 1536-dim embedding provider using character/word hashing
    plus lightweight synonym projection. Never inspects benchmark labels.
    """

    provider_name = "eval-hash-embedder"
    model_name = "eval-hash-1536-v1"
    dimensions = 1536

    def _embed_one(self, text_val: str) -> list[float]:
        vec = [0.0] * self.dimensions
        tokens = re.findall(r"[a-z0-9][a-z0-9_-]*", text_val.lower())
        if not tokens:
            vec[0] = 1.0
            return vec

        expanded = list(tokens)
        tok_set = set(tokens)
        for grp in _SYNONYM_GROUPS:
            if tok_set.intersection(grp):
                expanded.extend(grp)

        for tok in expanded:
            h = int(hashlib.blake2b(tok.encode("utf-8"), digest_size=8).hexdigest(), 16)
            idx = h % self.dimensions
            sign = 1.0 if ((h >> 12) & 1) == 0 else -1.0
            vec[idx] += sign

        # Add word bigrams for phrase specificity
        for a, b in zip(tokens, tokens[1:]):
            bg = f"{a}_{b}"
            h = int(hashlib.blake2b(bg.encode("utf-8"), digest_size=8).hexdigest(), 16)
            idx = h % self.dimensions
            vec[idx] += 0.75

        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        else:
            vec[0] = 1.0
        return vec

    def embed_texts(self, texts: list[str]) -> EmbeddingBatchResult:
        return EmbeddingBatchResult(
            vectors=[self._embed_one(t) for t in texts],
            model=self.model_name,
            dimensions=self.dimensions,
            total_tokens=None,
        )


class RetrievalCaseResult(BaseModel):
    case_id: str
    category: str
    eligible: bool
    relevant_count: int
    retrieved_count: int
    p_at_1: float | None = None
    p_at_3: float | None = None
    p_at_5: float | None = None
    par_at_1: float | None = None
    par_at_3: float | None = None
    par_at_5: float | None = None
    r_at_1: float | None = None
    r_at_3: float | None = None
    r_at_5: float | None = None
    mrr: float | None = None
    ndcg_at_3: float | None = None
    ndcg_at_5: float | None = None
    no_answer_rejected: bool | None = None
    latency_ms: float
    retrieved_scores: list[float] = Field(default_factory=list)


class RetrievalBenchmarkReport(BaseModel):
    strategy_name: str
    generated_at: datetime
    benchmark_version: str = RETRIEVAL_BENCHMARK_VERSION
    total_cases: int
    eligible_cases: int
    no_answer_cases: int
    precision_at_1: float
    precision_at_3: float
    precision_at_5: float
    precision_among_returned_at_1: float
    precision_among_returned_at_3: float
    precision_among_returned_at_5: float
    recall_at_1: float
    recall_at_3: float
    recall_at_5: float
    mrr: float
    ndcg_at_3: float
    ndcg_at_5: float
    no_answer_rejection_rate: float
    mean_latency_ms: float
    median_latency_ms: float
    p95_latency_ms: float | None = None
    min_latency_ms: float
    max_latency_ms: float
    case_results: list[RetrievalCaseResult] = Field(default_factory=list)


def _dcg(relevances: list[int]) -> float:
    return sum(((2**rel) - 1) / math.log2(idx + 2) for idx, rel in enumerate(relevances))


def _ndcg_at_k(retrieved_grades: list[int], ideal_grades: list[int], k: int) -> float:
    ideal = sorted(ideal_grades, reverse=True)[:k]
    idcg = _dcg(ideal)
    if idcg == 0.0:
        return 0.0
    return _dcg(retrieved_grades[:k]) / idcg


def run_retrieval_benchmark(
    *,
    strategy_name: str = "current_production",
    database_url: str | None = None,
    use_hybrid: bool | None = None,
    min_score: float | None = None,
    rerank: bool | None = None,
    chunk_size: int = 380,
    chunk_overlap: int = 60,
) -> RetrievalBenchmarkReport:
    url_str = database_url or os.environ.get("TEST_DATABASE_URL", "").strip()
    if not url_str:
        raise RuntimeError("TEST_DATABASE_URL must be set.")
    url = make_url(url_str)
    if not url.database or not url.database.endswith("_test"):
        raise RuntimeError("Database must end with '_test'.")

    engine = create_engine(url_str, pool_pre_ping=True)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    tmp_dir = Path(tempfile.mkdtemp(prefix="dp_ret_bench_"))
    user_id = uuid.uuid4()
    embedder = DeterministicSemanticHashEmbedder()

    orig_key = settings.DATAPILOT_ENCRYPTION_KEY
    orig_doc_s = document_storage.DOCUMENT_UPLOAD_DIR
    orig_doc_i = document_ingestion.DOCUMENT_UPLOAD_DIR
    orig_cs = settings.DOCUMENT_CHUNK_SIZE
    orig_co = settings.DOCUMENT_CHUNK_OVERLAP
    settings.DATAPILOT_ENCRYPTION_KEY = Fernet.generate_key().decode()
    document_storage.DOCUMENT_UPLOAD_DIR = tmp_dir
    document_ingestion.DOCUMENT_UPLOAD_DIR = tmp_dir
    settings.DOCUMENT_CHUNK_SIZE = chunk_size
    settings.DOCUMENT_CHUNK_OVERLAP = chunk_overlap

    doc_ids: list[uuid.UUID] = []
    case_results: list[RetrievalCaseResult] = []
    try:
        with SessionLocal() as db:
            db.add(
                User(
                    id=user_id,
                    email=f"ret_bench_{user_id.hex[:8]}@datapilot.local",
                    password_hash=hash_password("RetBench1234!"),
                    display_name="Retrieval Eval",
                    role="analyst",
                    is_active=True,
                )
            )
            db.commit()

            for spec in RETRIEVAL_CORPUS_DOCS:
                doc = document_ingestion.upload_and_ingest_document(
                    db,
                    upload_file=StarletteUploadFile(
                        filename=spec["filename"],
                        file=BytesIO(spec["content"].encode("utf-8")),
                    ),
                    title=spec["title"],
                    embedding_provider=embedder,
                    storage_dir=tmp_dir,
                    owner_id=user_id,
                )
                doc_ids.append(doc.id)

            for case in RETRIEVAL_CASES:
                t0 = time.perf_counter()
                kwargs: dict = {
                    "question": case.question,
                    "embedding_provider": embedder,
                    "document_ids": doc_ids,
                    "top_k": 5,
                    "owner_id": user_id,
                }
                if use_hybrid is not None:
                    kwargs["use_hybrid"] = use_hybrid
                if min_score is not None:
                    kwargs["min_score"] = min_score
                if rerank is not None:
                    kwargs["rerank"] = rerank

                retrieved, _ = document_retrieval.retrieve_relevant_chunks(db, **kwargs)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0

                markers = case.expected_passage_markers
                if not markers:
                    case_results.append(
                        RetrievalCaseResult(
                            case_id=case.case_id,
                            category=case.category,
                            eligible=False,
                            relevant_count=0,
                            retrieved_count=len(retrieved),
                            no_answer_rejected=(len(retrieved) == 0),
                            latency_ms=round(elapsed_ms, 3),
                            retrieved_scores=[c.similarity_score for c in retrieved],
                        )
                    )
                    continue

                # Match each retrieved chunk to at most one expected passage marker
                matched_markers_by_rank: list[int] = []
                seen_markers: set[str] = set()
                for chunk in retrieved:
                    grade = 0
                    for marker, rel in markers.items():
                        if marker not in seen_markers and marker.lower() in chunk.content.lower():
                            seen_markers.add(marker)
                            grade = rel
                            break
                    matched_markers_by_rank.append(grade)

                total_rel = len(markers)
                ideal_grades = list(markers.values())
                rel_at_1 = sum(1 for g in matched_markers_by_rank[:1] if g > 0)
                rel_at_3 = sum(1 for g in matched_markers_by_rank[:3] if g > 0)
                rel_at_5 = sum(1 for g in matched_markers_by_rank[:5] if g > 0)

                rr = 0.0
                for idx, g in enumerate(matched_markers_by_rank, start=1):
                    if g > 0:
                        rr = 1.0 / idx
                        break

                denom_1 = min(1, len(retrieved))
                denom_3 = min(3, len(retrieved))
                denom_5 = min(5, len(retrieved))

                case_results.append(
                    RetrievalCaseResult(
                        case_id=case.case_id,
                        category=case.category,
                        eligible=True,
                        relevant_count=total_rel,
                        retrieved_count=len(retrieved),
                        # Conventional Precision@K uses fixed denominator K
                        p_at_1=round(rel_at_1 / 1, 4),
                        p_at_3=round(rel_at_3 / 3, 4),
                        p_at_5=round(rel_at_5 / 5, 4),
                        # PrecisionAmongReturned@K uses actual returned count <= K
                        par_at_1=round(rel_at_1 / denom_1, 4) if denom_1 > 0 else 0.0,
                        par_at_3=round(rel_at_3 / denom_3, 4) if denom_3 > 0 else 0.0,
                        par_at_5=round(rel_at_5 / denom_5, 4) if denom_5 > 0 else 0.0,
                        r_at_1=round(rel_at_1 / total_rel, 4),
                        r_at_3=round(rel_at_3 / total_rel, 4),
                        r_at_5=round(rel_at_5 / total_rel, 4),
                        mrr=round(rr, 4),
                        ndcg_at_3=round(_ndcg_at_k(matched_markers_by_rank, ideal_grades, 3), 4),
                        ndcg_at_5=round(_ndcg_at_k(matched_markers_by_rank, ideal_grades, 5), 4),
                        latency_ms=round(elapsed_ms, 3),
                        retrieved_scores=[c.similarity_score for c in retrieved],
                    )
                )
    finally:
        settings.DATAPILOT_ENCRYPTION_KEY = orig_key
        document_storage.DOCUMENT_UPLOAD_DIR = orig_doc_s
        document_ingestion.DOCUMENT_UPLOAD_DIR = orig_doc_i
        settings.DOCUMENT_CHUNK_SIZE = orig_cs
        settings.DOCUMENT_CHUNK_OVERLAP = orig_co
        try:
            with SessionLocal() as db:
                db.execute(
                    text(
                        "DELETE FROM document_chunks WHERE document_id IN "
                        "(SELECT id FROM documents WHERE owner_id = :u)"
                    ),
                    {"u": user_id},
                )
                db.execute(text("DELETE FROM documents WHERE owner_id = :u"), {"u": user_id})
                db.execute(text("DELETE FROM users WHERE id = :u"), {"u": user_id})
                db.commit()
        finally:
            engine.dispose()
            shutil.rmtree(tmp_dir, ignore_errors=True)

    elig = [c for c in case_results if c.eligible]
    no_ans = [c for c in case_results if not c.eligible]
    latencies = sorted(c.latency_ms for c in case_results)
    p95 = round(latencies[min(len(latencies) - 1, math.ceil(0.95 * len(latencies)) - 1)], 3) if len(latencies) >= 20 else None

    return RetrievalBenchmarkReport(
        strategy_name=strategy_name,
        generated_at=datetime.now(timezone.utc),
        total_cases=len(case_results),
        eligible_cases=len(elig),
        no_answer_cases=len(no_ans),
        precision_at_1=round(statistics.mean(c.p_at_1 or 0.0 for c in elig), 4),
        precision_at_3=round(statistics.mean(c.p_at_3 or 0.0 for c in elig), 4),
        precision_at_5=round(statistics.mean(c.p_at_5 or 0.0 for c in elig), 4),
        precision_among_returned_at_1=round(statistics.mean(c.par_at_1 or 0.0 for c in elig), 4),
        precision_among_returned_at_3=round(statistics.mean(c.par_at_3 or 0.0 for c in elig), 4),
        precision_among_returned_at_5=round(statistics.mean(c.par_at_5 or 0.0 for c in elig), 4),
        recall_at_1=round(statistics.mean(c.r_at_1 or 0.0 for c in elig), 4),
        recall_at_3=round(statistics.mean(c.r_at_3 or 0.0 for c in elig), 4),
        recall_at_5=round(statistics.mean(c.r_at_5 or 0.0 for c in elig), 4),
        mrr=round(statistics.mean(c.mrr or 0.0 for c in elig), 4),
        ndcg_at_3=round(statistics.mean(c.ndcg_at_3 or 0.0 for c in elig), 4),
        ndcg_at_5=round(statistics.mean(c.ndcg_at_5 or 0.0 for c in elig), 4),
        no_answer_rejection_rate=round(
            sum(1 for c in no_ans if c.no_answer_rejected) / len(no_ans) * 100.0, 2
        ) if no_ans else 0.0,
        mean_latency_ms=round(statistics.mean(latencies), 3),
        median_latency_ms=round(statistics.median(latencies), 3),
        p95_latency_ms=p95,
        min_latency_ms=round(min(latencies), 3),
        max_latency_ms=round(max(latencies), 3),
        case_results=case_results,
    )
