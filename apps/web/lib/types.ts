/**
 * Motivation vs Logic
 * Motivation: Every portal screen is a projection of the provenance graph.
 * The view model has to name the same objects the graph records.
 * Logic: Keep the server's field names. Dimensions and stances are closed
 * unions. Absence is null or an empty string, never a fabricated owner.
 */

import type { Digest } from "@/lib/digest";

export const DIMENSIONS = [
  "decision",
  "commitment",
  "temporal",
  "stakeholder",
  "cross_modal",
  "documentary",
  "risk",
  "gap",
  "dependency",
  "question",
] as const;

export type Dimension = (typeof DIMENSIONS)[number];

export const DIMENSION_LABEL: Record<Dimension, string> = {
  decision: "Decision",
  commitment: "Commitment",
  temporal: "Temporal",
  stakeholder: "Stakeholder",
  cross_modal: "Cross-modal",
  documentary: "Documentary",
  risk: "Risk",
  gap: "Gap",
  dependency: "Dependency",
  question: "Question",
};

export function isDimension(value: string): value is Dimension {
  return (DIMENSIONS as readonly string[]).includes(value);
}

export type DecisionStatus = "aligned" | "needs_discussion" | "disagreed" | "shelved";

export type Span = {
  id: string;
  kind: string;
  start_ms: number | null;
  end_ms: number | null;
  raw_text: string;
  text: string;
  coarse: boolean;
  overlap: boolean;
  session_id: string | null;
  seam: boolean;
  speaker_hypothesis_id: string | null;
  /** A name a person typed for this line's voice. */
  speaker_label: string | null;
  /** The overall display name for this line's voice. */
  speaker_display?: string | null;
  /** The name the analysis gave this voice (from the picture or from what was said); never a typed one. */
  speaker_identity: string | null;
};

/** What the analysis decided about one voice. */
export type VoiceIdentity = {
  name: string;
  source: "visual" | "audio" | "visual+audio" | "user";
  confidence: number;
  /** A different name the other source gave, so a person can look. */
  conflict: string | null;
  /** Other voice ids that are the same person. */
  merged: string[];
};

/** Something the picture showed: a slide, a shared screen, a diagram. */
export type ScreenView = {
  id: string;
  kind: string;
  title: string;
  /** Text copied as shown. */
  text: string;
  /** How it was laid out: diagram nodes and arrows, a table's rows, an app screen's controls. */
  details: string;
  start_ms: number;
  end_ms: number;
};

export type IdentityState = {
  /** A name or merge was saved after the analysis ran. */
  stale: boolean;
  reindexing: boolean;
  error: string | null;
};

export type Citation = {
  span_id: string;
  quote: string;
  relation: string;
  char_start: number | null;
  char_end: number | null;
  start_ms: number | null;
  end_ms: number | null;
  playback: string;
};

export type Claim = {
  id: string;
  kind: string;
  decision_status: DecisionStatus | null;
  origin: "model" | "human";
  status: string;
  coarse: boolean;
  overlap: boolean;
  text: string;
  span_ids: string[];
  citations: Citation[];
  /** confirmed | likely | contradicted | unverified (how strongly the recording supports it). */
  confidence: "confirmed" | "likely" | "contradicted" | "unverified";
};

export type Finding = {
  id: string;
  dimension: Dimension;
  stance: "supports" | "conflicts" | "unknown";
  claim_ids: string[];
  text: string;
  none_in_transcript: boolean;
};

export type SynthesisSentence = {
  id: string;
  text: string;
  finding_ids: string[];
  start_ms: number | null;
};

export type SynthesisOmission = {
  finding_id: string;
  reason: string;
};

export type ActionItem = {
  id: string;
  statement: string;
  owner_span_id: string | null;
  agreement_span_id: string | null;
  due_kind: "absolute" | "relative" | "none";
  due_surface: string | null;
  due_span_id: string | null;
  claim_ids: string[];
  origin: "model" | "human";
  acceptance: "proposed" | "accepted";
};

export type Disagreement = {
  id: string;
  sonic_span_id: string;
  pegasus_id: string;
  statement: string;
};

export type SpeechOmission = {
  span_id: string;
  reason: string;
};

export type ChartRow = {
  label: string;
  value: number;
  span_id: string | null;
};

export type ChartTable = {
  id: string;
  title: string;
  aggregation: string;
  columns: string[];
  rows: ChartRow[];
  result: number | null;
};

export type SpeakerHypothesis = {
  id: string;
  label: string | null;
  duration_ms: number | null;
  duration_share: number | null;
  turn_count: number | null;
};

export type ReviewCounts = {
  unresolved: number | null;
  contradicted: number | null;
  numeric_failed: number | null;
};

export type ExportArtifact = {
  name: string;
  label: string;
  mime_type: string;
  uri: string;
};

export type Seam = {
  at_ms: number;
  session_id: string;
};

export type Playback = {
  original: string;
  burned: string;
  sidecar: string;
};

export type RawTranscript = {
  audio: string;
  video: string;
};

export type VideoObservation = {
  id: string | null;
  statement: string;
  start_ms: number | null;
};

export type TranscriptGap = { id: string; spanIds: string[]; reason: string };

/** Which model family ran the text analysis. */
export type ModelProvider = "bedrock" | "nim" | "groq" | "openrouter";

/** Which service transcribed a recording. */
export type SpeechProvider = "sonic" | "fish" | "elevenlabs";

/** What a meeting was made from when it is a transcript; null for a recording. */
export type MeetingSource = {
  kind: "transcript";
  /** Upper-case file format, for example "SRT". Empty when the service did not say. */
  format: string;
  /** "estimated" when the words had no timings and the times are spread by word count. */
  timings: "exact" | "estimated";
  speakers: number;
  words: number;
  title: string;
  truncated: boolean;
};

export type GraphPage = {
  /** Null for a recording. Present (kind "transcript") when the meeting came from a transcript file. */
  source: MeetingSource | null;
  /** The model family that analysed the meeting; null when the service did not say. */
  modelProvider: ModelProvider | null;
  /** The speech family that transcribed the recording; null when the service did not say. */
  speechProvider: SpeechProvider | null;
  spans: Span[];
  claims: Claim[];
  findings: Finding[];
  none_in_transcript: Dimension[];
  not_evaluated: Dimension[];
  held: Partial<Record<Dimension, number>>;
  synthesis: SynthesisSentence[];
  synthesis_omissions: SynthesisOmission[];
  actions: ActionItem[];
  disagreements: Disagreement[];
  omissions: SpeechOmission[];
  gaps: TranscriptGap[];
  review: Claim[];
  review_present: boolean;
  charts: ChartTable[];
  speakers: SpeakerHypothesis[];
  exports: ExportArtifact[];
  seams: Seam[];
  playback: Playback;
  rawTranscript: RawTranscript;
  observations: VideoObservation[];
  identities: Record<string, VoiceIdentity>;
  screens: ScreenView[];
  /** What the frame reading missed, or had another service read, in the server's words. */
  visualNotes: string[];
  /** The walkaway, grounded by the server; null for meetings analysed before it existed. */
  digest: Digest | null;
  /** quotient:// URI of the WebVTT captions, when the meeting has speech. */
  captions: string;
  next_cursor: string | null;
};

export type MeetingStatus = {
  meetingId: string;
  status: string;
  promptRelease: string;
  reviewCount: number | null;
  reviewCounts: ReviewCounts | null;
  artifacts: Record<string, string>;
  progressMessage: string;
  failureMessage: string;
  updatedAt: string;
  sourceName: string;
  /** The task that uploaded the recording, when it came from the portal; ties a submission to its meeting. */
  taskId: string;
  /** From the walkaway, when the meeting has one: what it was and what came out of it. */
  headline: MeetingHeadline | null;
  /** The reference material the analysis was given, when the person supplied any. */
  context: MeetingContext | null;
  /** Present only when a name was saved after the analysis, or a reindex is running or has failed. */
  identity: IdentityState | null;
  /** Null for a recording; the transcript's facts when the meeting came from a transcript file. */
  source: MeetingSource | null;
  /** The model family that analysed the meeting; null when the service did not say. */
  modelProvider: ModelProvider | null;
  /** The speech family that transcribed the recording; null when the service did not say. */
  speechProvider: SpeechProvider | null;
};

export type ContextUseStatus = "pending" | "ready" | "skipped" | "failed";

export type ContextUse = {
  name: string;
  status: ContextUseStatus;
  /** A plain reason, for a skipped or failed item. */
  reason: string | null;
  chars: number | null;
  /** One line on what the item contributed, when the service wrote one. */
  summary: string | null;
};

export type MeetingContext = {
  purpose: string | null;
  items: ContextUse[];
  names?: string[];
};

export type MeetingHeadline = {
  title: string;
  contentType: string;
  decisions: number;
  actions: number;
  openQuestions: number;
  summary: string;
};

export type TaskSnapshot = {
  taskId: string;
  status: string;
  statusMessage: string;
  pollInterval: number;
  progress: number | null;
  progressMessage: string;
  meetingId: string | null;
  error: string | null;
};

export const ARTIFACT_ORDER = [
  "ledger",
  "claims",
  "counterevidence",
  "entailment",
  "coverage",
  "exports",
] as const;

export const VIEWS = [
  "overview",
  "progress",
  "transcript",
  "board",
  "synthesis",
  "disagreements",
  "review",
  "charts",
  "insights",
  "exports",
] as const;

export type MeetingView = (typeof VIEWS)[number];

export function isView(value: string | null): value is MeetingView {
  return value !== null && (VIEWS as readonly string[]).includes(value);
}
