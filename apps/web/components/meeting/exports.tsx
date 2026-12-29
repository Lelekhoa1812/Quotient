"use client";

/**
 * Motivation vs Logic
 * Motivation: Exports are MCP resources on the meeting, not a download API.
 * Logic: Each artifact calls resources/read on its quotient URI and saves the
 * blob the server returned.
 */
import { useState } from "react";
import { Download } from "lucide-react";
import { mcp } from "@/lib/mcp/client";
import { unevaluatedNote } from "@/lib/insights";
import { exportLabel, friendlyError } from "@/lib/present";
import type { Dimension, ExportArtifact } from "@/lib/types";

const CANONICAL: ExportArtifact[] = [
  ["brief.pdf", "PDF"],
  ["captions.vtt", "Captions"],
  ["captions.srt", "Captions SRT"],
  ["burned.mp4", "Captioned video"],
  ["brief.html", "HTML"],
  ["actions.csv", "Actions CSV"],
  ["actions.xlsx", "Actions XLSX"],
  ["graph.json", "JSON graph"],
].map(([name, label]) => ({ name, label, mime_type: "", uri: "" }));

export function Exports({ meetingId, artifacts, renderedReady, notEvaluated = [] }: { meetingId: string; artifacts: ExportArtifact[]; renderedReady: boolean; notEvaluated?: Dimension[] }) {
  const supplied = new Map(artifacts.map((item) => [item.name, item]));
  const rows = CANONICAL.map((item) => supplied.get(item.name) ?? {
    ...item,
    uri: `quotient://meetings/${meetingId}/exports/${item.name}`,
  });
  for (const extra of artifacts) {
    if (!rows.some((item) => item.name === extra.name)) rows.push(extra);
  }
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState("");

  async function download(artifact: ExportArtifact) {
    setBusy(artifact.name);
    setMessage("");
    try {
      const body = await mcp.readResource(artifact.uri);
      if (!body.href && !body.blob) throw new Error("This file is not ready yet.");
      if (body.href) {
        const anchor = document.createElement("a");
        anchor.href = body.href;
        anchor.download = body.filename;
        anchor.rel = "noopener";
        anchor.click();
      } else if (body.blob) {
        const url = URL.createObjectURL(body.blob);
        const anchor = document.createElement("a");
        anchor.href = url;
        anchor.download = body.filename || artifact.name;
        anchor.click();
        URL.revokeObjectURL(url);
      }
      setMessage(`${exportLabel(artifact.name, artifact.label)} downloaded`);
    } catch (error) {
      setMessage(friendlyError(error instanceof Error ? error.message : null, "That file isn't ready yet. Try again in a moment."));
    } finally {
      setBusy("");
    }
  }

  return (
    <section>
      <h2>Downloads</h2>
      <p className="q-lede">Take the brief, actions, captions or the full data with you.</p>
      {/* Bugs vs Fixes
          Bug: Downloads offered the brief without naming lenses the analysis did not finish, so a reader could take the files as if those topics were checked.
          Fix: Show the same not-analysed note Overview, Insights and Evidence already use. */}
      {unevaluatedNote(notEvaluated) ? <p className="q-faint">{unevaluatedNote(notEvaluated)}</p> : null}
      <div className="q-exports">
        {rows.map((artifact) => {
          // The captioned video is rendered separately; until it exists a button could only fail.
          if (artifact.name === "burned.mp4" && !renderedReady) return null;
          return (
            <button
              key={artifact.name}
              className="q-btn"
              type="button"
              disabled={busy === artifact.name}
              onClick={() => void download(artifact)}
            >
              <Download size={16} aria-hidden="true" />
              {exportLabel(artifact.name, artifact.label)}
            </button>
          );
        })}
      </div>
      {!renderedReady ? <p className="q-muted">A video with captions burned in is not available for this meeting yet.</p> : null}
      {message ? <p role="status">{message}</p> : null}
    </section>
  );
}
