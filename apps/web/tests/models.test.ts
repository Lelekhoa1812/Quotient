import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import {
  MODELS_STORAGE_KEY,
  effectiveProvider,
  knownOverrides,
  loadPreference,
  nimChoice,
  normalisePreference,
  meetingProviderBadge,
  meetingSpeechBadge,
  parseModelOptions,
  parsePreference,
  providerModels,
  savePreference,
  shownPins,
  speedLabel,
  submitModelArgs,
  type ModelOptions,
} from "@/lib/models";

const SERVER = {
  default: "nim",
  default_speech: "fish",
  providers: [
    { id: "bedrock", label: "AWS Bedrock", available: false, models: { slm: "bedrock-small", llm: "bedrock-large" } },
    { id: "nim", label: "NVIDIA NIM", available: true, models: { slm: "nim-fast", llm: "nim-deep" } },
  ],
  speech: [
    { id: "sonic", label: "Amazon Sonic", available: false },
    { id: "fish", label: "Fish Audio", available: true },
    { id: "elevenlabs", label: "ElevenLabs", available: true },
  ],
  nim_models: [
    { id: "nim-fast", label: "Fast model", context: 128000, max_output: "8K", speed: "fast", notes: "Quick checks." },
    { id: "nim-deep", label: "Deep model", context: "256K", max_output: 16384, speed: "slow", notes: "Slower reasoning." },
    { id: "nim-odd", label: "", context: null, speed: "sideways", notes: 4 },
    { label: "No id" },
  ],
  roles: { slm: "Fast passes for easy tasks.", llm: "Long reasoning for complex tasks." },
};

function options(overrides: Partial<ModelOptions> = {}): ModelOptions {
  const parsed = parseModelOptions({ structuredContent: SERVER });
  assert.ok(parsed, "the sample server answer must parse");
  return { ...parsed, ...overrides };
}

test("model_options reads providers, NIM models and role text, and drops what it cannot use", () => {
  const parsed = options();
  assert.equal(parsed.default, "nim");
  assert.deepEqual(parsed.providers.map((item) => [item.id, item.available]), [["bedrock", false], ["nim", true]]);
  assert.deepEqual(providerModels(parsed, "nim"), { slm: "nim-fast", llm: "nim-deep" });
  // Entries without an id are dropped; a missing label falls back to the id; odd speed and notes become safe values.
  assert.deepEqual(parsed.nimModels.map((model) => model.id), ["nim-fast", "nim-deep", "nim-odd"]);
  assert.equal(parsed.nimModels[0].context, "128000");
  assert.equal(parsed.nimModels[1].maxOutput, "16384");
  assert.equal(parsed.nimModels[2].label, "nim-odd");
  assert.equal(parsed.nimModels[2].speed, null);
  assert.equal(parsed.nimModels[2].notes, "");
  assert.equal(parsed.roles.slm, "Fast passes for easy tasks.");
});

test("model_options with no usable provider, or a plain error, reads as unknown", () => {
  assert.equal(parseModelOptions({ providers: [] }), null);
  assert.equal(parseModelOptions({ providers: [{ id: "openai", available: true }] }), null);
  assert.equal(parseModelOptions({ error: "down" }), null);
  assert.equal(parseModelOptions(null), null);
  const withoutDefault = parseModelOptions({ providers: SERVER.providers });
  assert.equal(withoutDefault?.default, "nim");
});

test("a saved preference is read only when its provider is known", () => {
  assert.equal(normalisePreference({ provider: "azure" }), null);
  assert.equal(normalisePreference(null), null);
  assert.equal(normalisePreference("nim"), null);
  assert.deepEqual(normalisePreference({ provider: "nim", overrides: { slm: "nim-fast", llm: 7 } }), {
    provider: "nim",
    speech: "fish",
    overrides: { slm: "nim-fast" },
  });
  // Overrides survive a switch to Bedrock, so switching back restores the picks.
  assert.deepEqual(normalisePreference({ provider: "bedrock", overrides: { llm: "nim-deep" } }), {
    provider: "bedrock",
    speech: "fish",
    overrides: { llm: "nim-deep" },
  });
});

test("stored text that is not the saved shape counts as nothing saved", () => {
  assert.equal(parsePreference(null), null);
  assert.equal(parsePreference(""), null);
  assert.equal(parsePreference("{not json"), null);
  assert.equal(parsePreference("[]"), null);
  assert.deepEqual(parsePreference(JSON.stringify({ provider: "nim", overrides: {} })), { provider: "nim", speech: "fish", overrides: {} });
});

test("overrides keep only the NIM model ids the server offers", () => {
  const parsed = options();
  assert.deepEqual(knownOverrides({ slm: "nim-fast", llm: "made-up" }, parsed), { slm: "nim-fast" });
  assert.deepEqual(knownOverrides({ slm: "nim-odd" }, parsed), { slm: "nim-odd" });
  assert.deepEqual(knownOverrides({}, parsed), {});
});

test("a NIM role shows the person's pick, or the provider default when the pick is no longer offered", () => {
  const parsed = options();
  assert.equal(nimChoice(null, parsed, "slm"), "nim-fast");
  assert.equal(nimChoice({ provider: "nim", speech: "fish", overrides: { llm: "nim-deep" } }, parsed, "llm"), "nim-deep");
  assert.equal(nimChoice({ provider: "nim", speech: "fish", overrides: { llm: "retired" } }, parsed, "llm"), "nim-deep");
});

test("with nothing saved, the server default family is used", () => {
  const parsed = options();
  assert.equal(effectiveProvider(null, parsed), "nim");
  assert.deepEqual(submitModelArgs(null, parsed), { model_provider: "nim", speech_provider: "fish" });
  const groqDefault = options({ default: "groq", providers: [
    { id: "nim", label: "NVIDIA NIM", available: true, models: { slm: "nim-fast", llm: "nim-deep" } },
    { id: "groq", label: "Groq", available: true, models: { slm: "groq-fast", llm: "groq-deep" } },
  ] });
  assert.equal(effectiveProvider(null, groqDefault), "groq");
  assert.deepEqual(submitModelArgs(null, groqDefault), { model_provider: "groq", speech_provider: "fish" });
});

test("with no server answer and nothing saved, nothing is sent and the server decides", () => {
  assert.equal(submitModelArgs(null, null), null);
  assert.deepEqual(submitModelArgs({ provider: "nim", speech: "fish", overrides: { slm: "nim-fast" } }, null), {
    model_provider: "nim",
    speech_provider: "fish",
    model_overrides: { slm: "nim-fast" },
  });
});

test("a saved NIM choice is sent with its overrides; unknown ids are not", () => {
  const parsed = options();
  assert.deepEqual(
    submitModelArgs({ provider: "nim", speech: "fish", overrides: { slm: "nim-fast", llm: "made-up" } }, parsed),
    { model_provider: "nim", speech_provider: "fish", model_overrides: { slm: "nim-fast" } },
  );
  assert.deepEqual(submitModelArgs({ provider: "nim", speech: "fish", overrides: {} }, parsed), { model_provider: "nim", speech_provider: "fish" });
});

test("a saved Bedrock choice falls back to the server default when Bedrock is not offered", () => {
  assert.deepEqual(submitModelArgs({ provider: "bedrock", speech: "sonic", overrides: { slm: "nim-fast" } }, options()), { model_provider: "nim", speech_provider: "fish" });
});

test("a saved NIM choice stays on NIM when NIM is set up", () => {
  const parsed = options({
    providers: [
      { id: "bedrock", label: "AWS Bedrock", available: false, models: { slm: "bedrock-small", llm: "bedrock-large" } },
      { id: "nim", label: "NVIDIA NIM", available: true, models: { slm: "nim-fast", llm: "nim-deep" } },
    ],
  });
  assert.equal(effectiveProvider({ provider: "nim", speech: "fish", overrides: { slm: "nim-fast" } }, parsed), "nim");
  assert.deepEqual(submitModelArgs({ provider: "nim", speech: "fish", overrides: { slm: "nim-fast" } }, parsed), {
    model_provider: "nim",
    speech_provider: "fish",
    model_overrides: { slm: "nim-fast" },
  });
});

test("storage round trip, and a blocked store leaves the page working", () => {
  const cells = new Map<string, string>();
  const store = {
    getItem: (key: string) => cells.get(key) ?? null,
    setItem: (key: string, value: string) => void cells.set(key, value),
  };
  assert.equal(savePreference({ provider: "nim", speech: "elevenlabs", overrides: { llm: "nim-deep" } }, store), true);
  assert.equal(cells.get(MODELS_STORAGE_KEY), JSON.stringify({ provider: "nim", speech: "elevenlabs", overrides: { llm: "nim-deep" } }));
  assert.deepEqual(loadPreference(store), { provider: "nim", speech: "elevenlabs", overrides: { llm: "nim-deep" } });

  const refusing = {
    getItem: () => {
      throw new Error("blocked");
    },
    setItem: () => {
      throw new Error("quota");
    },
  };
  assert.equal(loadPreference(refusing), null);
  assert.equal(savePreference({ provider: "nim", speech: "fish", overrides: {} }, refusing), false);
  assert.equal(loadPreference(null), null);
  assert.equal(savePreference({ provider: "nim", speech: "fish", overrides: {} }, null), false);
});

test("speed badges read Fast and Slow", () => {
  assert.equal(speedLabel("fast"), "Fast");
  assert.equal(speedLabel("slow"), "Slow");
});

test("a recorded free analysis family is named on the meetings list and the meeting page", () => {
  // Bugs vs Fixes
  // Bug: The meetings list can name only NIM, so a Groq or OpenRouter meeting stays unlabelled while the meeting page names that family.
  // Fix: Require one badge helper to name NIM, Groq, and OpenRouter, and to leave Bedrock and a missing provider unlabelled.
  assert.deepEqual(meetingProviderBadge("nim"), { label: "NIM", title: "Analysed with NVIDIA NIM" });
  assert.deepEqual(meetingProviderBadge("groq"), { label: "Groq", title: "Analysed with Groq" });
  assert.deepEqual(meetingProviderBadge("openrouter"), { label: "OpenRouter", title: "Analysed with OpenRouter" });
  assert.equal(meetingProviderBadge("bedrock"), null);
  assert.equal(meetingProviderBadge(null), null);
  const home = readFileSync(new URL("../components/home.tsx", import.meta.url), "utf8");
  const workspace = readFileSync(new URL("../components/meeting/workspace.tsx", import.meta.url), "utf8");
  assert.match(home, /meetingProviderBadge/);
  assert.match(workspace, /meetingProviderBadge/);
  assert.doesNotMatch(home, /providers\[row\.meetingId\] === "nim"/);
});

test("a recorded free speech family is named on the meetings list and the meeting page", () => {
  // Bugs vs Fixes
  // Bug: A recording stores Fish or ElevenLabs, but the list and meeting page never name that transcription family.
  // Fix: Require one badge helper to name Fish and ElevenLabs, and to leave Sonic and a missing provider unlabelled.
  assert.deepEqual(meetingSpeechBadge("fish"), { label: "Fish", title: "Transcribed with Fish Audio" });
  assert.deepEqual(meetingSpeechBadge("elevenlabs"), { label: "ElevenLabs", title: "Transcribed with ElevenLabs" });
  assert.equal(meetingSpeechBadge("sonic"), null);
  assert.equal(meetingSpeechBadge(null), null);
  const home = readFileSync(new URL("../components/home.tsx", import.meta.url), "utf8");
  const workspace = readFileSync(new URL("../components/meeting/workspace.tsx", import.meta.url), "utf8");
  assert.match(home, /meetingSpeechBadge/);
  assert.match(workspace, /meetingSpeechBadge/);
});

test("settings pins name Fish and NIM while those families are selected", () => {
  const pins = shownPins("nim", "fish", {
    slm: "nvidia/nemotron-3.5-super-vl-120b-a12b",
    llm: "nvidia/nemotron-3.5-super-vl-120b-a12b",
  });
  const text = pins.map((pin) => `${pin.label} ${pin.value}`).join("\n");
  assert.equal(pins.find((pin) => pin.key === "speech")?.value, "transcribe-2-pro");
  assert.equal(pins.find((pin) => pin.key === "picture")?.value, "nvidia/nemotron-3.5-super-vl-120b-a12b");
  assert.equal(pins.find((pin) => pin.key === "llm")?.value, "nvidia/nemotron-3.5-super-vl-120b-a12b");
  assert.equal(pins.find((pin) => pin.key === "slm")?.value, "nvidia/nemotron-3.5-super-vl-120b-a12b");
  assert.doesNotMatch(text, /sonic|pegasus|claude|nova|haiku/i);
});
