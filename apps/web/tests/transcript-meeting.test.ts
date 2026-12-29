import assert from "node:assert/strict";
import test from "node:test";
import { emptyGraph, mergeGraph, parseGraph, parseMeetingStatus, parseModelProvider, parseSource, spanAt, toolBody, transcriptNotice } from "@/lib/graph";
import type { MeetingSource } from "@/lib/types";

const TRANSCRIPT = {
  kind: "transcript",
  format: "srt",
  timings: "exact",
  speakers: 5,
  words: 4210,
  title: "Quarterly review",
  truncated: false,
};

test("source is null for a recording and for anything that is not a transcript", () => {
  for (const odd of [null, undefined, "transcript", 3, [], {}, { kind: "recording" }, { kind: "Transcript" }, { format: "srt" }]) {
    assert.equal(parseSource(odd), null, JSON.stringify(odd));
  }
});

test("a transcript source is read with its facts, and missing or odd values stay safe", () => {
  assert.deepEqual(parseSource(TRANSCRIPT), {
    kind: "transcript",
    format: "SRT",
    timings: "exact",
    speakers: 5,
    words: 4210,
    title: "Quarterly review",
    truncated: false,
  });
  assert.deepEqual(parseSource({ kind: "transcript", timings: "guessed", speakers: -2, words: "many", format: 9, title: null, truncated: "yes" }), {
    kind: "transcript",
    format: "",
    timings: "exact",
    speakers: 0,
    words: 0,
    title: "",
    truncated: false,
  });
  assert.equal(parseSource({ kind: "transcript", timings: "estimated", speakers: 2.7, words: 10.9 })?.timings, "estimated");
  assert.equal(parseSource({ kind: "transcript", timings: "estimated", speakers: 2.7, words: 10.9 })?.speakers, 2);
  assert.equal(parseSource({ kind: "transcript", words: 10.9 })?.words, 10);
});

test("the model provider is a known family; anything else is unknown", () => {
  assert.equal(parseModelProvider("nim"), "nim");
  assert.equal(parseModelProvider("bedrock"), "bedrock");
  assert.equal(parseModelProvider("groq"), "groq");
  assert.equal(parseModelProvider("openrouter"), "openrouter");
  for (const odd of ["NIM", "openai", "", null, 1, undefined]) {
    assert.equal(parseModelProvider(odd), null, String(odd));
  }
});

test("a refused tool result is not read as an empty meeting", () => {
  assert.throws(
    () => toolBody({ isError: true, content: [{ type: "text", text: "Meeting not found." }] }),
    /Meeting not found/,
  );
  assert.throws(
    () => toolBody({ isError: true, content: [{ type: "text", text: '{"error":"Meeting not found."}' }] }),
    (error: unknown) => error instanceof Error && error.message === "Meeting not found.",
  );
  assert.deepEqual(toolBody({ structuredContent: { meeting_id: "M1", status: "ready" } }), { meeting_id: "M1", status: "ready" });
});

test("get_meeting carries source and model_provider; a meeting without them has null", () => {
  const status = parseMeetingStatus(
    { meeting: { meeting_id: "M1", status: "ready", source: TRANSCRIPT, model_provider: "nim" } },
    "M1",
  );
  assert.deepEqual(status.source, parseSource(TRANSCRIPT));
  assert.equal(status.modelProvider, "nim");

  const recording = parseMeetingStatus({ meeting: { meeting_id: "M2", status: "ready", source: null } }, "M2");
  assert.equal(recording.source, null);
  assert.equal(recording.modelProvider, null);
});

test("get_meeting carries speech_provider; a meeting without it has null", () => {
  // Bugs vs Fixes
  // Bug: get_meeting can omit speech_provider, so the portal cannot name Fish or ElevenLabs for a recording.
  // Fix: Parse a known speech family, and leave a missing value empty rather than inventing Fish.
  const status = parseMeetingStatus(
    { meeting: { meeting_id: "M1", status: "ready", speech_provider: "elevenlabs" } },
    "M1",
  );
  assert.equal(status.speechProvider, "elevenlabs");
  const recording = parseMeetingStatus({ meeting: { meeting_id: "M2", status: "ready" } }, "M2");
  assert.equal(recording.speechProvider, null);
});

test("a moment opens the speech line that covers that time", () => {
  const spans = [
    { id: "a", kind: "speech", start_ms: 0, end_ms: 4000, raw_text: "one", text: "one", coarse: false, overlap: false, session_id: null, seam: false, speaker_hypothesis_id: "spk_0", speaker_label: null, speaker_identity: null },
    { id: "b", kind: "speech", start_ms: 5000, end_ms: 9000, raw_text: "two", text: "two", coarse: false, overlap: false, session_id: null, seam: false, speaker_hypothesis_id: "spk_1", speaker_label: null, speaker_identity: null },
  ];
  assert.equal(spanAt(spans, 5000)?.id, "b");
  assert.equal(spanAt(spans, 1200)?.id, "a");
  assert.equal(spanAt(spans, 4500), null);
});

test("read_graph carries the transcript source; playback stays empty and captions null when timings are estimated", () => {
  const page = parseGraph(
    {
      graph: {
        spans: [],
        source: { ...TRANSCRIPT, timings: "estimated" },
        model_provider: "bedrock",
        playback: "",
        captions: null,
      },
    },
    "M3",
  );
  assert.equal(page.source?.timings, "estimated");
  assert.equal(page.modelProvider, "bedrock");
  assert.deepEqual(page.playback, { original: "", burned: "", sidecar: "" });
  assert.equal(page.captions, "");
});

test("a recording graph has no source, and an empty graph reads as a recording", () => {
  const page = parseGraph({ graph: { spans: [], playback: { original: "https://media.example/a.mp4" } } }, "M4");
  assert.equal(page.source, null);
  assert.equal(page.modelProvider, null);
  assert.equal(emptyGraph().source, null);
});

test("merging pages keeps the source and provider that any page carried", () => {
  const first = parseGraph({ graph: { source: TRANSCRIPT, model_provider: "nim" } }, "M5");
  const later = parseGraph({ graph: { spans: [] } }, "M5");
  const merged = mergeGraph(first, later);
  assert.equal(merged.source?.format, "SRT");
  assert.equal(merged.modelProvider, "nim");
  assert.equal(mergeGraph(emptyGraph(), later).source, null);
});

test("the transcript notice names the format, speakers and words", () => {
  const source = parseSource(TRANSCRIPT) as MeetingSource;
  assert.deepEqual(transcriptNotice(source), { line: "Transcript · SRT · 5 speakers · 4,210 words", estimate: null });
});

test("the notice says when times are estimated, and reads singular counts correctly", () => {
  const source = parseSource({ ...TRANSCRIPT, timings: "estimated", speakers: 1, words: 1 }) as MeetingSource;
  assert.deepEqual(transcriptNotice(source), {
    line: "Transcript · SRT · 1 speaker · 1 word",
    estimate: "Times are estimated from word count.",
  });
});

test("the notice leaves out a format or counts that are not known", () => {
  const source = parseSource({ kind: "transcript" }) as MeetingSource;
  assert.deepEqual(transcriptNotice(source), { line: "Transcript", estimate: null });
});

test("progress steps read a transcript instead of transcribing a recording", async () => {
  const { analysisStepIndex, analysisStepLabels, friendlyError } = await import("@/lib/present");
  assert.equal(analysisStepLabels(true)[0], "Reading the transcript");
  assert.equal(analysisStepLabels(false)[0], "Transcribing the recording");
  assert.equal(analysisStepIndex("Fetching the transcript"), 0);
  assert.equal(analysisStepIndex("Reading the transcript"), 0);
  assert.equal(friendlyError("This PDF is password-protected."), "This PDF is password-protected.");
  assert.equal(friendlyError("boom"), "Something went wrong. Please try again.");
});

test("every stage message the worker sends lands on a step", async () => {
  const { analysisStepIndex } = await import("@/lib/present");
  const stages: [string, number][] = [
    ["Reading the transcript", 0],
    ["Compacting transcript spans", 1],
    ["Extracting claims from the transcript", 1],
    ["Checking transcript coverage", 2],
    ["Analyzing all ten evidence lenses", 3],
    ["Building the evidence-backed brief", 3],
    ["Summarizing the available evidence", 3],
    ["Extracting and grounding follow-up actions", 3],
    ["Writing the walkaway: summary, decisions, actions and topics", 3],
    ["Building charts and checking publish readiness", 4],
  ];
  for (const [message, step] of stages) assert.equal(analysisStepIndex(message), step, message);
});

test("a transcript meeting never says recording or video where it means the file", async () => {
  const { wordForTranscript } = await import("@/lib/present");
  assert.equal(wordForTranscript("Built from 9 confirmed statements in the recording."), "Built from 9 confirmed statements in the transcript.");
  assert.equal(wordForTranscript("Heard in the recording"), "Said in the transcript");
  assert.equal(wordForTranscript("No speech was found in this recording."), "No speech was found in this transcript.");
  assert.match(wordForTranscript("Speakers are told apart automatically, using the video when it shows names. Use the pencil."), /^Speakers are named as the file names them\. Use/);
});

test("notes about unread video frames are kept across graph pages", () => {
  const note = "3 video frames could not be read, so on-screen text and names may be missing for those moments.";
  const first = parseGraph({ graph: { spans: [], visual_notes: [note, ""] } }, "M5");
  assert.deepEqual(first.visualNotes, [note]);
  const merged = mergeGraph(first, parseGraph({ graph: { spans: [] } }, "M5"));
  assert.deepEqual(merged.visualNotes, [note]);
  assert.deepEqual(emptyGraph().visualNotes, []);
});
