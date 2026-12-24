// Unit tests for the Conflict Review page's pure helpers.
// Run (Node >= 22.6, built-in type stripping; no extra dependencies):
//   node --test tests/memory/conflictFormat.test.ts
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  NOTES_MAX,
  RESOLUTION_OPTIONS,
  actionLabel,
  allowedActions,
  conflictHash,
  conflictSides,
  conflictStatusTone,
  humanize,
  parseConflictSelection,
  parseEvidence,
  recordRows,
  severityTone,
  textRequirement,
  validateText,
} from "../../src/features/memory/conflicts/conflictFormat.ts";

test("actions follow the server's conflict transitions", () => {
  assert.deepEqual(allowedActions("OPEN", true), ["review", "resolve", "dismiss"]);
  assert.deepEqual(allowedActions("UNDER_REVIEW", true), ["resolve", "dismiss", "reopen"]);
  assert.deepEqual(allowedActions("RESOLVED", true), ["reopen"]);
  assert.deepEqual(allowedActions("DISMISSED", true), ["reopen"]);
  for (const status of ["OPEN", "UNDER_REVIEW", "RESOLVED", "DISMISSED"] as const) {
    assert.deepEqual(allowedActions(status, false), [], `no actions without the reviewer role (${status})`);
  }
  assert.equal(actionLabel("reopen", "UNDER_REVIEW"), "Return to open");
  assert.equal(actionLabel("reopen", "RESOLVED"), "Reopen");
  assert.equal(actionLabel("dismiss", "OPEN"), "Dismiss as false positive");
});

test("notes are required for resolve, dismiss and reopen, optional for review, and bounded", () => {
  assert.equal(textRequirement("resolve").required, true);
  assert.equal(textRequirement("dismiss").required, true);
  assert.equal(textRequirement("reopen").required, true);
  assert.equal(textRequirement("review").required, false);
  assert.match(validateText("   ", true) ?? "", /enter a note/);
  assert.equal(validateText("", false), null);
  assert.equal(validateText("Primary has live evidence.", true), null);
  assert.equal(validateText("x".repeat(NOTES_MAX), true), null);
  assert.match(validateText("x".repeat(NOTES_MAX + 1), true) ?? "", /at most 2000/);
  assert.equal(validateText(`  ${"x".repeat(NOTES_MAX)}  `, true), null); // trimmed like the server copy
});

test("resolve offers every resolution except FALSE_POSITIVE (that is dismiss)", () => {
  const values = RESOLUTION_OPTIONS.map((option) => option.value);
  assert.ok(!values.includes("FALSE_POSITIVE"));
  assert.deepEqual(values, [
    "KEEP_BOTH_SCOPED",
    "PREFER_PRIMARY",
    "PREFER_OTHER",
    "MERGE_INTO_NEW_VERSION",
    "QUARANTINE_BOTH",
    "DEPRECATE_PRIMARY",
  ]);
});

test("tones and labels", () => {
  assert.equal(severityTone("CRITICAL"), "danger");
  assert.equal(severityTone("HIGH"), "warning");
  assert.equal(severityTone("MEDIUM"), "info");
  assert.equal(severityTone("LOW"), "neutral");
  assert.equal(conflictStatusTone("OPEN"), "warning");
  assert.equal(conflictStatusTone("RESOLVED"), "success");
  assert.equal(humanize("CONTRADICTORY_CLAIMS"), "Contradictory claims");
  assert.equal(humanize(null), "—");
});

test("conflictSides lists the primary and, for pair conflicts, the other version", () => {
  const pair = conflictSides({ lesson_id: "a", lesson_version: 2, other_lesson_id: "b", other_lesson_version: 1 });
  assert.deepEqual(pair, [
    { role: "primary", lessonId: "a", version: 2 },
    { role: "other", lessonId: "b", version: 1 },
  ]);
  const single = conflictSides({ lesson_id: "a", lesson_version: 1, other_lesson_id: null, other_lesson_version: null });
  assert.equal(single.length, 1);
});

test("parseEvidence reads every detector's evidence shape", () => {
  const claims = parseEvidence({
    lessons: [{ lesson_id: "a", version: 1, lifecycle_status: "VERIFIED" }],
    scope: { fault_type: "SLOW_QUERY", minimum_database_version: null },
    claim_pairs: [
      {
        claim_id: "c1",
        other_claim_id: "c9",
        claim_type: "PERFORMANCE",
        criticality: ["CRITICAL", "IMPORTANT"],
        opposing_axes: ["direction"],
        subject_similarity: 0.71,
        statement: "reduces latency",
        other_statement: "increases latency",
      },
    ],
  });
  assert.equal(claims.claimPairs.length, 1);
  assert.deepEqual(claims.claimPairs[0].axes, ["direction"]);
  assert.equal(claims.claimPairs[0].otherClaimId, "c9");
  assert.deepEqual(recordRows(claims.scope), [["Fault type", "SLOW_QUERY"]]); // nulls left out
  assert.deepEqual(claims.other, {});

  const actions = parseEvidence({
    action: { action_id: "create_index", column_ids: ["customer_id"], query_template_id: null },
    effect_pairs: [{ effect: "latency decreases", other_effect: "latency increases", opposing_axes: ["direction"], subject_similarity: 0.5 }],
  });
  assert.equal(actions.effectPairs[0].otherEffect, "latency increases");
  assert.deepEqual(recordRows(actions.action), [
    ["Action id", "create_index"],
    ["Column ids", "customer_id"],
  ]);

  assert.equal(parseEvidence({ content_similarity: 0.93 }).contentSimilarity, 0.93);
  const verification = parseEvidence({
    verified_lesson: { lesson_id: "a", version: 1 },
    contradicted_lesson: { lesson_id: "b", contradicted_claim_ids: ["c1", "c2"] },
  });
  assert.deepEqual(recordRows(verification.contradictedLesson), [
    ["Lesson id", "b"],
    ["Contradicted claim ids", "c1, c2"],
  ]);
  const outcomes = parseEvidence({
    outcome_counts: { FAILURE: 3, SUCCESS: 1, junk: "x" },
    failure_feedback_ids: ["fb1", "fb2", "fb3"],
  });
  assert.deepEqual(outcomes.outcomeCounts, { FAILURE: 3, SUCCESS: 1 });
  assert.deepEqual(outcomes.failureFeedbackIds, ["fb1", "fb2", "fb3"]);
});

test("parseEvidence never throws on malformed or unknown evidence", () => {
  for (const bad of [null, undefined, 42, "text", [], { claim_pairs: "nope", effect_pairs: [null, 3], action: [] }]) {
    const parsed = parseEvidence(bad);
    assert.deepEqual(parsed.claimPairs, []);
    assert.deepEqual(parsed.effectPairs, []);
    assert.equal(parsed.action, null);
  }
  const unknown = parseEvidence({ new_detector_field: { x: 1 }, claim_pairs: [{ claim_id: 5 }] });
  assert.deepEqual(unknown.other, { new_detector_field: { x: 1 } });
  assert.equal(unknown.claimPairs[0].claimId, "5");
  assert.equal(unknown.claimPairs[0].similarity, null);
});

test("conflict selection round-trips through the URL hash", () => {
  assert.equal(conflictHash(null), "");
  assert.equal(conflictHash("conflict_abc"), "#conflict=conflict_abc");
  assert.equal(parseConflictSelection("#conflict=conflict_abc"), "conflict_abc");
  assert.equal(parseConflictSelection(""), null);
  assert.equal(parseConflictSelection("#conflict=%3Cimg%3E"), null);
  assert.equal(parseConflictSelection("#conflict=../x"), null);
});
