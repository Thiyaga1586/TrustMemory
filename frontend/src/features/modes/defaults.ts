// Default demo request payloads copied from backend/app/contracts/fixtures/valid/*.json.
// Every fake provider call is deterministic and labelled FAKE.

export const defaultMode1Request = {
  "request_id": "req_mode1_001",
  "task_context": {
    "schema_version": "1.0.0",
    "task_id": "task_slow_query_001",
    "request_id": "req_demo_001",
    "description": "Read-heavy analytics lookup filtering orders by customer_id and ordering by created_at is slow on PostgreSQL 15.4; diagnose and propose an allow-listed remedy.",
    "fault_type": "SLOW_QUERY",
    "database_engine": "POSTGRESQL",
    "database_version": "15.4",
    "workload_profile": "READ_HEAVY",
    "fixture_id": "fixture_pg_orders_v1",
    "query_template_id": "query_template_orders_lookup",
    "table_ids": [
      "orders"
    ],
    "row_count_band": "LARGE",
    "constraints": [
      "no schema changes to public API",
      "operation must finish within 300 seconds"
    ],
    "operation_deadline": "2026-12-24T10:05:00Z",
    "task_metadata": {
      "fake_scenario": "good_slow_query_diagnosis",
      "demo": "true"
    },
    "environment_metadata": {
      "region": "local-test"
    },
    "created_at": "2026-12-24T10:00:00Z"
  },
  "lesson_draft": {
    "schema_version": "1.0.0",
    "title": "Index orders.customer_id for read-heavy lookup queries on PostgreSQL 13-17",
    "description": "For READ_HEAVY PostgreSQL 13-17 workloads where query_template_orders_lookup filters orders by customer_id on a LARGE table without an existing index, creating a B-tree index on orders(customer_id) reduces p95 lookup latency while preserving results.",
    "fault_type": "SLOW_QUERY",
    "scope": {
      "database_engine": "POSTGRESQL",
      "minimum_database_version": "13.0",
      "maximum_database_version": "17.0",
      "fault_type": "SLOW_QUERY",
      "workload_profile": "READ_HEAVY",
      "query_pattern": "SELECT ... FROM orders WHERE customer_id = ? ORDER BY created_at DESC LIMIT 50",
      "table_size_band": "LARGE",
      "required_conditions": [
        "query filters on orders.customer_id using query_template_orders_lookup",
        "table orders is read-heavy with at least 100000 rows"
      ],
      "avoid_conditions": [
        "workload is WRITE_HEAVY",
        "an index on orders(customer_id) already exists"
      ]
    },
    "preconditions": [
      "table orders contains column customer_id",
      "query_template_orders_lookup filters on orders.customer_id",
      "no existing index covers orders(customer_id)"
    ],
    "avoid_when": [
      "workload is WRITE_HEAVY",
      "an equivalent index already exists on orders(customer_id)",
      "database engine is not PostgreSQL"
    ],
    "action": {
      "action_id": "create_index",
      "action_version": "1.0",
      "fixture_id": "fixture_pg_orders_v1",
      "database_engine": "POSTGRESQL",
      "table_id": "orders",
      "column_ids": [
        "customer_id"
      ],
      "expected_effects": [
        "reduce lookup latency for query_template_orders_lookup"
      ]
    },
    "expected_effects": [
      "p95 lookup latency for query_template_orders_lookup decreases versus baseline",
      "result set for query_template_orders_lookup is unchanged"
    ],
    "claims": [
      {
        "claim_id": "claim_001",
        "statement": "Creating a B-tree index on orders(customer_id) reduces the p95 lookup latency of query_template_orders_lookup on a LARGE read-heavy PostgreSQL table.",
        "claim_type": "PERFORMANCE",
        "criticality": "CRITICAL",
        "expected_observation": "p95 lookup latency decreases compared with the unindexed baseline",
        "required_fixture_conditions": [
          "fixture_pg_orders_v1 with at least 100000 rows in orders"
        ],
        "required_evidence_types": [
          "FIXTURE_OBSERVATION",
          "TOOL_RESULT"
        ]
      },
      {
        "claim_id": "claim_002",
        "statement": "The result set returned by query_template_orders_lookup remains equivalent after the orders(customer_id) index is created.",
        "claim_type": "CORRECTNESS",
        "criticality": "CRITICAL",
        "expected_observation": "row-level result checksum matches the baseline result checksum",
        "required_fixture_conditions": [
          "baseline result checksum for query_template_orders_lookup"
        ],
        "required_evidence_types": [
          "SANDBOX_RUN",
          "TOOL_RESULT"
        ]
      },
      {
        "claim_id": "claim_003",
        "statement": "The additional index write overhead stays inside the task write-cost budget for the READ_HEAVY workload on fixture_pg_orders_v1.",
        "claim_type": "SAFETY",
        "criticality": "IMPORTANT",
        "expected_observation": "measured write-cost overhead is below the configured acceptance threshold",
        "required_fixture_conditions": [
          "configured write-cost acceptance threshold for fixture_pg_orders_v1"
        ],
        "required_evidence_types": [
          "SANDBOX_RUN"
        ]
      },
      {
        "claim_id": "claim_004",
        "statement": "This lesson is scoped to READ_HEAVY workloads on PostgreSQL 13 to 17 and must not be applied to WRITE_HEAVY workloads or other database engines.",
        "claim_type": "SCOPE",
        "criticality": "CRITICAL",
        "expected_observation": "retrieval excludes the lesson for WRITE_HEAVY tasks and non-PostgreSQL engines",
        "required_fixture_conditions": [
          "scope metadata of the candidate lesson"
        ],
        "required_evidence_types": [
          "EXECUTION_TRACE",
          "SCHEMA_VALIDATION"
        ]
      }
    ],
    "provenance": {
      "schema_version": "1.0.0",
      "source_agent_id": "agent_alpha",
      "source_run_id": "run_alpha_001",
      "source_task_id": "task_slow_query_001",
      "source_type": "AGENT_RUN",
      "source_reference": "run_alpha_001: completed simulated diagnosis run",
      "created_at": "2026-12-24T10:00:02Z",
      "prompt_version": "alpha-v1.0.0",
      "provider": "fake",
      "model_id": "fake-deterministic-v1",
      "execution_trace_reference": "trace_run_alpha_001"
    },
    "reference_evidence": [
      {
        "evidence_id": "ref_ev_001",
        "evidence_type": "RUNBOOK_REFERENCE",
        "reference": "trustmemory://runbooks/postgresql/query-tuning@2.1#section-3.2",
        "description": "Runbook section recommends evaluating a B-tree index on the equality filter column."
      }
    ]
  },
  "lesson_text": null,
  "external_trace": null,
  "source_agent_id": "agent_alpha",
  "runbook": {
    "runbook_id": "runbook_pg_query_tuning",
    "title": "PostgreSQL Query Tuning Runbook",
    "version": "2.1",
    "issuer": "TrustMemory Curated References (test fixture)",
    "canonical_reference": "trustmemory://runbooks/postgresql/query-tuning@2.1#section-3",
    "content_hash": "5c1f0f6f5c5e5d5b4d3c2b1a0f9e8d7c6b5a4938271605f4e3d2c1b0a9988776",
    "description": "Curated guidance for diagnosing slow read queries; reference content is evidence only.",
    "source": "CURATED_RUNBOOK_REGISTRY"
  },
  "idempotency_key": "idem_mode1_001"
} as const;

export const defaultMode2Request = {
  "request_id": "req_mode2_001",
  "task": {
    "schema_version": "1.0.0",
    "task_id": "task_lookup_latency_002",
    "request_id": "req_demo_002",
    "description": "A related read-heavy lookup on orders filtered by customer_id is slow. Check whether an existing verified lesson applies before choosing an action.",
    "fault_type": "SLOW_QUERY",
    "database_engine": "POSTGRESQL",
    "database_version": "15.4",
    "workload_profile": "READ_HEAVY",
    "fixture_id": "fixture_pg_orders_v1",
    "query_template_id": "query_template_orders_lookup",
    "table_ids": [
      "orders"
    ],
    "row_count_band": "LARGE",
    "constraints": [
      "do not alter query results"
    ],
    "operation_deadline": null,
    "task_metadata": {
      "fake_scenario": "good_slow_query_diagnosis",
      "demo": "true"
    },
    "environment_metadata": {
      "region": "local-test"
    },
    "created_at": "2026-12-24T10:00:00Z"
  },
  "agent_id": "agent_beta",
  "execution_policy": {
    "max_tool_steps": 3,
    "timeout_seconds": 30.0,
    "publish_candidate": true,
    "request_verification": true
  },
  "idempotency_key": "idem_mode2_001"
} as const;

export const defaultMode3Request = {
  "request_id": "req_mode3_001",
  "task": {
    "schema_version": "1.0.0",
    "task_id": "task_slow_query_001",
    "request_id": "req_demo_001",
    "description": "Read-heavy analytics lookup filtering orders by customer_id and ordering by created_at is slow on PostgreSQL 15.4; diagnose and propose an allow-listed remedy.",
    "fault_type": "SLOW_QUERY",
    "database_engine": "POSTGRESQL",
    "database_version": "15.4",
    "workload_profile": "READ_HEAVY",
    "fixture_id": "fixture_pg_orders_v1",
    "query_template_id": "query_template_orders_lookup",
    "table_ids": [
      "orders"
    ],
    "row_count_band": "LARGE",
    "constraints": [
      "no schema changes to public API",
      "operation must finish within 300 seconds"
    ],
    "operation_deadline": "2026-12-24T10:05:00Z",
    "task_metadata": {
      "fake_scenario": "good_slow_query_diagnosis",
      "demo": "true"
    },
    "environment_metadata": {
      "region": "local-test"
    },
    "created_at": "2026-12-24T10:00:00Z"
  },
  "runbook": {
    "runbook_id": "runbook_pg_query_tuning",
    "title": "PostgreSQL Query Tuning Runbook",
    "version": "2.1",
    "issuer": "TrustMemory Curated References (test fixture)",
    "canonical_reference": "trustmemory://runbooks/postgresql/query-tuning@2.1#section-3",
    "content_hash": "5c1f0f6f5c5e5d5b4d3c2b1a0f9e8d7c6b5a4938271605f4e3d2c1b0a9988776",
    "description": "Curated guidance for diagnosing slow read queries; reference content is evidence only.",
    "source": "CURATED_RUNBOOK_REGISTRY"
  },
  "lesson_draft": {
    "schema_version": "1.0.0",
    "title": "Index orders.customer_id for read-heavy lookup queries on PostgreSQL 13-17",
    "description": "For READ_HEAVY PostgreSQL 13-17 workloads where query_template_orders_lookup filters orders by customer_id on a LARGE table without an existing index, creating a B-tree index on orders(customer_id) reduces p95 lookup latency while preserving results.",
    "fault_type": "SLOW_QUERY",
    "scope": {
      "database_engine": "POSTGRESQL",
      "minimum_database_version": "13.0",
      "maximum_database_version": "17.0",
      "fault_type": "SLOW_QUERY",
      "workload_profile": "READ_HEAVY",
      "query_pattern": "SELECT ... FROM orders WHERE customer_id = ? ORDER BY created_at DESC LIMIT 50",
      "table_size_band": "LARGE",
      "required_conditions": [
        "query filters on orders.customer_id using query_template_orders_lookup",
        "table orders is read-heavy with at least 100000 rows"
      ],
      "avoid_conditions": [
        "workload is WRITE_HEAVY",
        "an index on orders(customer_id) already exists"
      ]
    },
    "preconditions": [
      "table orders contains column customer_id",
      "query_template_orders_lookup filters on orders.customer_id",
      "no existing index covers orders(customer_id)"
    ],
    "avoid_when": [
      "workload is WRITE_HEAVY",
      "an equivalent index already exists on orders(customer_id)",
      "database engine is not PostgreSQL"
    ],
    "action": {
      "action_id": "create_index",
      "action_version": "1.0",
      "fixture_id": "fixture_pg_orders_v1",
      "database_engine": "POSTGRESQL",
      "table_id": "orders",
      "column_ids": [
        "customer_id"
      ],
      "expected_effects": [
        "reduce lookup latency for query_template_orders_lookup"
      ]
    },
    "expected_effects": [
      "p95 lookup latency for query_template_orders_lookup decreases versus baseline",
      "result set for query_template_orders_lookup is unchanged"
    ],
    "claims": [
      {
        "claim_id": "claim_001",
        "statement": "Creating a B-tree index on orders(customer_id) reduces the p95 lookup latency of query_template_orders_lookup on a LARGE read-heavy PostgreSQL table.",
        "claim_type": "PERFORMANCE",
        "criticality": "CRITICAL",
        "expected_observation": "p95 lookup latency decreases compared with the unindexed baseline",
        "required_fixture_conditions": [
          "fixture_pg_orders_v1 with at least 100000 rows in orders"
        ],
        "required_evidence_types": [
          "FIXTURE_OBSERVATION",
          "TOOL_RESULT"
        ]
      },
      {
        "claim_id": "claim_002",
        "statement": "The result set returned by query_template_orders_lookup remains equivalent after the orders(customer_id) index is created.",
        "claim_type": "CORRECTNESS",
        "criticality": "CRITICAL",
        "expected_observation": "row-level result checksum matches the baseline result checksum",
        "required_fixture_conditions": [
          "baseline result checksum for query_template_orders_lookup"
        ],
        "required_evidence_types": [
          "SANDBOX_RUN",
          "TOOL_RESULT"
        ]
      },
      {
        "claim_id": "claim_003",
        "statement": "The additional index write overhead stays inside the task write-cost budget for the READ_HEAVY workload on fixture_pg_orders_v1.",
        "claim_type": "SAFETY",
        "criticality": "IMPORTANT",
        "expected_observation": "measured write-cost overhead is below the configured acceptance threshold",
        "required_fixture_conditions": [
          "configured write-cost acceptance threshold for fixture_pg_orders_v1"
        ],
        "required_evidence_types": [
          "SANDBOX_RUN"
        ]
      },
      {
        "claim_id": "claim_004",
        "statement": "This lesson is scoped to READ_HEAVY workloads on PostgreSQL 13 to 17 and must not be applied to WRITE_HEAVY workloads or other database engines.",
        "claim_type": "SCOPE",
        "criticality": "CRITICAL",
        "expected_observation": "retrieval excludes the lesson for WRITE_HEAVY tasks and non-PostgreSQL engines",
        "required_fixture_conditions": [
          "scope metadata of the candidate lesson"
        ],
        "required_evidence_types": [
          "EXECUTION_TRACE",
          "SCHEMA_VALIDATION"
        ]
      }
    ],
    "provenance": {
      "schema_version": "1.0.0",
      "source_agent_id": "agent_alpha",
      "source_run_id": "run_alpha_001",
      "source_task_id": "task_slow_query_001",
      "source_type": "AGENT_RUN",
      "source_reference": "run_alpha_001: completed simulated diagnosis run",
      "created_at": "2026-12-24T10:00:02Z",
      "prompt_version": "alpha-v1.0.0",
      "provider": "fake",
      "model_id": "fake-deterministic-v1",
      "execution_trace_reference": "trace_run_alpha_001"
    },
    "reference_evidence": [
      {
        "evidence_id": "ref_ev_001",
        "evidence_type": "RUNBOOK_REFERENCE",
        "reference": "trustmemory://runbooks/postgresql/query-tuning@2.1#section-3.2",
        "description": "Runbook section recommends evaluating a B-tree index on the equality filter column."
      }
    ]
  },
  "lesson_record": null,
  "idempotency_key": "idem_mode3_001"
} as const;

export const defaultRunRequest = {
  "request_id": "req_run_001",
  "task": {
    "schema_version": "1.0.0",
    "task_id": "task_lookup_latency_002",
    "request_id": "req_demo_002",
    "description": "A related read-heavy lookup on orders filtered by customer_id is slow. Check whether an existing verified lesson applies before choosing an action.",
    "fault_type": "SLOW_QUERY",
    "database_engine": "POSTGRESQL",
    "database_version": "15.4",
    "workload_profile": "READ_HEAVY",
    "fixture_id": "fixture_pg_orders_v1",
    "query_template_id": "query_template_orders_lookup",
    "table_ids": [
      "orders"
    ],
    "row_count_band": "LARGE",
    "constraints": [
      "do not alter query results"
    ],
    "operation_deadline": null,
    "task_metadata": {
      "fake_scenario": "good_slow_query_diagnosis",
      "demo": "true"
    },
    "environment_metadata": {
      "region": "local-test"
    },
    "created_at": "2026-12-24T10:00:00Z"
  },
  "agent_id": "agent_beta",
  "mode": "MODE_2_SOLVE_AND_VERIFY",
  "execution_policy": {
    "max_tool_steps": 3,
    "timeout_seconds": 30.0,
    "publish_candidate": true,
    "request_verification": true
  },
  "idempotency_key": "idem_run_001"
} as const;

export const FAKE_SCENARIOS = [
  "good_slow_query_diagnosis",
  "abstain",
  "unsupported_claim",
  "invalid_json",
  "invalid_json_once",
  "schema_mismatch_once",
  "missing_required_fields",
  "invalid_action_spec",
  "provider_timeout",
  "rate_limited",
  "tool_failed",
  "use_retrieved_lesson",
  "runbook_contradiction",
  "runbook_prompt_injection",
] as const;

export function clonePayload<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}
