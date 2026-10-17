// Real-browser check of the live portal, run inside the Playwright image on this machine:
//
//   tests/browser/run.sh [https://by-eureka.org]
//
// Opens the workbench, types a Lean abbreviation, runs Check, and visits every page, taking
// screenshots into tests/browser/out/. Exits non-zero on the first failed expectation or any
// uncaught page error. Anonymous only (no sign-in), so history/files/projects show their
// empty or sign-in states.
import { chromium } from "playwright";
import fs from "node:fs";

const base = (process.argv[2] || "https://by-eureka.org").replace(/\/+$/, "");
const out = new URL("./out/", import.meta.url).pathname;
fs.mkdirSync(out, { recursive: true });
const failures = [];
const expect = (cond, msg) => { if (!cond) { failures.push(msg); console.log("FAIL", msg); } else console.log("ok  ", msg); };

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1400, height: 900 } });
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error") pageErrors.push(m.text()); });

// Workbench: editor present, abbreviation converts, Check runs and renders a result.
await page.goto(`${base}/app/`, { waitUntil: "networkidle" });
await page.screenshot({ path: `${out}/workbench.png` });
const editor = page.locator(".cm-content");
expect(await editor.count() > 0, "workbench shows a CodeMirror editor");
await editor.first().click();
await page.keyboard.press("Control+A");
await page.keyboard.type("theorem t (a b : Nat) : a + b = b + a := by omega\n#check \\alpha ");
const text = await editor.first().innerText();
expect(text.includes("α"), `\\alpha became α (editor text: ${JSON.stringify(text.slice(-40))})`);
await page.keyboard.press("Control+Enter");
const result = page.locator("text=/okay|Lean messages|No goals|error/i").first();
await result.waitFor({ timeout: 120000 }).catch(() => {});
await page.screenshot({ path: `${out}/workbench-after-check.png` });
expect(await page.locator("text=/okay|✓|✗/").count() > 0, "a result status rendered after Check");

// Every route renders without page errors.
for (const route of ["prove", "runs", "proofs", "files", "projects", "environments", "docs", "docs/setup/quickstart", "status", "api", "signin"]) {
    const before = pageErrors.length;
    await page.goto(`${base}/app/${route}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(500);
    await page.screenshot({ path: `${out}/${route.replace(/\//g, "-")}.png` });
    const body = await page.locator("body").innerText();
    expect(body.length > 200 && !/Not found|404/i.test(body.slice(0, 400)), `/app/${route} renders content`);
    expect(pageErrors.length === before, `/app/${route} has no page errors`);
}
expect((await page.goto(`${base}/tools/runs`)).url().includes("/app/runs"), "/tools/* redirects to /app/*");

await browser.close();
if (pageErrors.length) console.log("page errors:\n" + pageErrors.join("\n"));
console.log(failures.length ? `${failures.length} failure(s)` : "all browser checks passed");
process.exit(failures.length ? 1 : 0);
