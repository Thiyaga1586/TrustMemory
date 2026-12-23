import { useMemo, useState } from "react";
import { ApiError, api } from "../../api";
import type { ModeResult } from "../../api";
import { ErrorBanner } from "../../components/shared/ErrorBanner";
import { JsonBlock } from "../../components/shared/JsonBlock";
import { ResultView } from "../../components/shared/ResultView";
import { SimulationNotice } from "../../components/shared/SimulationNotice";
import {
  FAKE_SCENARIOS,
  clonePayload,
  defaultMode1Request,
  defaultMode2Request,
  defaultMode3Request,
} from "./defaults";

export type ModeKey = "mode1" | "mode2" | "mode3";

const MODE_META: Record<
  ModeKey,
  { title: string; endpoint: string; description: string; submitLabel: string }
> = {
  mode1: {
    title: "Mode 1 - Verify Lesson",
    endpoint: "POST /api/v1/modes/verify-lesson",
    description:
      "Verify a supplied lesson draft, free-text lesson, or external trace. Exactly one input must be present. Drafts are untrusted until the shared verification pipeline applies a verifier report through collective memory authority.",
    submitLabel: "Verify lesson",
  },
  mode2: {
    title: "Mode 2 - Solve and Verify",
    endpoint: "POST /api/v1/modes/solve-and-verify",
    description:
      "Run a specialist agent (Alpha or Beta) on the task. The agent proposes and executes at most one allow-listed typed action through the approved executor port, extracts a private experience and lesson draft, then the shared pipeline decides whether the candidate can be verified. Gamma is review-only and is rejected here with HTTP 403.",
    submitLabel: "Solve and verify",
  },
  mode3: {
    title: "Mode 3 - Runbook Verify",
    endpoint: "POST /api/v1/modes/runbook-verify",
    description:
      "Gamma performs an adversarial advisory review of a candidate lesson against a curated runbook reference (zero tool actions), then the verifier evaluates the candidate with the runbook. Gamma's review never assigns lifecycle status; only collective memory applies verifier outcomes.",
    submitLabel: "Review runbook and verify",
  },
};

const MODE1_TEXT_PRESETS: Record<string, string> = {
  plain: "We added an index on orders(customer_id) and p95 latency dropped from 820ms to 95ms on PostgreSQL 15.4.",
  json_lesson: "",
  json_trace: "",
  ambiguous: "We think the database felt slower after lunch, maybe something about indexes could help.",
};

function initialPayload(mode: ModeKey): string {
  const value =
    mode === "mode1" ? defaultMode1Request : mode === "mode2" ? defaultMode2Request : defaultMode3Request;
  return JSON.stringify(value, null, 2);
}

export function ModeWorkbench({ mode }: { mode: ModeKey }) {
  const meta = MODE_META[mode];
  const [payloadText, setPayloadText] = useState<string>(() => initialPayload(mode));
  const [result, setResult] = useState<ModeResult | null>(null);
  const [error, setError] = useState<ApiError | Error | null>(null);
  const [loading, setLoading] = useState(false);
  const [editorError, setEditorError] = useState<string | null>(null);
  const [freshKeyEachSubmit, setFreshKeyEachSubmit] = useState(true);

  const parsed = useMemo(() => {
    try {
      const value = JSON.parse(payloadText) as Record<string, unknown>;
      return { value, error: null as string | null };
    } catch (err) {
      return { value: null, error: err instanceof Error ? err.message : "Invalid JSON" };
    }
  }, [payloadText]);

  const currentPayload = parsed.value;
  const taskLike = currentPayload
    ? mode === "mode1"
      ? (currentPayload.task_context as Record<string, unknown> | undefined)
      : (currentPayload.task as Record<string, unknown> | undefined)
    : undefined;
  const currentScenario =
    ((taskLike?.task_metadata as Record<string, unknown> | undefined)?.fake_scenario as string | undefined) ?? "";

  function mutatePayload(mutator: (payload: Record<string, unknown>) => void) {
    try {
      const draft = JSON.parse(payloadText) as Record<string, unknown>;
      mutator(draft);
      setPayloadText(JSON.stringify(draft, null, 2));
      setEditorError(null);
    } catch {
      setEditorError("Fix the JSON syntax in the payload editor before using the quick controls.");
    }
  }

  function setScenario(scenario: string) {
    mutatePayload((payload) => {
      const key = mode === "mode1" ? "task_context" : "task";
      const task = payload[key] as Record<string, unknown>;
      const metadata = (task.task_metadata as Record<string, unknown> | undefined) ?? {};
      metadata.fake_scenario = scenario;
      task.task_metadata = metadata;
    });
  }

  function setAgent(agentId: string) {
    mutatePayload((payload) => {
      payload.agent_id = agentId;
    });
  }

  function setMode1Input(kind: "lesson_draft" | "lesson_text" | "external_trace") {
    mutatePayload((payload) => {
      const base = clonePayload(defaultMode1Request) as Record<string, unknown>;
      payload.lesson_draft = null;
      payload.lesson_text = null;
      payload.external_trace = null;
      if (kind === "lesson_draft") {
        payload.lesson_draft = base.lesson_draft;
      } else if (kind === "lesson_text") {
        payload.lesson_text = MODE1_TEXT_PRESETS.plain;
      } else {
        payload.external_trace = {
          trace_id: "trace_ext_demo_001",
          source_kind: "CONVERSATION",
          content: "We discussed adding an index on orders(customer_id) and the p95 latency dropped sharply.",
        };
      }
    });
  }

  function setMode1TextPreset(preset: string) {
    mutatePayload((payload) => {
      const base = clonePayload(defaultMode1Request) as Record<string, unknown>;
      if (preset === "json_lesson") {
        payload.lesson_text = JSON.stringify(base.lesson_draft);
      } else if (preset === "json_trace") {
        const draft = base.lesson_draft as Record<string, unknown>;
        payload.lesson_text = JSON.stringify({
          diagnosis: "Sequential scan on orders for customer_id lookups across the analytics query.",
          proposed_action: draft.action,
          observed_result: "p95 latency 820ms -> 95ms after creating the index on orders(customer_id).",
        });
      } else {
        payload.lesson_text = MODE1_TEXT_PRESETS[preset];
      }
    });
  }

  async function handleSubmit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    setEditorError(null);
    let payload: Record<string, unknown>;
    try {
      payload = JSON.parse(payloadText) as Record<string, unknown>;
    } catch (err) {
      setEditorError(err instanceof Error ? `Invalid JSON: ${err.message}` : "Invalid JSON payload.");
      return;
    }
    if (freshKeyEachSubmit) {
      // Re-submitting the same request after a successful publication would
      // otherwise hit the existing verified lesson under the same idempotency key.
      payload = { ...payload, idempotency_key: `idem_ui_${Date.now().toString(36)}_${Math.random().toString(36).slice(2, 8)}` };
      setPayloadText(JSON.stringify(payload, null, 2));
    }
    setLoading(true);
    try {
      const next =
        mode === "mode1"
          ? await api.runMode1(payload)
          : mode === "mode2"
            ? await api.runMode2(payload)
            : await api.runMode3(payload);
      setResult(next);
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err : new Error("Unknown request failure."));
    } finally {
      setLoading(false);
    }
  }

  const mode1Kind = currentPayload
    ? currentPayload.lesson_draft
      ? "lesson_draft"
      : currentPayload.lesson_text
        ? "lesson_text"
        : "external_trace"
    : "lesson_draft";
  const currentAgent = currentPayload ? String(currentPayload.agent_id ?? "") : "";

  return (
    <div className="workbench">
      <div className="page-heading">
        <div>
          <div className="eyebrow">{meta.endpoint}</div>
          <h2>{meta.title}</h2>
          <p className="muted">{meta.description}</p>
        </div>
      </div>

      <SimulationNotice
        simulated
        compact
        notes={["Default development/test configuration uses FakeProvider plus fake Member 2 and Member 3 adapters. Production refuses FAKE verification reports (fail-closed)."]}
      />

      <form className="card form-card" onSubmit={handleSubmit}>
        <div className="controls-row">
          {mode === "mode1" ? (
            <>
              <label>
                Input kind
                <select
                  value={mode1Kind}
                  onChange={(event) => setMode1Input(event.target.value as "lesson_draft" | "lesson_text" | "external_trace")}
                >
                  <option value="lesson_draft">lesson_draft (structured JSON)</option>
                  <option value="lesson_text">lesson_text (untrusted text or JSON string)</option>
                  <option value="external_trace">external_trace (untrusted conversation/log)</option>
                </select>
              </label>
              {mode1Kind === "lesson_text" ? (
                <label>
                  Text preset
                  <select defaultValue="" onChange={(event) => event.target.value && setMode1TextPreset(event.target.value)}>
                    <option value="" disabled>
                      Choose preset...
                    </option>
                    <option value="plain">Plain prose lesson</option>
                    <option value="json_lesson">JSON LessonDraft</option>
                    <option value="json_trace">JSON external trace payload</option>
                    <option value="ambiguous">Ambiguous prose (extraction abstains)</option>
                  </select>
                </label>
              ) : null}
            </>
          ) : null}

          {mode === "mode2" ? (
            <label>
              Agent
              <select value={currentAgent} onChange={(event) => setAgent(event.target.value)}>
                <option value="agent_alpha">agent_alpha (Alpha - Diagnostics)</option>
                <option value="agent_beta">agent_beta (Beta - Optimization)</option>
                <option value="agent_gamma">agent_gamma (Gamma - review-only, Mode 2 returns 403)</option>
              </select>
            </label>
          ) : null}

          <label>
            Fake scenario
            <select value={currentScenario} onChange={(event) => setScenario(event.target.value)}>
              {!currentScenario ? <option value="">(unchanged)</option> : null}
              {FAKE_SCENARIOS.map((scenario) => (
                <option key={scenario} value={scenario}>
                  {scenario}
                </option>
              ))}
              {currentScenario && !(FAKE_SCENARIOS as readonly string[]).includes(currentScenario) ? (
                <option value={currentScenario}>{currentScenario}</option>
              ) : null}
            </select>
          </label>

          <label className="grow">
            Idempotency key
            <input
              type="text"
              value={currentPayload ? String(currentPayload.idempotency_key ?? "") : ""}
              onChange={(event) =>
                mutatePayload((payload) => {
                  payload.idempotency_key = event.target.value;
                })
              }
              placeholder="idem_mode_001"
            />
          </label>
        </div>

        {mode1Kind === "lesson_text" && mode === "mode1" ? (
          <label className="stacked">
            Untrusted lesson text
            <textarea
              rows={3}
              value={currentPayload ? String(currentPayload.lesson_text ?? "") : ""}
              onChange={(event) =>
                mutatePayload((payload) => {
                  payload.lesson_text = event.target.value;
                })
              }
            />
          </label>
        ) : null}

        <label className="stacked">
          Request JSON (editable)
          <textarea
            className="json-editor"
            spellCheck={false}
            rows={18}
            value={payloadText}
            onChange={(event) => setPayloadText(event.target.value)}
          />
        </label>
        <label className="checkbox-row">
          <input
            type="checkbox"
            checked={freshKeyEachSubmit}
            onChange={(event) => setFreshKeyEachSubmit(event.target.checked)}
          />
          Generate a fresh idempotency key on each submit (avoids re-publishing an already verified lesson in the
          same running backend)
        </label>
        {parsed.error || editorError ? (
          <div className="banner banner-warning banner-compact">
            JSON editor: {editorError ?? parsed.error}. The submit button will not send invalid JSON.
          </div>
        ) : null}

        <div className="button-row">
          <button type="submit" className="btn btn-primary" disabled={loading || !!parsed.error}>
            {loading ? "Running..." : meta.submitLabel}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => {
              setPayloadText(initialPayload(mode));
              setEditorError(null);
              setResult(null);
              setError(null);
            }}
          >
            Reset demo payload
          </button>
        </div>
        {mode === "mode1" ? (
          <p className="muted small">
            Note: lesson_draft, lesson_text and external_trace are mutually exclusive. Structural request errors (for
            example providing two inputs, or a non-curated runbook source) return HTTP 422 validation envelopes; pipeline
            outcomes such as extraction errors or rejected actions return HTTP 200 ModeResults with status FAILED.
          </p>
        ) : null}
      </form>

      <ErrorBanner error={error} title="Mode request rejected" />

      {result ? (
        <>
          <div className="result-anchor">
            <ResultView result={result} />
          </div>
          <JsonBlock value={result} summary="Raw HTTP response JSON (ModeResult)" />
        </>
      ) : (
        <div className="empty-state">
          <p>Submit a payload to inspect the ModeResult, lifecycle authority, claims, agent run and state timeline.</p>
        </div>
      )}
    </div>
  );
}
