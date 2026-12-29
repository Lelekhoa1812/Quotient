/**
 * Bugs vs Fixes
 * Bug: The hand-written SVG filter kept `<set attributeName="onclick">`, so a
 * drawn diagram could install a click handler after it was inserted.
 * Fix: Run the markup through DOMPurify with the SVG profile and drop anything
 * that is not a cleaned SVG.
 */
import DOMPurify from "dompurify";

export function sanitizeSvg(svg: string): string {
  const purify = DOMPurify(window);
  const clean = purify.sanitize(svg, {
    USE_PROFILES: { svg: true, svgFilters: true },
    FORBID_TAGS: ["foreignObject", "script"],
  });
  return /<svg[\s>]/i.test(clean) ? clean : "";
}
