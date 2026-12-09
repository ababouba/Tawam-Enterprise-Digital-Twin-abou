/* Parse every browser module the way a browser does.
 * SPDX-License-Identifier: Apache-2.0
 *
 * Node's own parser and the browser's disagree on a few template-literal edge cases, and
 * `node --check` was happy with files that Chromium refused to run. This script imports
 * each module with a real `import()`, which is the same parse a browser performs, and
 * reports anything that is not the expected "no DOM here" failure.
 *
 *   node scripts/check-web.mjs
 */
import { readdirSync } from "node:fs";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";

const files = [
  ...readdirSync("web/assets").filter((f) => f.endsWith(".js")).map((f) => `web/assets/${f}`),
  ...readdirSync("web/assets/views").filter((f) => f.endsWith(".js"))
    .map((f) => `web/assets/views/${f}`),
];

let failures = 0;
for (const file of files) {
  try {
    await import(pathToFileURL(resolve(file)).href);
  } catch (error) {
    const message = String(error.message);
    // A module that needs a DOM cannot be imported here; that is not a syntax problem.
    if (/document is not defined|window is not defined|is not defined/.test(message)) continue;
    failures += 1;
    console.error(`${file}: ${message}`);
  }
}
console.log(failures === 0 ? `web modules parse cleanly (${files.length} files)` : `${failures} module(s) failed`);
process.exit(failures === 0 ? 0 : 1);
