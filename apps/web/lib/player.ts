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
  if (input.loading || input.resolving) return "Loading the recording…";
  if (input.status === "queued" || input.status === "working") {
    return "The recording can be played once the analysis has finished.";
  }
  if (input.status === "failed" || input.status === "cancelled") {
    return "There is no playable recording for this meeting.";
  }
  return input.note || "Loading the recording…";
}
