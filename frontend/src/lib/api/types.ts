export interface HealthResponse {
  message?: string;
  status: string;
  database?: string;
}

// --- Connections & Schema Discovery (Phases 3, 6) ---
export interface ConnectionCreate {
  name: string;
  db_type?: "postgresql";
  host: string;
  port: number;
  database_name: string;
  username: string;
  password: string;
  execution_username?: string | null;
  execution_password?: string | null;
  ssl_mode?: string | null;
}

export interface ConnectionResponse {
  id: string;
  name: string;
  db_type: string;
  host: string;
  port: number;
  database_name: string;
  username: string;
  execution_username: string | null;
  ssl_mode: string | null;
  status: string;
  last_tested_at: string | null;
  last_error_category: string | null;
  last_refreshed_at: string | null;
  schema_fingerprint: string | null;
  created_at: string;
  updated_at: string;
}

export interface ConnectionTestResponse {
  success: boolean;
  status: string;
  error_category: string | null;
  message: string;
  tested_at: string;
  server_version: string | null;
}

export interface SchemaSummaryItem {
  schema_name: string;
  is_accessible: boolean;
  description: string | null;
  table_count: number;
}

export interface DiscoveredColumnResponse {
  id: string;
  column_name: string;
  ordinal_position: number;
  data_type: string;
  udt_name: string | null;
  is_nullable: boolean;
  default_expression: string | null;
  is_primary_key: boolean;
  is_foreign_key: boolean;
  description: string | null;
}

export interface DiscoveredIndexResponse {
  id: string;
  index_name: string;
  is_unique: boolean;
  is_primary: boolean;
  index_method: string | null;
  columns_or_expressions: string[];
}

export interface DiscoveredRelationshipResponse {
  id: string;
  constraint_name: string;
  source_schema: string;
  source_table: string;
  source_columns: string[];
  target_schema: string;
  target_table: string;
  target_columns: string[];
  on_update: string | null;
  on_delete: string | null;
  relationship_type: string;
}

export interface DiscoveredTableSummary {
  id: string;
  schema_name: string;
  table_name: string;
  table_type: string;
  owner: string | null;
  estimated_rows: number | null;
  primary_key_columns: string[];
  description: string | null;
  discovered_at: string;
}

export interface DiscoveredTableDetail extends DiscoveredTableSummary {
  columns: DiscoveredColumnResponse[];
  indexes: DiscoveredIndexResponse[];
  outgoing_relationships: DiscoveredRelationshipResponse[];
}

export interface SchemaRefreshResponse {
  connection_id: string;
  schema_fingerprint: string;
  previous_fingerprint: string | null;
  changed: boolean;
  is_partial: boolean;
  inaccessible_schemas: string[];
  preserved_schemas: string[];
  removed_schemas: string[];
  schemas_count: number;
  tables_count: number;
  relationships_count: number;
  refreshed_at: string;
}

export interface RelationshipContextItem {
  constraint_name: string;
  source_schema: string;
  source_table: string;
  source_columns: string[];
  target_schema: string;
  target_table: string;
  target_columns: string[];
  on_update: string | null;
  on_delete: string | null;
  relationship_type: string;
}

// --- Datasets & Ingestion (Phases 1, 4) ---
export interface DatasetSummary {
  id: string;
  filename: string;
  total_rows: number;
  total_columns: number;
  created_at: string;
}

export interface DatasetDetail extends DatasetSummary {
  columns: string[];
  profile: Record<string, unknown>;
}

export interface ImportColumnPreview {
  original_name: string;
  normalized_name: string;
  ordinal_position: number;
  inferred_type: string;
  selected_type: string;
  nullable: boolean;
  sample_values: unknown[];
  warnings: string[];
  name_transformed: boolean;
}

export interface ImportPreviewResponse {
  dataset_id: string;
  original_filename: string;
  destination_schema: string;
  proposed_table_name: string;
  next_version: number;
  total_rows: number;
  total_columns: number;
  columns: ImportColumnPreview[];
  warnings: string[];
}

export interface DatasetImportResponse {
  id: string;
  dataset_id: string;
  original_filename: string;
  destination_database: string;
  destination_schema: string;
  destination_table: string;
  status: string;
  import_version: number;
  source_row_count: number | null;
  imported_row_count: number | null;
  imported_column_count: number | null;
  duration_ms: number | null;
  failure_category: string | null;
  failure_message: string | null;
  created_at: string;
}

// --- Documents & RAG (Phase 10) ---
export interface DocumentResponse {
  id: string;
  original_filename: string;
  mime_type: string;
  file_extension: string;
  file_size_bytes: number;
  checksum_sha256: string;
  version: number;
  parent_document_id: string | null;
  title: string | null;
  status: string;
  extraction_status: string;
  embedding_status: string;
  page_count: number | null;
  chunk_count: number;
  embedding_model: string | null;
  embedding_dimensions: number | null;
  error_category: string | null;
  error_message: string | null;
  created_at: string;
  updated_at: string;
}

export interface DocumentListResponse {
  items: DocumentResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface DocumentChunkItem {
  id: string;
  document_id: string;
  document_version: number;
  chunk_index: number;
  page_start: number | null;
  page_end: number | null;
  char_start: number;
  char_end: number;
  content: string;
  token_count: number | null;
}

export interface RAGCitationItem {
  document_id: string;
  document_version: number;
  filename: string;
  chunk_id: string;
  chunk_index: number;
  page_start: number | null;
  page_end: number | null;
  passage: string;
  similarity_score: number;
}

export interface RAGAskResponse {
  question: string;
  status: string;
  answer: string | null;
  insufficient_evidence: boolean;
  citations: RAGCitationItem[];
  retrieved_count: number;
  limitations: string[];
  embedding_model: string | null;
  llm_provider: string | null;
  llm_model: string | null;
  error_category: string | null;
  error_message: string | null;
}

// --- Visualizations (Phase 9) ---
export interface VisualizationAxis {
  column: string;
  label: string;
  data_type: string;
}

export interface VisualizationSeries {
  key: string;
  label: string;
  data_type: string;
}

export interface VisualizationMethodology {
  selection_reason: string;
  transformation: string;
  null_handling: string;
  point_limit_applied: boolean;
  category_limit_applied: boolean;
  source_query_execution_id: string | null;
}

export interface VisualizationResponse {
  status: "available" | "not_applicable" | "empty" | "unavailable";
  chart_type: "line" | "bar" | "scatter" | "histogram" | "table";
  title: string;
  description: string | null;
  x_axis: VisualizationAxis | null;
  y_axis: VisualizationAxis | null;
  series: VisualizationSeries[];
  data: Record<string, unknown>[];
  methodology: VisualizationMethodology;
  pattern_summary: string | null;
  limitations: string[];
  fallback_reason: string | null;
}

// --- SQL Queries & History (Phases 5, 7, 8) ---
export interface QueryColumnMetadata {
  name: string;
  data_type: string | null;
}

export interface RerunEligibility {
  eligible: boolean;
  reason: string | null;
  requires_parameters: boolean;
  connection_available: boolean;
  schema_changed: boolean;
}

export interface QueryExecutionResponse {
  id: string;
  connection_id: string | null;
  target_type: string;
  sql_text: string;
  status: string;
  columns: QueryColumnMetadata[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  timed_out: boolean;
  duration_ms: number | null;
  started_at: string;
  completed_at: string | null;
  error_category: string | null;
  error_message: string | null;
  investigation_id: string | null;
  parent_execution_id: string | null;
  natural_language_query_id: string | null;
  query_source: string;
  original_question: string | null;
  generated_sql: string | null;
  executed_sql: string | null;
  had_parameters: boolean;
  parameter_count: number;
  connection_snapshot_json: Record<string, unknown> | null;
  schema_fingerprint: string | null;
  schema_snapshot_note: string | null;
  dataset_provenance_json: Record<string, unknown> | null;
  result_size_bytes: number | null;
  result_snapshot_note: string | null;
  rerun_eligibility: RerunEligibility | null;
  visualization: VisualizationResponse | null;
}

export interface NLSQLAskResponse {
  nl_query_id: string;
  connection_id: string;
  investigation_id: string | null;
  question: string;
  status: string;
  interpretation: Record<string, unknown> | null;
  context_summary: Record<string, unknown> | null;
  relevant_tables: string[];
  relevant_columns: string[];
  generated_sql: string | null;
  sql_parameters: Record<string, unknown> | null;
  sql_explanation: string | null;
  answer_summary: string | null;
  assumptions: string[];
  limitations: string[];
  confidence: string | null;
  clarification_questions: string[];
  columns: QueryColumnMetadata[];
  rows: unknown[][];
  row_count: number;
  truncated: boolean;
  retry_count: number;
  query_execution_id: string | null;
  duration_ms: number | null;
  llm_provider: string | null;
  llm_model: string | null;
  token_usage: Record<string, unknown> | null;
  visualization: VisualizationResponse | null;
  error_category: string | null;
  error_message: string | null;
}

export interface QueryHistoryItem {
  id: string;
  connection_id: string | null;
  target_type: string;
  sql_text: string;
  status: string;
  row_count: number;
  truncated: boolean;
  timed_out: boolean;
  duration_ms: number | null;
  started_at: string;
  completed_at: string | null;
  error_category: string | null;
  error_message: string | null;
  investigation_id: string | null;
  parent_execution_id: string | null;
  natural_language_query_id: string | null;
  query_source: string;
  original_question: string | null;
  had_parameters: boolean;
  connection_snapshot_json: Record<string, unknown> | null;
  schema_fingerprint: string | null;
  created_at: string;
}

export interface QueryHistoryResponse {
  items: QueryHistoryItem[];
  total: number;
  limit: number;
  offset: number;
}

// --- Investigations, Combined & Orchestration (Phases 8, 11, 12) ---
export interface InvestigationResponse {
  id: string;
  title: string;
  original_question: string | null;
  status: string;
  connection_id: string | null;
  created_at: string;
  updated_at: string;
  query_count: number;
}

export interface InvestigationListResponse {
  items: InvestigationResponse[];
  total: number;
  limit: number;
  offset: number;
}

export interface InvestigationDetailResponse extends InvestigationResponse {
  queries: QueryHistoryItem[];
}

export interface InvestigationStepAttemptResponse {
  id: string;
  attempt_number: number;
  status: string;
  error_category: string | null;
  error_message: string | null;
  started_at: string;
  completed_at: string | null;
}

export interface InvestigationStepResponse {
  id: string;
  step_key: string;
  step_type: string;
  sequence_order: number;
  description: string;
  depends_on: string[];
  required: boolean;
  status: string;
  attempt_count: number;
  result_ref_json: Record<string, unknown> | null;
  error_category: string | null;
  error_message: string | null;
  started_at: string | null;
  completed_at: string | null;
  attempts: InvestigationStepAttemptResponse[];
}

export interface InvestigationPlanResponse {
  investigation_id: string;
  question: string;
  route: string;
  status: string;
  schema_fingerprint: string | null;
  document_versions_json: Record<string, unknown> | null;
  summary: string | null;
  clarification_questions: string[];
  limitations: string[];
  source_drift_warnings: string[];
  cited_chunk_ids: string[];
  error_category: string | null;
  error_message: string | null;
  steps: InvestigationStepResponse[];
}

export interface OrchestrateInvestigationRequest {
  question: string;
  title?: string | null;
  connection_id?: string | null;
  document_ids?: string[] | null;
  document_version?: number | null;
  top_k?: number;
  max_rows?: number;
  statistical_tool_available?: boolean;
}

export interface OrchestratedInvestigationResponse {
  investigation_id: string;
  question: string;
  route: string;
  status: string;
  summary: string | null;
  combined_id: string | null;
  query_execution_id: string | null;
  nl_query_id: string | null;
  analysis_id: string | null;
  cited_chunk_ids: string[];
  clarification_questions: string[];
  limitations: string[];
  source_drift_warnings: string[];
  steps: InvestigationStepResponse[];
  error_category: string | null;
  error_message: string | null;
}

export interface CombinedInvestigationResponse {
  combined_id: string;
  investigation_id: string | null;
  question: string;
  status: string;
  sql_status: string;
  document_status: string;
  summary: string | null;
  sql_evidence: Record<string, unknown> | null;
  document_evidence: RAGCitationItem[];
  evidence_items: Array<{
    evidence_id: string;
    source_type: string;
    source_id: string;
    source_version: number | null;
    source_reference: string;
    retrieved_at: string;
    metadata: Record<string, unknown>;
    content: Record<string, unknown>;
    limitations: string[];
  }>;
  comparison: {
    temporal?: Record<string, unknown> | null;
    groups?: Record<string, unknown> | null;
    agreements?: string[];
    contradictions?: string[];
    verified_observations?: string[];
    document_statements?: string[];
    possible_explanations?: string[];
    unsupported_hypotheses?: string[];
    causation_established?: boolean;
  } | null;
  visualization: VisualizationResponse | null;
  cited_query_execution_ids: string[];
  cited_chunk_ids: string[];
  clarification_questions: string[];
  uncertainty: string | null;
  limitations: string[];
  error_category: string | null;
  error_message: string | null;
  created_at: string;
}

// --- Statistical Analysis (Phase 13) ---
export type AnalysisToolName =
  | "descriptive_statistics"
  | "missing_value_analysis"
  | "correlation_analysis"
  | "group_comparison"
  | "distribution_analysis"
  | "outlier_detection"
  | "trend_analysis"
  | "linear_regression"
  | "anomaly_detection"
  | "forecasting";

export interface AnalysisRunRequest {
  tool_name: AnalysisToolName;
  query_execution_id?: string | null;
  investigation_id?: string | null;
  columns?: QueryColumnMetadata[] | null;
  rows?: unknown[][] | null;
  parameters?: Record<string, unknown>;
}

export interface AnalysisRunResponse {
  analysis_id: string;
  investigation_id: string | null;
  query_execution_id: string | null;
  connection_id: string | null;
  tool_name: string;
  analysis_type: string;
  method: string;
  input_columns: string[];
  parameters: Record<string, unknown>;
  random_seed: number | null;
  sample_size: number;
  missing_value_policy: string;
  status: string;
  result: Record<string, unknown> | null;
  limitations: string[];
  error_category: string | null;
  error_message: string | null;
  created_at: string;
}

// --- Evidence & Verification (Phase 14) ---
export type VerificationStatus =
  | "supported"
  | "partially_supported"
  | "contradicted"
  | "unverifiable"
  | "unsupported"
  | "not_applicable";

export interface DecomposedClaim {
  claim_text: string;
  claim_kind: "observation" | "causal_inference" | "explanation" | "numerical" | "hypothesis";
  status: VerificationStatus;
  issue_codes: string[];
  reason: string;
}

export interface DeterministicCheckResult {
  check_type: string;
  status: VerificationStatus;
  issue_codes: string[];
  detail: string;
  source_id: string | null;
  metadata: Record<string, unknown>;
}

export interface EvidenceRecordResponse {
  id: string;
  investigation_id: string;
  evidence_type: string;
  query_execution_id: string | null;
  document_chunk_id: string | null;
  analysis_run_id: string | null;
  source_reference: string;
  source_timestamp: string | null;
  source_version: number | null;
  schema_fingerprint: string | null;
  is_stale: boolean;
  metadata_json: Record<string, unknown> | null;
  created_at: string;
}

export interface FindingEvidenceLinkResponse {
  relationship_type: string;
  relevance_order: number;
  evidence: EvidenceRecordResponse;
}

export interface FindingResponse {
  id: string;
  investigation_id: string;
  finding_text: string;
  finding_type: string;
  original_content: string;
  generation_method: string;
  confidence: number | null;
  verification_status: VerificationStatus;
  provenance_json: Record<string, unknown> | null;
  created_at: string;
}

export interface VerificationRunResponse {
  id: string;
  investigation_id: string;
  finding_id: string | null;
  verification_status: VerificationStatus;
  issue_codes: string[];
  explanation: string;
  decomposed_claims: DecomposedClaim[];
  deterministic_checks: DeterministicCheckResult[];
  semantic_checks: Record<string, unknown> | null;
  limitations: string[];
  verified_at: string;
}

export interface InvestigationVerificationResponse {
  investigation_id: string;
  overall_status: VerificationStatus;
  findings: FindingResponse[];
  verification_runs: VerificationRunResponse[];
  evidence_records: EvidenceRecordResponse[];
  limitations: string[];
}

export interface VerifyInvestigationRequest {
  findings?: Array<{
    finding_text: string;
    finding_type?: string;
    query_execution_ids?: string[];
    document_chunk_ids?: string[];
    analysis_run_ids?: string[];
    claimed_numeric_value?: number | null;
    claimed_previous_value?: number | null;
    claimed_current_value?: number | null;
    is_percentage_change?: boolean;
    claimed_method?: string | null;
    claimed_sample_size?: number | null;
    claimed_page_number?: number | null;
    visualization_data?: Record<string, unknown> | null;
  }>;
  permitted_document_ids?: string[] | null;
  include_semantic_verification?: boolean;
}

// --- Authentication & Authorization (Phase 16) ---
export type UserRole = "admin" | "analyst" | "viewer";

export interface UserProfileResponse {
  id: string;
  email: string;
  display_name: string | null;
  role: UserRole;
  is_active: boolean;
  created_at: string;
}

export interface AuthSessionResponse {
  user: UserProfileResponse;
  csrf_token: string;
  expires_at: string;
}

export interface RegisterRequest {
  email: string;
  password: string;
  display_name?: string | null;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface ResetPasswordRequest {
  token: string;
  new_password: string;
}

export interface AdminUserUpdateRequest {
  role?: UserRole;
  is_active?: boolean;
}

export interface AdminCreateResetTokenResponse {
  user_id: string;
  reset_token: string;
  expires_at: string;
  note: string;
}

export interface AdminClaimLegacyResponse {
  claimed_counts: Record<string, number>;
  total_claimed: number;
}

export interface SecurityAuditLogResponse {
  id: string;
  event_type: string;
  actor_user_id: string | null;
  target_user_id: string | null;
  resource_type: string | null;
  resource_id: string | null;
  success: boolean;
  detail: string | null;
  ip_address: string | null;
  created_at: string;
}

export interface DocumentChunkListResponse {
  items: DocumentChunkItem[];
}
