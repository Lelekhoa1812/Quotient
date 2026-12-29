import assert from "node:assert/strict";
import test from "node:test";
import { jsonContent, safeToMutate, trustedOrigin } from "@/lib/guard";

test("only this portal's own loopback origin may change settings", () => {
  assert.equal(trustedOrigin(null, "127.0.0.1:3000"), true);
  assert.equal(trustedOrigin("http://127.0.0.1:3000", "127.0.0.1:3000"), true);
  assert.equal(trustedOrigin("http://localhost:3000", "localhost:3000"), true);
  assert.equal(trustedOrigin("http://evil.example", "127.0.0.1:3000"), false);
  assert.equal(trustedOrigin("null", "127.0.0.1:3000"), false);
  assert.equal(trustedOrigin("http://127.0.0.1:9999", "127.0.0.1:3000"), false);
  assert.equal(trustedOrigin("http://evil.example:3000", "evil.example:3000"), false);
  assert.equal(trustedOrigin("http://alb.example", "alb.example", true), true);
  assert.equal(trustedOrigin("http://evil.example", "alb.example", true), false);
});

test("a cross-site simple request (text/plain, foreign origin) is refused; the page's own JSON post passes", () => {
  const attack = new Headers({ host: "127.0.0.1:3000", origin: "http://evil.example", "content-type": "text/plain" });
  assert.equal(safeToMutate(attack), false);
  const noPreflightJsonFromEvil = new Headers({ host: "127.0.0.1:3000", origin: "http://evil.example", "content-type": "application/json" });
  assert.equal(safeToMutate(noPreflightJsonFromEvil), false);
  const own = new Headers({ host: "127.0.0.1:3000", origin: "http://127.0.0.1:3000", "content-type": "application/json; charset=utf-8" });
  assert.equal(safeToMutate(own), true);
  assert.equal(safeToMutate(new Headers({ host: "127.0.0.1:3000", "content-type": "text/plain" })), false);
  assert.equal(jsonContent("Application/JSON"), true);
});

test("only the settings the worker reads are writable", async () => {
  const { SETTINGS, isEditableKey } = await import("@/lib/settings");
  assert.deepEqual(SETTINGS.filter((field) => field.editable).map((field) => field.key).sort(), ["ELEVENLABS_API_KEY_1", "FISH_AUDIO_API_KEY_1", "GROQ_API_KEY_1", "JEV_TYPESAFE_API_KEY", "NVIDIA_NIM_API_KEY_1", "OPEN_ROUTER_API_KEY_1"]);
  assert.equal(SETTINGS.find((field) => field.key === "NVIDIA_NIM_API_KEY_1")?.label, "NVIDIA NIM key");
  assert.equal(isEditableKey("AWS_BEDROCK_LLM"), false);
  assert.equal(isEditableKey("AWS_BEDROCK_API_KEY"), false);
  assert.equal(isEditableKey("NVIDIA_NIM_API_KEY_1"), true);
  assert.equal(isEditableKey("PATH"), false);
});

test("settings catalog does not keep Sonic, Pegasus, or Claude release pins", async () => {
  const { SETTINGS } = await import("@/lib/settings");
  assert.equal(SETTINGS.some((field) => field.key.startsWith("AWS_BEDROCK_")), false);
  assert.equal(SETTINGS.some((field) => field.group === "Models"), false);
});
