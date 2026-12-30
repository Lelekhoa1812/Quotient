export const RECORDING_LOAD_FAILED = "The recording could not be loaded.";

/** Empty-player copy. A meeting that is still opening is not a missing recording. */
export function emptyPlayerMessage(input: {
  loading: boolean;
  resolving: boolean;
  status: string;
  note: string;
}): string {
  // Bugs vs Fixes
  // Bug: After the meeting loads, the player still has no media URL, so a leftover empty-source note says the recording is missing.
  // Fix: Keep the loading sentence until the playback URL is resolved.
  // Bugs vs Fixes
  // Bug: When fetching the playback link failed, the link stayed unresolved, so the player said "Loading" for good.
  // Fix: Say the fetch failed. Any other note is left over from before the link existed and stays behind "Loading".
  if (!input.loading && input.note === RECORDING_LOAD_FAILED) return input.note;
  if (input.loading || input.resolving) return "Loading the recording…";
  if (input.status === "queued" || input.status === "working") {
    return "The recording can be played once the analysis has finished.";
  }
  if (input.status === "failed" || input.status === "cancelled") {
    return "There is no playable recording for this meeting.";
  }
  return input.note || "Loading the recording…";
}
