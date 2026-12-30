import assert from "node:assert/strict";
import test from "node:test";
import { DIMENSIONS } from "@/lib/types";
import { speakerText } from "@/lib/format";
import type { Span } from "@/lib/types";
import {
  claimStatusText,
  decisionStatusText,
  dimensionTitle,
  durationText,
  friendlyError,
  speakerName,
  stanceText,
  analysisStepIndex,
  dimensionQuestion,
  isOpenPointTopic,
} from "@/lib/present";

const MACHINE = /[a-z]+_[a-z_]+/;

test("every dimension reads as ordinary words, never a machine value", () => {
  for (const dimension of DIMENSIONS) {
    const text = dimensionTitle(dimension);
    assert.ok(text.length > 0);
    assert.doesNotMatch(text, MACHINE, dimension);
  }
});

test("decision and claim statuses translate without leaking snake_case", () => {
  for (const value of ["aligned", "needs_discussion", "disagreed", "shelved"] as const) {
    assert.doesNotMatch(decisionStatusText(value), MACHINE);
  }
  assert.equal(decisionStatusText(null), "Outcome not stated");
  for (const value of ["supported", "unresolved", "contradicted", "numeric_failed", "incomplete", "pending", "unknown"]) {
    assert.doesNotMatch(claimStatusText(value), MACHINE);
  }
  assert.equal(stanceText("conflicts"), "Conflicts with other evidence");
});

test("an unknown value falls back to neutral wording rather than the raw code", () => {
  assert.equal(claimStatusText("brand_new_status"), "Not settled");
  assert.equal(stanceText("weird_value"), "Not settled");
});

test("speakers never show a worker hypothesis id", () => {
  assert.equal(speakerName("Alex", "h1"), "Alex");
  assert.equal(speakerName(null, "hypothesis-0"), "Speaker 1");
  assert.equal(speakerName(null, "hypothesis-2"), "Speaker 3");
  assert.equal(speakerName(null, null), "Unnamed speaker");
  assert.equal(speakerName("  ", "h"), "Unnamed speaker");
});

function namedSpan(extra: Partial<Span> = {}): Span {
  return {
    id: "s1",
    kind: "speech",
    start_ms: 0,
    end_ms: 1000,
    raw_text: "keep the scope",
    text: "keep the scope",
    coarse: false,
    overlap: false,
    session_id: null,
    seam: false,
    speaker_hypothesis_id: "spk_8",
    speaker_label: null,
    speaker_identity: "Bill Kollatos",
    speaker_display: "Bill Kollatos",
    ...extra,
  };
}

test("a settled display name is shown instead of Speaker N", () => {
  // Bugs vs Fixes
  // Bug: The evidence panel reads only a typed speaker_label, so a voice the meeting already named still shows Speaker N.
  // Fix: Use the settled display name when no one typed a label.
  assert.equal(speakerText(namedSpan()), "Bill Kollatos");
  assert.equal(speakerText(namedSpan({ speaker_label: "Typed Bill" })), "Typed Bill");
  assert.equal(speakerText(namedSpan({ speaker_display: null, speaker_identity: null })), "Speaker 9");
});

test("durations read naturally", () => {
  assert.equal(durationText(45_000), "45 s");
  assert.equal(durationText(80_000), "1 min 20 s");
  assert.equal(durationText(20 * 60_000), "20 min");
  assert.equal(durationText(3_900_000), "1 h 5 min");
});

test("server failures become sentences, never raw error text", () => {
  assert.doesNotMatch(friendlyError("SchemaRejected: Additional properties are not allowed ('origin' was unexpected)"), /origin|Schema/);
  assert.equal(friendlyError(null), "Something went wrong. Please try again.");
  assert.match(friendlyError("blocked by our content filters"), /declined/);
});

test("a bad-media failure never exposes paths or commands, old or new", () => {
  const old = "CalledProcessError: Command '['ffprobe', '-v', 'error', '/Users/someone/derivatives/x.mp4']' returned non-zero exit status 1.";
  assert.equal(friendlyError(old), "This file is not a readable audio or video recording.");
  assert.doesNotMatch(friendlyError(old), /Users|ffprobe/);
  assert.equal(friendlyError("The recording could not be found."), "The recording could not be found.");
  assert.equal(friendlyError("Meeting not found."), "Meeting not found.");
  assert.equal(friendlyError("Too many requests."), "Too many requests. Wait a minute and try again.");
});

test("a missing-model failure keeps the server sentence", () => {
  for (const sentence of [
    "The analysis model is not available on this account. Choose another service in Settings, then start the analysis again.",
    "Fish Audio is not set up on this server. Add the Fish Audio key in Settings, or choose another transcription service.",
    "ElevenLabs is not set up on this server. Add the ElevenLabs key in Settings, or choose another transcription service.",
    "Groq is not set up on this server. Add the Groq key in Settings, or choose another family in Settings.",
    "OpenRouter is not set up on this server. Add the OpenRouter key in Settings, or choose another family in Settings.",
    "The chosen analysis service has no model configured. Choose another service in Settings.",
    "Fish Audio did not answer after trying every key. Try again, or choose another transcription service in Settings.",
    "ElevenLabs did not answer after trying every key. Try again, or choose another transcription service in Settings.",
    "Groq did not answer after trying every model and key. Try again, or choose another family in Settings.",
    "OpenRouter did not answer after trying every model and key. Try again, or choose another family in Settings.",
    "The analysis model is not ready yet. Wait a few minutes, then start the analysis again.",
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
    "The recording could not be read from storage. Please try again.",
    "This recording is empty, so there is nothing to transcribe.",
    "AWS Bedrock is not set up on this server. Sign in to AWS, or choose another service in Settings.",
    "The recording could not be stored. Please try again.",
    "Storage is not set up on this server. Please try again later.",
    "No speech could be transcribed from this recording. Check that it has clear audio and try again.",
    "The picture analysis did not finish. Start the analysis again.",
    "This AWS account has reached its spending cap for the analysis service. Raise the budget, or wait for it to reset, then start the analysis again.",
    "The analysis published a claim that still needs review. Start the analysis again.",
  ]) {
    assert.equal(friendlyError(sentence), sentence);
  }
});

test("every worker phase message maps to the right step, and unknown ones do not guess", () => {
  const cases: [string, number][] = [
    ["Preparing the media and building the transcript", 0],
    ["Streaming audio transcription and reading the picture from video frames", 0],
    ["Compacting transcript spans", 1],
    ["Checking audio against visual evidence", 1],
    ["Extracting claims from the transcript", 1],
    ["Checking transcript coverage", 2],
    ["Analyzing all ten evidence lenses", 3],
    ["Building the evidence-backed brief", 3],
    ["Summarizing the available evidence", 3],
    ["Extracting and grounding follow-up actions", 3],
    ["Building charts and checking publish readiness", 4],
    ["Something new the worker added", -1],
  ];
  for (const [message, step] of cases) assert.equal(analysisStepIndex(message), step, message);
});

test("question and gap topics never claim something is unanswered", () => {
  assert.equal(dimensionTitle("question"), "Questions raised");
  assert.ok(!/unanswered|still open/i.test(dimensionQuestion("question") + dimensionQuestion("gap")));
  assert.equal(isOpenPointTopic("question"), true);
  assert.equal(isOpenPointTopic("decision"), false);
});

test("voice ids inside analysis text become names, the speaker, or Speaker N", async () => {
  const { readable } = await import("@/lib/present");
  const names = new Map([["spk_1", "Dr. Casserly (witness)"]]);
  assert.equal(readable("spk_0 will put a box around the pivot", names, 1), "the speaker will put a box around the pivot");
  assert.equal(readable("spk_1 agrees with spk_2.", names, 3), "Dr. Casserly (witness) agrees with Speaker 3.");
  assert.doesNotMatch(readable("SPK_4 and spk_10", new Map(), 5), /spk_/i);
});

test("a merged voice id still reads as the kept person's name", async () => {
  const { readable, voiceNames } = await import("@/lib/present");
  const names = voiceNames([], [], { spk_8: { name: "Bill Kollatos", merged: ["spk_9", "spk_10"] } });
  assert.equal(readable("spk_9 wants Maddie to tell spk_9 what Maddie likes.", names, 3), "Bill Kollatos wants Maddie to tell Bill Kollatos what Maddie likes.");
  assert.equal(readable("Speaker hypothesis spk_0 will try it independently.", voiceNames([], [], { spk_4: { name: "Liam Le", merged: ["spk_0"] } }), 3), "Liam Le will try it independently.");
  assert.equal(readable("Speaker spk_8 proposes doing the activity.", voiceNames([], [], { spk_8: { name: "Bill Kollatos", merged: [] } }), 3), "Bill Kollatos proposes doing the activity.");
  assert.equal(readable("Speaker hypothesis spk_5 asks whether Excel can be read.", new Map(), 6), "Speaker 6 asks whether Excel can be read.");
  assert.equal(readable("The speaker plans to deploy to a live system.", new Map([["spk_4", "Liam Le"]]), 3), "The speaker plans to deploy to a live system.");
});

test("a gap reason names the kept person instead of a voice id", async () => {
  const { readable, voiceNames } = await import("@/lib/present");
  const names = voiceNames([], [], { spk_4: { name: "Liam Le", merged: ["spk_2"] }, spk_8: { name: "Bill Kollatos", merged: [] } });
  assert.equal(readable("The incomplete line does not establish what spk_2 can do.", names, 3), "The incomplete line does not establish what Liam Le can do.");
  assert.equal(readable("Spk_8's sentence is interrupted and incomplete.", names, 3), "Bill Kollatos's sentence is interrupted and incomplete.");
});

test("one person split across two voices is named once", async () => {
  const { readable } = await import("@/lib/present");
  const names = new Map([["spk_1", "Maddy"], ["spk_2", "Maddy"], ["spk_0", "Jason Pham"]]);
  assert.equal(readable("Jason shows the lookup to spk_1 and spk_2.", names, 3), "Jason shows the lookup to Maddy.");
  assert.equal(readable("Maddy, Maddy, and spk_0 agreed.", names, 3), "Maddy, and Jason Pham agreed.");
  assert.equal(readable("Maddy and Maddy's mentor met.", names, 3), "Maddy and Maddy's mentor met.");
});
