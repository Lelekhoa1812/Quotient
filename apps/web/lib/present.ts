/**
 * Motivation vs Logic
 * Motivation: Contracts store machine values (none_in_transcript, cross_modal,
 * needs_discussion, duration_union). People should read ordinary words, and the
 * wording must not drift between screens.
 * Logic: One closed map per contract enum. The stored value never changes; only
 * its presentation does. An unmapped value renders a neutral fallback instead of
 * leaking the raw code, and is reported once in development so the map can grow.
 */
import type { DecisionStatus, Dimension } from "@/lib/types";

const warned = new Set<string>();

function pick(table: Record<string, string>, group: string, value: string | null | undefined, fallback: string): string {
  if (value === null || value === undefined || value === "") return fallback;
  const hit = table[value];
  if (hit !== undefined) return hit;
  if (process.env.NODE_ENV !== "production" && !warned.has(`${group}:${value}`)) {
    warned.add(`${group}:${value}`);
    console.warn(`present: no wording for ${group} "${value}"`);
  }
  return fallback;
}

const DIMENSION_TITLE: Record<Dimension, string> = {
  decision: "Decisions",
  commitment: "Commitments",
  temporal: "Dates and timing",
  stakeholder: "People and teams",
  cross_modal: "Audio and video",
  documentary: "Documents mentioned",
  risk: "Risks",
  gap: "Gaps",
  dependency: "Dependencies",
  question: "Questions raised",
};

const DIMENSION_ASK: Record<Dimension, string> = {
  decision: "What was decided?",
  commitment: "Who agreed to do what?",
  temporal: "What dates and deadlines came up?",
  stakeholder: "Who is affected or involved?",
  cross_modal: "Do the audio and the video agree?",
  documentary: "Which documents or slides were referred to?",
  risk: "What could go wrong?",
  gap: "What was flagged as missing or unclear?",
  dependency: "What depends on something else?",
  question: "What questions came up?",
};

export function dimensionTitle(value: string): string {
  return pick(DIMENSION_TITLE, "dimension", value, "Other");
}

export function dimensionQuestion(value: string): string {
  return pick(DIMENSION_ASK, "dimension", value, "");
}

/** True for topics whose findings can say "not answered" without having seen the later answer. */
export function isOpenPointTopic(dimension: string): boolean {
  return dimension === "question" || dimension === "gap";
}

export const OPEN_POINT_NOTE = "These were raised in the recording. Later parts of it may answer them, so check the transcript before treating one as still open.";

export const NOT_MENTIONED = "Not mentioned in the video";

const STANCE: Record<string, string> = {
  supports: "Supported by the recording",
  conflicts: "Conflicts with other evidence",
  unknown: "Not settled",
};

export function stanceText(value: string): string {
  return pick(STANCE, "stance", value, "Not settled");
}

const DECISION_STATUS: Record<DecisionStatus, string> = {
  aligned: "Agreed",
  needs_discussion: "Needs discussion",
  disagreed: "Disagreed",
  shelved: "Parked for later",
};

export function decisionStatusText(value: DecisionStatus | null): string {
  if (value === null) return "Outcome not stated";
  return pick(DECISION_STATUS, "decision_status", value, "Outcome not stated");
}

const CLAIM_STATUS: Record<string, string> = {
  supported: "Confirmed",
  unresolved: "Not yet confirmed",
  contradicted: "Contradicted",
  numeric_failed: "Numbers need checking",
  incomplete: "Incomplete",
  pending: "Waiting",
  unknown: "Not settled",
};

export function claimStatusText(value: string): string {
  return pick(CLAIM_STATUS, "claim_status", value, "Not settled");
}

const ORIGIN: Record<string, string> = {
  model: "Suggested from the recording",
  human: "Added by a person",
};

export function originText(value: string): string {
  return pick(ORIGIN, "origin", value, "Suggested from the recording");
}

const DUE_KIND: Record<string, string> = {
  absolute: "Specific date",
  relative: "Relative to the meeting",
  none: "No deadline mentioned",
};

export function dueKindText(value: string): string {
  return pick(DUE_KIND, "due_kind", value, "No deadline mentioned");
}

const AGGREGATION: Record<string, string> = {
  count: "Count",
  sum: "Total",
  mean: "Average",
  min: "Lowest",
  max: "Highest",
  duration_union: "Time covered",
};

export function aggregationText(value: string): string {
  return pick(AGGREGATION, "aggregation", value, "");
}

const EXPORT_LABEL: Record<string, string> = {
  "brief.pdf": "Brief (PDF)",
  "brief.html": "Brief (web page)",
  "actions.csv": "Actions (CSV)",
  "actions.xlsx": "Actions (Excel)",
  "captions.vtt": "Captions (VTT)",
  "captions.srt": "Captions (SRT)",
  "burned.mp4": "Video with captions",
  "graph.json": "Full data (JSON)",
};

export function exportLabel(name: string, fallback: string): string {
  return EXPORT_LABEL[name] ?? (fallback && fallback !== name ? fallback : name);
}

/** Speaker name as a person would read it; never a worker hypothesis id. */
export function speakerName(label: string | null | undefined, hypothesisId: string | null | undefined): string {
  if (label && label.trim()) return label.trim();
  if (hypothesisId) {
    const index = Number(hypothesisId.match(/(\d+)\s*$/)?.[1]);
    return Number.isFinite(index) ? `Speaker ${index + 1}` : "Unnamed speaker";
  }
  return "Unnamed speaker";
}

/**
 * Display names for voices, strongest first: a name a person typed (span.speaker_label), then the name the
 * analysis settled on (from the picture and from what was said, see `identities`), then a name the
 * transcript itself gave (the digest's speakers); otherwise "Speaker N". Never a guess.
 */
export function voiceNames(
  spans: { speaker_hypothesis_id: string | null; speaker_label: string | null; speaker_display?: string | null }[],
  named: { id: string; name: string; role: string | null }[] = [],
  identities: Record<string, { name: string; merged?: string[] }> = {},
): Map<string, string> {
  const names = new Map<string, string>();
  const title = (name: string) => (name === name.toLowerCase() ? name.replace(/\b\p{L}/gu, (letter) => letter.toUpperCase()) : name);
  for (const speaker of named) {
    const shown = title(speaker.name);
    names.set(speaker.id, speaker.role ? `${shown} (${speaker.role})` : shown);
  }
  for (const [voice, identity] of Object.entries(identities)) {
    if (!identity.name.trim()) continue;
    const shown = title(identity.name.trim());
    names.set(voice, shown);
    // Bugs vs Fixes
    // Bug: Fusion keeps the named voice and lists the merged-away ids, but claim text still says those ids, so Evidence shows Speaker N.
    // Fix: Give each merged-away id the kept person's name.
    for (const other of identity.merged ?? []) {
      if (other.trim()) names.set(other, shown);
    }
  }
  for (const span of spans) {
    if (span.speaker_hypothesis_id && span.speaker_display?.trim()) {
      const existing = names.get(span.speaker_hypothesis_id);
      const disp = span.speaker_display.trim();
      if (!existing || disp.split(/\s+/).length > existing.split(/\s+/).length) {
        names.set(span.speaker_hypothesis_id, disp);
      }
    }
  }
  for (const span of spans) {
    if (span.speaker_hypothesis_id && span.speaker_label?.trim()) names.set(span.speaker_hypothesis_id, span.speaker_label.trim());
  }
  return names;
}

/**
 * Free text written by the analysis can mention a voice by its id ("spk_0 will ..."). Show a name when
 * the transcript gave one, "the speaker" when the recording has a single voice, else "Speaker N".
 */
export function readable(text: string, names: Map<string, string>, voices: number): string {
  const named = text.replace(/\bspk_(\d+)\b/gi, (_match, digits: string) => {
    const id = `spk_${digits}`;
    const label = names.get(id);
    if (label) return label;
    return voices <= 1 ? "the speaker" : `Speaker ${Number(digits) + 1}`;
  });
  // Bugs vs Fixes
  // Bug: After a voice id becomes a name, analysis wording still says "Speaker hypothesis Liam Le" or "Speaker Bill Kollatos".
  // Fix: Drop that prefix once the person is named, and collapse "Speaker hypothesis Speaker N" to "Speaker N".
  return plainSpeaker(named, names, voices);
}

function plainSpeaker(text: string, names: Map<string, string>, voices: number): string {
  let out = text;
  const labels = new Set(names.values());
  if (voices <= 1) labels.add("the speaker");
  for (const label of labels) {
    if (!label.trim()) continue;
    const escaped = label.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
    out = out.replace(new RegExp(`\\bSpeaker(?:\\s+hypothesis)?\\s+${escaped}(?![\\p{L}\\p{N}_])`, "giu"), label);
    // One person split across two voices reads once, not as "Maddy and Maddy".
    const again = `(?:(?:\\s*,\\s*(?:and\\s+)?|\\s+(?:and|&)\\s+)${escaped}(?![\\p{L}\\p{N}_'’-]))+`;
    out = out.replace(new RegExp(`(?<![\\p{L}\\p{N}_])${escaped}${again}`, "gu"), () => label);
  }
  return out.replace(/\bSpeaker hypothesis (Speaker \d+)\b/gi, "$1");
}

/** Duration in ms as m:ss or h:mm:ss, or "1 min 20 s" for prose. */
export function durationText(ms: number): string {
  const total = Math.max(0, Math.round(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (hours > 0) return `${hours} h ${minutes} min`;
  if (minutes > 0) return seconds > 0 && minutes < 10 ? `${minutes} min ${seconds} s` : `${minutes} min`;
  return `${seconds} s`;
}

export function percentText(share: number): string {
  const value = share <= 1 ? share * 100 : share;
  return `${value >= 10 ? Math.round(value) : Math.round(value * 10) / 10}%`;
}

export function countText(value: number): string {
  return new Intl.NumberFormat(undefined).format(value);
}

const SERVER_SENTENCES = new Set([
  "The analysis service did not accept this computer's sign-in. Sign in to AWS again, then start the analysis again.",
  "The analysis service did not accept this computer's key. Check the key in Settings, then start the analysis again.",
  "The analysis contracts are not available on this server. Please try again later.",
  "This meeting is too large for one analysis pass. Remove some reference documents, then start the analysis again.",
  "The analysis service is not configured correctly on this server.",
  "The analysis service is busy. Wait a minute, then start the analysis again.",
  "The analysis service is temporarily unavailable. Wait a few minutes, then start the analysis again.",
  "The analysis did not finish every required pass. Start the analysis again.",
  "The analysis opened evidence that does not belong to this meeting. Start the analysis again.",
  "The analysis output did not match the required format. Start the analysis again.",
  "The analysis was interrupted too many times. Please upload the recording again.",
  "The recording could not be found.",
  "The recording could not be read from storage. Please try again.",
  "The recording could not be stored. Please try again.",
  "Storage is not set up on this server. Please try again later.",
  "Meeting not found.",
  "Too many requests. Wait a minute and try again.",
  "This file is not a readable audio or video recording.",
  "This recording has no audio, so there is nothing to transcribe.",
  "This recording is empty, so there is nothing to transcribe.",
  "No speech could be transcribed from this recording. Check that it has clear audio and try again.",
  "The picture analysis did not finish. Start the analysis again.",
  "This AWS account has reached its spending cap for the analysis service. Raise the budget, or wait for it to reset, then start the analysis again.",
  "The analysis published a claim that still needs review. Start the analysis again.",
  "The analysis service declined this recording.",
  "The analysis took too long and was stopped. Please try again.",
  "The analysis could not be completed. Please try again.",
  // Transcript files: the worker's own sentences about a file it could not read.
  "NVIDIA NIM is not set up on this server. Add the NIM keys, or choose another family in Settings.",
  "AWS Bedrock is not set up on this server. Sign in to AWS, or choose another service in Settings.",
  "NVIDIA NIM did not answer after trying every model and key. Try again, or choose another family in Settings.",
  "Amazon Sonic is not used on this server. Choose Fish Audio in Settings, or add its keys.",
  "The analysis model is not available on this account. Choose another service in Settings, then start the analysis again.",
  "The analysis model is not ready yet. Wait a few minutes, then start the analysis again.",
  "Fish Audio is not set up on this server. Add the Fish Audio key in Settings, or choose another transcription service.",
  "ElevenLabs is not set up on this server. Add the ElevenLabs key in Settings, or choose another transcription service.",
  "Groq is not set up on this server. Add the Groq key in Settings, or choose another family in Settings.",
  "OpenRouter is not set up on this server. Add the OpenRouter key in Settings, or choose another family in Settings.",
  "The chosen analysis service has no model configured. Choose another service in Settings.",
  "Fish Audio did not answer after trying every key. Try again, or choose another transcription service in Settings.",
  "ElevenLabs did not answer after trying every key. Try again, or choose another transcription service in Settings.",
  "Groq did not answer after trying every model and key. Try again, or choose another family in Settings.",
  "OpenRouter did not answer after trying every model and key. Try again, or choose another family in Settings.",
  "This Word file could not be read. It may be damaged or password-protected.",
  "This Word file could not be read. It may be damaged.",
  "This Word file could not be read. It may be damaged or too large.",
  "This PDF is password-protected.",
  "This PDF could not be read. It may be damaged.",
  "No text was found in this PDF. A scanned PDF needs OCR first.",
  "This file type is not supported as a transcript.",
  // Refused before the upload starts.
  "Upload an audio or video recording, or a transcript (SRT, VTT, TXT, MD, DOCX, PDF).",
  "The transcript is larger than 50 MB.",
  "The recording is larger than 5 GB.",
  "This file is larger than the upload limit.",
  "No readable text was found in this file.",
  "No caption cues were found in this file.",
  "No spoken or written content was found in this file.",
  "No content was found in this file.",
  "This JSON file could not be read.",
  "This JSON file does not look like a transcript.",
  "This file could not be read as a transcript.",
]);

const KNOWN_ERRORS: [RegExp, string][] = [
  [/CalledProcessError|ffprobe|ffmpeg/i, "This file is not a readable audio or video recording."],
  [/FileNotFoundError/i, "The recording could not be found."],
  [/blocked by our content filters/i, "The analysis service declined this recording."],
  [/validationException|SchemaRejected|schema/i, "The analysis could not be completed. Please try again."],
  [/timeout|timed out/i, "The analysis took too long. Please try again."],
  [/not on disk|not found|404/i, "The recording could not be found."],
  [/too many requests/i, "Too many requests. Wait a minute and try again."],
];

/** User-safe sentence for a server failure; the raw text stays in logs. */
export function friendlyError(raw: string | null | undefined, fallback = "Something went wrong. Please try again."): string {
  if (!raw) return fallback;
  // Sentences the server composes itself pass through; anything else is mapped or replaced.
  if (SERVER_SENTENCES.has(raw.trim())) return raw.trim();
  for (const [pattern, text] of KNOWN_ERRORS) if (pattern.test(raw)) return text;
  return fallback;
}

/**
 * The worker reports its phase as a message. This maps each known message to one of five
 * user-facing steps; an unknown message returns -1 so the caller can fall back safely.
 */
export const ANALYSIS_STEPS = [
  "Transcribing the recording",
  "Finding statements and checking them against what was said",
  "Making sure nothing was missed",
  "Writing the brief and follow-up actions",
  "Final checks and charts",
] as const;

const STEP_MATCHERS: RegExp[] = [
  /^(preparing the media|streaming audio|fetching the transcript|reading the transcript)/i,
  /^(compacting|checking audio against|extracting claims)/i,
  /^checking transcript coverage/i,
  /^(analy[sz]ing all|building the evidence|summari[sz]ing|extracting and grounding|writing the walkaway)/i,
  /^building charts/i,
];

/** The first step reads a transcript instead of transcribing a recording. */
export function analysisStepLabels(transcript: boolean): readonly string[] {
  return transcript ? ["Reading the transcript", ...ANALYSIS_STEPS.slice(1)] : ANALYSIS_STEPS;
}

export function analysisStepIndex(message: string): number {
  return STEP_MATCHERS.findIndex((pattern) => pattern.test(message.trim()));
}

/** A transcript meeting has no recording and no video: say "the transcript", and say where names came from. */
export function wordForTranscript(text: string): string {
  return text
    .replace("Speakers are told apart automatically, using the video when it shows names.", "Speakers are named as the file names them.")
    .replace(/\bthe recording\b/g, "the transcript")
    .replace(/\bThe recording\b/g, "The transcript")
    .replace(/\bthis recording\b/g, "this transcript")
    .replace(/\bHeard in the transcript\b/g, "Said in the transcript");
}
