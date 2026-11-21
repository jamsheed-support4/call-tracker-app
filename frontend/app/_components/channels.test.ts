// Run with `npm test` (Node's built-in runner; Node strips the types).
import { test } from "node:test";
import assert from "node:assert/strict";
import { contactSubline, isGroupCall } from "./channels.ts";

test("a WhatsApp call reported as a group call is a group call", () => {
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: true }), true);
});

test("not a group call unless the backend says true", () => {
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: false }), false);
  assert.equal(isGroupCall({ channel: "whatsapp", is_group: null }), false); // older app
  assert.equal(isGroupCall({ channel: "whatsapp" }), false); // older backend
  assert.equal(isGroupCall({ channel: "phone", is_group: true }), false);
  assert.equal(isGroupCall({ is_group: true }), false); // no channel = phone
});

test("a group call without a number says Group call instead of No number", () => {
  assert.equal(contactSubline({ channel: "whatsapp", is_group: true, phone_number: null }), "group");
  assert.equal(contactSubline({ channel: "whatsapp", is_group: true, phone_number: "" }), "group");
});

test("a group call with a number still shows the number", () => {
  assert.equal(contactSubline({ channel: "whatsapp", is_group: true, phone_number: "+919800000000" }), "number");
});

test("other calls keep their number / No number / dash", () => {
  assert.equal(contactSubline({ channel: "whatsapp", is_group: false, phone_number: null }), "no_number");
  assert.equal(contactSubline({ channel: "whatsapp", is_group: null }), "no_number");
  assert.equal(contactSubline({ channel: "phone", phone_number: "+919800000000" }), "number");
  assert.equal(contactSubline({ channel: "phone", is_group: true, phone_number: null }), "dash");
  assert.equal(contactSubline({ phone_number: null }), "dash");
});
