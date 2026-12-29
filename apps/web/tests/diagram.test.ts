import assert from "node:assert/strict";
import test from "node:test";
import { JSDOM } from "jsdom";
import { isDrawable } from "@/lib/diagram";
import { sanitizeSvg } from "@/lib/svg";

const page = new JSDOM("<!doctype html><html><body></body></html>");
Object.assign(globalThis, {
  window: page.window,
  document: page.window.document,
  DOMParser: page.window.DOMParser,
  XMLSerializer: page.window.XMLSerializer,
  Node: page.window.Node,
});

test("only a flowchart or a sequence diagram is handed to the renderer", () => {
  for (const fine of ["flowchart TD\n A --> B", "graph LR\n A --> B", "  sequenceDiagram\n A->>B: hi", "flowchart\tTD"]) assert.equal(isDrawable(fine), true, fine);
  for (const refused of ["", "   ", "gantt\n x", "xychart-beta\n bar [1]", "radar-beta\n axis a", "architecture-beta\n group g(cloud)[G]", "classDiagram\n A <|-- B",
    "stateDiagram-v2\n [*] --> A", "%% flowchart\ngantt", "flowchartTD", "Flowchart TD"]) assert.equal(isDrawable(refused), false, refused);
});

test("a drawn diagram cannot keep a script, a javascript link, or an onclick setter", () => {
  const dirty = `<svg xmlns="http://www.w3.org/2000/svg"><set attributeName="onclick" to="alert(1)"/><a href="javascript:alert(1)"><text>Ship</text></a><script>alert(1)</script><path d="M0 0"/></svg>`;
  const clean = sanitizeSvg(dirty);
  assert.match(clean, /<svg/i);
  assert.match(clean, /Ship/);
  assert.match(clean, /<path/i);
  assert.equal(clean.toLowerCase().includes("<script"), false);
  assert.equal(clean.toLowerCase().includes("javascript:"), false);
  assert.equal(clean.toLowerCase().includes("<set"), false);
  assert.equal(clean.toLowerCase().includes("onclick"), false);
});
