# ADR 0004 — A browser UI with no build step

- **Status:** accepted
- **Date:** 2026-12-05
- **Context:** The deliverable has to run in a browser from a clean checkout, on a machine with
  no Node toolchain, no package registry access and no CDN reachable from the preview sandbox.

## Decision

The UI is plain ES modules served by the same FastAPI process that serves the API:

- No bundler, no transpiler, no framework. `web/index.html` loads `web/assets/app.js` as a
  module and the hash router does the rest.
- No external stylesheet, font, script or image. Everything is inline CSS, inline SVG and system
  fonts, so the page works inside a sandboxed iframe with no network and equally well on a
  server with no outbound access.
- State lives in one small store (`store.js`); views are pure functions from state to markup;
  one delegated `click`/`change` listener dispatches `data-action` to the active view. A view
  never attaches its own listeners, so a re-render cannot leak handlers.
- A single `EventSource` subscribes to `/api/stream` and marks state stale; rendering is
  debounced. The stream is a hint, never a source of truth — the UI re-reads the REST endpoints.

## Consequences

- `node scripts/check-web.mjs` imports every module with a browser-grade parser. This exists
  because `node --check` accepted files that Chromium refused to run; the check is now the same
  parse the browser performs, and it is run before every commit.
- A table cell is either a string (escaped) or `cell(html)` for markup the caller already
  escaped. Being strict here caught real defects where escaped markup was rendering as visible
  `<span>` text, and the browser driver now asserts that no markup leaks into visible text on
  any route.
- The UI has no type system; it is kept small and is verified by driving it in a real browser.
