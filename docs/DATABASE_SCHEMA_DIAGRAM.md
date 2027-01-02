# DataPilot AI — Database Schema Diagram

Reflects the actual SQLAlchemy models and Alembic head `9c4f2a1d8b3e` (`public` + `datapilot_data` schemas).

```mermaid
erDiagram
    users ||--o{ datasets : owns
    users ||--o{ database_connections : owns
    users ||--o{ documents : owns
    users ||--o{ investigations : owns
    users ||--o{ query_executions : owns
    users ||--o{ natural_language_queries : owns
    users ||--o{ analysis_runs : owns
    users ||--o{ metric_monitors : owns
    users ||--o{ automation_tokens : owns
    users ||--o{ security_audit_logs : generates
    users ||--o{ user_sessions : holds

    datasets ||--o{ dataset_imports : versioned_by
    database_connections ||--o{ discovered_schemas : discovers
    discovered_schemas ||--o{ discovered_tables : contains
    discovered_tables ||--o{ discovered_columns : has
    discovered_tables ||--o{ discovered_indexes : has
    database_connections ||--o{ discovered_relationships : tracks
    database_connections ||--o{ semantic_table_metadata : annotates
    database_connections ||--o{ semantic_column_metadata : annotates

    documents ||--o{ document_chunks : splits_into
    investigations ||--o{ investigation_steps : executes
    investigation_steps ||--o{ investigation_step_attempts : retries
    investigations ||--o{ query_executions : groups
    investigations ||--o{ natural_language_queries : tracks
    investigations ||--o{ analysis_runs : runs
    investigations ||--o{ combined_investigations : synthesizes
    investigations ||--o{ findings : produces
    investigations ||--o{ verification_runs : verified_by

    findings ||--o{ finding_evidence : supported_by
    evidence_records ||--o{ finding_evidence : links_to
    verification_runs ||--o{ evidence_records : records

    metric_monitors ||--o{ automation_executions : triggers
```
