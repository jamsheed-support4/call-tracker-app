// Run with `npm test` (Node's built-in runner; Node strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import { formatCallDuration, isUnanswered, unansweredLine } from "./format.ts";

test("isUnanswered follows the backend's outcome when it is sent", () => {
  assert.equal(isUnanswered({ direction: "outgoing", duration_sec: 0, outcome: "unanswered" }), true);
  assert.equal(isUnanswered({ direction: "outgoing", duration_sec: 30, outcome: "outgoing" }), false);
  assert.equal(isUnanswered({ direction: "incoming", duration_sec: 0, outcome: "incoming" }), false);
});

test("isUnanswered falls back to outgoing with 0 s for an older backend", () => {
  assert.equal(isUnanswered({ direction: "outgoing", duration_sec: 0 }), true);
  assert.equal(isUnanswered({ direction: " Outgoing ", duration_sec: 0 }), true);
  assert.equal(isUnanswered({ direction: "outgoing", duration_sec: 1 }), false);
  assert.equal(isUnanswered({ direction: "missed", duration_sec: 0 }), false);
  assert.equal(isUnanswered({ direction: "unknown", duration_sec: 0 }), false);
});

test("an unanswered call's duration is a dash", () => {
  assert.equal(formatCallDuration({ direction: "outgoing", duration_sec: 0, outcome: "unanswered" }), "—");
  assert.equal(formatCallDuration({ direction: "outgoing", duration_sec: 125, outcome: "outgoing" }), "2:05");
  assert.equal(formatCallDuration({ direction: "missed", duration_sec: 16, outcome: "missed" }), "—");
});

test("unansweredLine", () => {
  assert.equal(unansweredLine(undefined), undefined);
  assert.equal(unansweredLine(0), "0 unanswered");
  assert.equal(unansweredLine(1234), "1,234 unanswered");
});
