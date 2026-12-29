import assert from "node:assert/strict";
import test from "node:test";
import { emptyPlayerMessage } from "@/lib/player";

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
