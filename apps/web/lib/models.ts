/**
 * Motivation vs Logic
 * Motivation: The person chooses which model family runs the text analysis and which service
 * transcribes a recording. The choice has to survive a reload, must never name a model the server
 * does not offer, and is fixed for each meeting when it is started.
 * Logic: Parse the model_options result and the saved preference defensively. Normalising drops an
 * unknown provider and unknown model ids. Storage access is wrapped, so a blocked store leaves the
 * page working on the server's default.
 */

import { unwrapTool } from "@/lib/graph";
import { asArray, asFinite, asRecord, asString } from "@/lib/json";
import type { ModelProvider, SpeechProvider } from "@/lib/types";

export const MODELS_STORAGE_KEY = "quotient.models.v1";

export const MODEL_PROVIDERS: ModelProvider[] = ["bedrock", "nim", "groq", "openrouter"];
export const SPEECH_PROVIDERS: SpeechProvider[] = ["sonic", "fish", "elevenlabs"];

export type ModelPair = { slm: string; llm: string };

export type NimModel = {
  id: string;
  label: string;
  /** Context window as the server wrote it, for example "128K", or "" when unknown. */
  context: string;
  maxOutput: string;
  speed: "fast" | "slow" | null;
  notes: string;
  provider: ModelProvider | "";
};

export type ProviderOption = {
  id: ModelProvider;
  label: string;
  available: boolean;
  models: ModelPair;
};

export type SpeechOption = {
  id: SpeechProvider;
  label: string;
  available: boolean;
};

export type ModelOptions = {
  default: ModelProvider;
  providers: ProviderOption[];
  nimModels: NimModel[];
  familyModels: NimModel[];
  speech: SpeechOption[];
  defaultSpeech: SpeechProvider;
  /** What each role is for, as helper text. */
  roles: ModelPair;
};

/** The saved choice. Overrides hold only the model ids the person picked. */
export type ModelPreference = { provider: ModelProvider; speech: SpeechProvider; overrides: Partial<ModelPair> };

/** The arguments added to submit_meeting. */
export type SubmitModelArgs = { model_provider: ModelProvider; model_overrides?: Partial<ModelPair>; speech_provider?: SpeechProvider };

const PROVIDER_LABEL: Record<ModelProvider, string> = {
  bedrock: "AWS Bedrock",
  nim: "NVIDIA NIM",
  groq: "Groq",
  openrouter: "OpenRouter",
};

const SPEECH_LABEL: Record<SpeechProvider, string> = {
  sonic: "Amazon Sonic",
  fish: "Fish Audio",
  elevenlabs: "ElevenLabs",
};

export function providerLabel(provider: ModelProvider): string {
  return PROVIDER_LABEL[provider];
}

// Bugs vs Fixes
// Bug: A meetings list that names only NIM leaves a Groq or OpenRouter meeting unlabelled while the meeting page names that family.
// Fix: Return one badge for each free recorded family, and leave Bedrock and a missing provider unlabelled.
const MEETING_PROVIDER_BADGE: Partial<Record<ModelProvider, { label: string; title: string }>> = {
  nim: { label: "NIM", title: "Analysed with NVIDIA NIM" },
  groq: { label: "Groq", title: "Analysed with Groq" },
  openrouter: { label: "OpenRouter", title: "Analysed with OpenRouter" },
};

/** Badge text for a stored meeting's recorded analysis family. */
export function meetingProviderBadge(provider: ModelProvider | null): { label: string; title: string } | null {
  if (!provider) return null;
  return MEETING_PROVIDER_BADGE[provider] ?? null;
}

// Bugs vs Fixes
// Bug: A recording stores Fish or ElevenLabs, but the list and meeting page never name that transcription family.
// Fix: Return one badge for each free recorded speech family, and leave Sonic and a missing provider unlabelled.
const MEETING_SPEECH_BADGE: Partial<Record<SpeechProvider, { label: string; title: string }>> = {
  fish: { label: "Fish", title: "Transcribed with Fish Audio" },
  elevenlabs: { label: "ElevenLabs", title: "Transcribed with ElevenLabs" },
};

/** Badge text for a stored recording's recorded transcription family. */
export function meetingSpeechBadge(provider: SpeechProvider | null): { label: string; title: string } | null {
  if (!provider) return null;
  return MEETING_SPEECH_BADGE[provider] ?? null;
}

export function speechLabel(provider: SpeechProvider): string {
  return SPEECH_LABEL[provider];
}

/** The speed badge text for a listed model. */
export function speedLabel(speed: "fast" | "slow"): string {
  return speed === "fast" ? "Fast" : "Slow";
}

export type ShownPin = { key: string; label: string; value: string };

const SPEECH_MODEL: Record<SpeechProvider, string> = {
  sonic: "",
  fish: "transcribe-2-pro",
  elevenlabs: "scribe_v2",
};

// Bugs vs Fixes
// Bug: Unused AWS environment fields can name Sonic, Pegasus, and Claude while NIM and Fish are selected.
// Fix: Name the transcription, frame, and reasoning models the selected free family actually runs.
export function shownPins(provider: ModelProvider, speech: SpeechProvider, models: ModelPair): ShownPin[] {
  const picture = provider === "openrouter"
    ? "nvidia/nemotron-3.5-super-vl:free"
    : "nvidia/nemotron-3.5-super-vl-120b-a12b";
  return [
    { key: "speech", label: "Transcription model", value: SPEECH_MODEL[speech] },
    { key: "picture", label: "Picture model", value: picture },
    { key: "slm", label: "Fast checking model", value: models.slm },
    { key: "llm", label: "Reasoning model", value: models.llm },
  ].filter((pin) => pin.value);
}

function parseProvider(value: unknown): ModelProvider | null {
  return value === "bedrock" || value === "nim" || value === "groq" || value === "openrouter" ? value : null;
}

function parseSpeech(value: unknown): SpeechProvider | null {
  return value === "sonic" || value === "fish" || value === "elevenlabs" ? value : null;
}

function parsePair(value: unknown): ModelPair {
  const record = asRecord(value);
  return { slm: asString(record?.slm)?.trim() ?? "", llm: asString(record?.llm)?.trim() ?? "" };
}

/** A number or a string from the server, shown as text; anything else is empty. */
function text(value: unknown): string {
  if (typeof value === "string") return value.trim();
  const number = asFinite(value);
  return number === null ? "" : String(number);
}

function parseNimModel(value: unknown): NimModel | null {
  const record = asRecord(value);
  const id = asString(record?.id)?.trim();
  if (!record || !id) return null;
  const speed = record.speed === "fast" || record.speed === "slow" ? record.speed : null;
  return {
    id,
    label: asString(record.label)?.trim() || id,
    context: text(record.context),
    maxOutput: text(record.max_output),
    speed,
    notes: asString(record.notes)?.trim() ?? "",
    provider: parseProvider(record.provider) ?? "",
  };
}

/** Read the model_options result. Null when it has no providers, so the page can say the choice is unavailable. */
export function parseModelOptions(result: unknown): ModelOptions | null {
  const body = asRecord(unwrapTool(result));
  if (!body) return null;
  const providers: ProviderOption[] = [];
  for (const entry of asArray(body.providers)) {
    const row = asRecord(entry);
    const id = parseProvider(row?.id);
    if (!row || !id) continue;
    providers.push({
      id,
      label: asString(row.label)?.trim() || providerLabel(id),
      available: row.available === true,
      models: parsePair(row.models),
    });
  }
  if (providers.length === 0) return null;
  const nimModels = asArray(body.nim_models).map(parseNimModel).filter((model): model is NimModel => model !== null);
  const familyModels = asArray(body.family_models).map(parseNimModel).filter((model): model is NimModel => model !== null);
  const speech: SpeechOption[] = [];
  for (const entry of asArray(body.speech)) {
    const row = asRecord(entry);
    const id = parseSpeech(row?.id);
    if (!row || !id) continue;
    speech.push({ id, label: asString(row.label)?.trim() || speechLabel(id), available: row.available === true });
  }
  return {
    default: parseProvider(body.default) ?? "nim",
    providers,
    nimModels,
    familyModels: familyModels.length > 0 ? familyModels : nimModels.map((model) => ({ ...model, provider: model.provider || "nim" })),
    speech: speech.length > 0 ? speech : SPEECH_PROVIDERS.map((id) => ({ id, label: speechLabel(id), available: id === "fish" })),
    defaultSpeech: parseSpeech(body.default_speech) ?? "fish",
    roles: parsePair(body.roles),
  };
}

function parseOverrides(value: unknown): Partial<ModelPair> {
  const record = asRecord(value);
  const overrides: Partial<ModelPair> = {};
  for (const role of ["slm", "llm"] as const) {
    const id = asString(record?.[role])?.trim();
    if (id && id.length <= 200) overrides[role] = id;
  }
  return overrides;
}

/**
 * Read a saved preference. Unknown providers make it null; an override that is not a text id is dropped.
 * Known model ids are checked against the server later, by knownOverrides.
 */
export function normalisePreference(value: unknown): ModelPreference | null {
  const record = asRecord(value);
  const provider = parseProvider(record?.provider);
  if (!record || !provider) return null;
  return { provider, speech: parseSpeech(record.speech) ?? "fish", overrides: parseOverrides(record.overrides) };
}

/** Parse the stored text. Anything that is not the saved shape is treated as nothing saved. */
export function parsePreference(raw: string | null | undefined): ModelPreference | null {
  if (!raw) return null;
  try {
    return normalisePreference(JSON.parse(raw) as unknown);
  } catch {
    return null;
  }
}

function modelsForFamily(options: ModelOptions, provider: ModelProvider): NimModel[] {
  const family = options.familyModels.filter((model) => !model.provider || model.provider === provider);
  if (family.length > 0) return family;
  return provider === "nim" ? options.nimModels : [];
}

/** Keep only the overrides that the server offers for this family. */
export function knownOverrides(overrides: Partial<ModelPair>, options: ModelOptions, provider: ModelProvider = "nim"): Partial<ModelPair> {
  const known = new Set(modelsForFamily(options, provider).map((model) => model.id));
  const kept: Partial<ModelPair> = {};
  if (overrides.slm && known.has(overrides.slm)) kept.slm = overrides.slm;
  if (overrides.llm && known.has(overrides.llm)) kept.llm = overrides.llm;
  return kept;
}

/** The models a provider runs by default, as the server pins them. */
export function providerModels(options: ModelOptions, provider: ModelProvider): ModelPair {
  return options.providers.find((item) => item.id === provider)?.models ?? { slm: "", llm: "" };
}

/** The model shown for a role: the person's pick when the server still offers it, else the provider default. */
export function nimChoice(preference: ModelPreference | null, options: ModelOptions, role: keyof ModelPair, provider: ModelProvider = "nim"): string {
  const picked = knownOverrides(preference?.overrides ?? {}, options, provider)[role];
  return picked ?? providerModels(options, provider)[role];
}

export function familyModels(options: ModelOptions, provider: ModelProvider): NimModel[] {
  return modelsForFamily(options, provider);
}

function isAvailable(options: ModelOptions, provider: ModelProvider): boolean {
  return options.providers.some((item) => item.id === provider && item.available);
}

function speechAvailable(options: ModelOptions, speech: SpeechProvider): boolean {
  return options.speech.some((item) => item.id === speech && item.available);
}

/**
 * The family a meeting will run on: the saved choice when the server has it set up, else the server default.
 * With no server answer, the saved choice is taken as it is; with neither, null (the server decides).
 */
export function effectiveProvider(preference: ModelPreference | null, options: ModelOptions | null): ModelProvider | null {
  if (!options) return preference?.provider ?? null;
  const wanted = preference?.provider ?? options.default;
  return isAvailable(options, wanted) ? wanted : options.default;
}

export function effectiveSpeech(preference: ModelPreference | null, options: ModelOptions | null): SpeechProvider {
  if (!options) return preference?.speech ?? "fish";
  const wanted = preference?.speech ?? options.defaultSpeech;
  return speechAvailable(options, wanted) ? wanted : options.defaultSpeech;
}

/**
 * The submit_meeting arguments for the current choice. Overrides go only with a family that lists models.
 * Null when there is nothing to send, so the server applies its own default.
 */
export function submitModelArgs(preference: ModelPreference | null, options: ModelOptions | null): SubmitModelArgs | null {
  const provider = effectiveProvider(preference, options);
  if (!provider) return null;
  const speech = effectiveSpeech(preference, options);
  const args: SubmitModelArgs = { model_provider: provider, speech_provider: speech };
  if (provider === "bedrock" || preference?.provider !== provider) return args;
  const overrides = options ? knownOverrides(preference.overrides, options, provider) : preference.overrides;
  return Object.keys(overrides).length > 0 ? { ...args, model_overrides: { ...overrides } } : args;
}

type Store = Pick<Storage, "getItem" | "setItem">;

/** localStorage, or null when the browser refuses access (private windows, blocked site data). */
function browserStore(): Store | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage;
  } catch {
    return null;
  }
}

export function loadPreference(store: Store | null = browserStore()): ModelPreference | null {
  try {
    return parsePreference(store?.getItem(MODELS_STORAGE_KEY));
  } catch {
    return null;
  }
}

/** Save the choice. Returns false when the browser would not keep it; the page still works for this visit. */
export function savePreference(preference: ModelPreference, store: Store | null = browserStore()): boolean {
  try {
    if (!store) return false;
    store.setItem(MODELS_STORAGE_KEY, JSON.stringify(preference));
    return true;
  } catch {
    return false;
  }
}
