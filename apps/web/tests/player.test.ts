import assert from "node:assert/strict";
import test from "node:test";
import { RECORDING_LOAD_FAILED, emptyPlayerMessage } from "@/lib/player";

test("a meeting that is still opening the recording does not say playback is missing", () => {
  assert.equal(
    emptyPlayerMessage({
      loading: false,
      resolving: true,
      status: "needs_review",
      note: "The recording isn't available for playback.",
    }),
    "Loading the recording…",
  );
  assert.equal(
    emptyPlayerMessage({
      loading: true,
      resolving: false,
      status: "",
      note: "The recording isn't available for playback.",
    }),
    "Loading the recording…",
  );
});

test("a finished meeting with no media still says the recording is unavailable", () => {
  assert.equal(
    emptyPlayerMessage({
      loading: false,
      resolving: false,
      status: "needs_review",
      note: "The recording isn't available for playback.",
    }),
    "The recording isn't available for playback.",
  );
});

test("a failed fetch of the playback link says so instead of loading for good", () => {
  assert.equal(
    emptyPlayerMessage({ loading: false, resolving: true, status: "needs_review", note: RECORDING_LOAD_FAILED }),
    RECORDING_LOAD_FAILED,
  );
});

test("a meeting still being analysed says when the recording can be played", () => {
  assert.equal(
    emptyPlayerMessage({ loading: false, resolving: true, status: "working", note: RECORDING_LOAD_FAILED }),
    "The recording can be played once the analysis has finished.",
  );
});
