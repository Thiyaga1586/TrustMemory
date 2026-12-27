// Unit tests for the Knowledge Explorer's pure helpers.
// Run (Node >= 22.6, built-in type stripping; no extra dependencies):
//   node --test tests/memory/format.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  actionFields,
  buildQuery,
  formatDays,
  formatScore,
  freshnessTone,
  lifecycleSteps,
  pageRange,
  parseSelection,
  percent,
  prependOlder,
  previousOffset,
  selectionHash,
  trustTone,
  versionRange,
} from "../../src/features/memory/format.ts";
import type { AuditEvent } from "../../src/features/memory/types.ts";

function event(seq: number, overrides: Partial<AuditEvent> = {}): AuditEvent {
  return {
    event_seq: seq,
    event_id: `evt_${seq}`,
    event_type: "LIFECYCLE_TRANSITION",
    entity_type: "LESSON_VERSION",
    entity_id: "lesson_a",
    lesson_id: "lesson_a",
    lesson_version: 1,
    from_status: "CANDIDATE",
    to_status: "VERIFIED",
    actor: "verifier_m3",
    reason: "report applied",
    details: {},
    correlation_id: null,
    occurred_at: "2026-12-01T10:00:00Z",
    ...overrides,
  };
}

test("buildQuery skips empty values and encodes the rest", () => {
  assert.equal(buildQuery({}), "");
  assert.equal(buildQuery({ q: "", version: null, x: undefined }), "");
  assert.equal(buildQuery({ q: "slow index & join", limit: 25, offset: 0 }), "?q=slow+index+%26+join&limit=25&offset=0");
  assert.equal(buildQuery({ flag: false }), "?flag=false");
});

test("pagination helpers", () => {
  assert.equal(pageRange(0, 25), "1–25");
  assert.equal(pageRange(50, 3), "51–53");
  assert.equal(pageRange(10, 0), "No results");
  assert.equal(previousOffset(25, 25), 0);
  assert.equal(previousOffset(10, 25), 0);
  assert.equal(previousOffset(75, 25), 50);
});

test("trust and freshness map to warning tones when weak", () => {
  assert.equal(trustTone("HIGH"), "success");
  assert.equal(trustTone("MEDIUM"), "info");
  assert.equal(trustTone("LOW"), "warning");
  assert.equal(trustTone("UNTRUSTED"), "danger");
  assert.equal(trustTone(undefined), "neutral");
  assert.equal(freshnessTone("FRESH"), "success");
  assert.equal(freshnessTone("AGING"), "warning");
  assert.equal(freshnessTone("STALE"), "danger");
});

test("number formatting is safe for missing values", () => {
  assert.equal(percent(0.734), "73%");
  assert.equal(percent(Number.NaN), "—");
  assert.equal(percent(null), "—");
  assert.equal(formatScore(3.14159), "3.14");
  assert.equal(formatScore(null), "—");
  assert.equal(formatDays(0.2), "less than a day");
  assert.equal(formatDays(1), "1 day");
  assert.equal(formatDays(12.6), "13 days");
});

test("versionRange describes open and closed ranges", () => {
  assert.equal(versionRange({ minimum_database_version: "15.0", maximum_database_version: "17.2" }), "15.0 – 17.2");
  assert.equal(versionRange({ minimum_database_version: "15.0" }), "≥ 15.0");
  assert.equal(versionRange({ maximum_database_version: "17.2", minimum_database_version: null }), "≤ 17.2");
  assert.equal(versionRange({}), "any version");
});

test("actionFields lists parameters without the action name", () => {
  assert.deepEqual(actionFields({ action_id: "create_index", table_id: "orders", column_ids: ["a", "b"], max: 3 }), [
    ["table_id", "orders"],
    ["column_ids", "a, b"],
    ["max", "3"],
  ]);
});

test("lifecycle events become timeline steps", () => {
  const [step] = lifecycleSteps([event(4, { correlation_id: "corr_1" })]);
  assert.equal(step.label, "v1: CANDIDATE → VERIFIED");
  assert.equal(step.detail, "by verifier_m3 · correlation corr_1");
  assert.equal(step.reason, "report applied");
  assert.equal(step.tone, "success");
  const [quarantined] = lifecycleSteps([event(5, { to_status: "QUARANTINED", reason: null, from_status: null })]);
  assert.equal(quarantined.tone, "danger");
  assert.equal(quarantined.label, "v1: — → QUARANTINED");
  assert.equal(quarantined.reason, undefined);
});

test("older audit pages are prepended without duplicates", () => {
  const merged = prependOlder([event(5), event(6)], [event(3), event(4), event(5)]);
  assert.deepEqual(
    merged.map((e) => e.event_seq),
    [3, 4, 5, 6],
  );
});

test("selection round-trips through the URL hash and rejects bad input", () => {
  assert.equal(selectionHash(null, null), "");
  assert.equal(selectionHash("lesson_a", null), "#lesson=lesson_a");
  assert.equal(selectionHash("lesson_a", 3), "#lesson=lesson_a&v=3");
  assert.deepEqual(parseSelection("#lesson=lesson_a&v=3"), { lessonId: "lesson_a", version: 3 });
  assert.deepEqual(parseSelection("#lesson=lesson_a&v=0"), { lessonId: "lesson_a", version: null });
  assert.deepEqual(parseSelection("#lesson=lesson_a&v=abc"), { lessonId: "lesson_a", version: null });
  assert.equal(parseSelection(""), null);
  assert.equal(parseSelection("#lesson=../../etc"), null);
  assert.equal(parseSelection("#lesson=%3Cscript%3E"), null);
});
