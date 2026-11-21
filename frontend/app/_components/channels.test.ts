// Run with `npm test` (Node's built-in runner; Node strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import { isGroupCall } from "./channels.ts";

test("a WhatsApp call reported as a group call gets the Group tag", () => {
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: true }), true);
});

test("no Group tag unless the backend says true", () => {
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: false }), false);
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: null }), false); // older app
  assert.equal(isGroupCall({ channel: "whatsapp" }), false); // older backend
  assert.equal(isGroupCall({ channel: "phone", is_group: true }), false);
  assert.equal(isGroupCall({ is_group: true }), false); // no channel = phone
});
