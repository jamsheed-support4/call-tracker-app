// Run with `npm test` (Node's built-in runner; Node strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import { apiErrorMessage } from "../../../lib/api.ts";
import {
  EMPLOYEE_CODE_MAX_LENGTH,
  EMPLOYEE_CODE_PATTERN,
  toEmployeeCodeInput,
} from "./employeeCode.ts";

// ---------- apiErrorMessage: what the agents page shows when a request fails ----------

test("a plain detail string is shown as is", () => {
  const body = { detail: "This employee code is already assigned to another agent" };
  assert.equal(apiErrorMessage(body, "Failed"), body.detail);
});

test("a FastAPI 422 shows the validation messages, without pydantic's prefix", () => {
  const body = {
    detail: [
      {
        type: "value_error",
        loc: ["body", "employee_code"],
        msg: "Value error, Employee code may only contain letters, numbers, dots, underscores and hyphens",
      },
    ],
  };
  assert.equal(
    apiErrorMessage(body, "Failed"),
    "Employee code may only contain letters, numbers, dots, underscores and hyphens"
  );
});

test("several 422 messages are joined, duplicates once", () => {
  const body = { detail: [{ msg: "Field required" }, { msg: "Value error, Too long" }, { msg: "Field required" }] };
  assert.equal(apiErrorMessage(body, "Failed"), "Field required; Too long");
});

test("anything unexpected falls back, never [object Object]", () => {
  const odd: unknown[] = [
    undefined,
    null,
    "text",
    {},
    { detail: "" },
    { detail: "   " },
    { detail: [] },
    { detail: [{}] },
    { detail: [{ msg: { nested: true } }] },
    { detail: [null, 3, "x"] },
    { detail: { msg: "an object, not a list" } },
    { detail: 42 },
  ];
  for (const body of odd) {
    assert.equal(apiErrorMessage(body, "Failed to create agent"), "Failed to create agent");
  }
});

// ---------- the inputs' pattern, compiled the way browsers apply it ----------

function browserMatches(value: string): boolean {
  return new RegExp(`^(?:${EMPLOYEE_CODE_PATTERN})$`, "v").test(value);
}

test("the pattern compiles with the v flag browsers use", () => {
  assert.doesNotThrow(() => new RegExp(`^(?:${EMPLOYEE_CODE_PATTERN})$`, "v"));
});

test("the pattern accepts what the backend accepts", () => {
  for (const ok of ["OSK-ANG-0001", "A.B_C-9", "X".repeat(EMPLOYEE_CODE_MAX_LENGTH)]) {
    assert.equal(browserMatches(ok), true, ok);
  }
});

test("the pattern rejects spaces, other symbols and non-ASCII letters", () => {
  for (const bad of ["OSK ANG", "OSK/ANG", "OSK@1", "ÖSK-1", "OSK,1"]) {
    assert.equal(browserMatches(bad), false, bad);
  }
});

test("the maximum length matches the backend", () => {
  assert.equal(EMPLOYEE_CODE_MAX_LENGTH, 32);
});

// ---------- toEmployeeCodeInput: what the input shows while typing or pasting ----------

test("typing lowercase shows uppercase after every keystroke", () => {
  let shown = "";
  for (const key of "osk-ang-0001") shown = toEmployeeCodeInput(shown + key);
  assert.equal(shown, "OSK-ANG-0001");
});

test("pasted lowercase or mixed case becomes uppercase at once", () => {
  assert.equal(toEmployeeCodeInput("osk-ang-0001"), "OSK-ANG-0001");
  assert.equal(toEmployeeCodeInput("Osk.Ang_0001"), "OSK.ANG_0001");
});

test("uppercasing keeps the length of every allowed character (so the caret stays put)", () => {
  const all = "abcdefghijklmnopqrstuvwxyz0123456789._-";
  assert.equal(toEmployeeCodeInput(all).length, all.length);
});
