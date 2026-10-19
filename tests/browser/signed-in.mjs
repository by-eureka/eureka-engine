// Signed-in scenario, run by signed-in.sh (needs TEST_EMAIL / TEST_PASSWORD of a confirmed account).
// Signs in through the password grant and injects the session the way supabase-js stores it, so the
// portal starts signed in; then exercises what needs an account.
import { chromium } from "playwright";
import fs from "node:fs";

const base = (process.argv[2] || "https://by-eureka.org").replace(/\/+$/, "");
const SB_URL = "https://oqbbhjzhxcjpbaajvvzn.supabase.co", SB_REF = "oqbbhjzhxcjpbaajvvzn";
const SB_KEY = "sb_publishable_j4JNxDDrMcRM0n7bqa2cdA_gKMV-uW5";
const out = new URL("./out/signed-in/", import.meta.url).pathname;
fs.mkdirSync(out, { recursive: true });
const failures = [];
const expect = (cond, msg) => { if (!cond) { failures.push(msg); console.log("FAIL", msg); } else console.log("ok  ", msg); };
const shot = (name) => page.screenshot({ path: `${out}/${name}.png` });

const r = await fetch(`${SB_URL}/auth/v1/token?grant_type=password`, { method: "POST",
    headers: { apikey: SB_KEY, "Content-Type": "application/json" },
    body: JSON.stringify({ email: process.env.TEST_EMAIL, password: process.env.TEST_PASSWORD }) });
const session = await r.json();
if (!session.access_token) { console.log("sign-in failed", session); process.exit(2); }

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
await ctx.addInitScript(([k, v]) => localStorage.setItem(k, v), [`sb-${SB_REF}-auth-token`, JSON.stringify(session)]);
const page = await ctx.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error") pageErrors.push(m.text()); });
page.on("response", async (res) => { if (res.status() >= 400) pageErrors.push(`${res.status()} ${res.request().method()} ${res.url().slice(0, 160)} :: ${(await res.text().catch(() => "")).slice(0, 300)}`); });
const stamp = Date.now().toString(36);

// Workbench as a signed-in user: no "Sign in" button; run a check; save the file by name.
await page.goto(`${base}/app/`, { waitUntil: "networkidle" });
await page.waitForTimeout(800);
expect(await page.getByRole("button", { name: /^Sign in$/ }).count() === 0 && await page.getByRole("link", { name: /^Sign in$/ }).count() === 0, "top bar shows the account, not Sign in");
const editor = page.locator(".cm-content").first();
await editor.click();
await page.keyboard.press("Control+A");
await page.keyboard.type(`theorem demo_${stamp} (a b : Nat) : a + b = b + a := by omega\n`);
await page.keyboard.press("Control+Enter");
await page.locator("text=/Running check/").first().waitFor({ timeout: 10000 }).catch(() => {});
await page.locator("text=/Running check/").first().waitFor({ state: "detached", timeout: 180000 }).catch(() => {});
expect(/okay:\s*true/i.test(await page.locator("body").innerText()), "check succeeds for the signed-in user");
await page.keyboard.press("Control+s");
const dialog = page.getByRole("dialog");
await dialog.waitFor({ timeout: 5000 }).catch(() => {});
expect(await dialog.count() > 0, "Ctrl+S opens the Save dialog");
await shot("save-dialog");
const nameBox = dialog.getByRole("textbox").first();
await nameBox.fill(`Demo ${stamp}`);
await dialog.getByRole("button", { name: /save/i }).first().click();
await page.waitForTimeout(1500);
await shot("saved");
expect((await page.locator("body").innerText()).includes(`Demo ${stamp}`), "file name shows after saving");

// Files, Runs, Proofs, API, Projects reflect the account.
await page.goto(`${base}/app/files`, { waitUntil: "networkidle" }); await page.waitForTimeout(800); await shot("files");
expect((await page.locator("body").innerText()).includes(`Demo ${stamp}`), "Files lists the saved file");
await page.goto(`${base}/app/runs`, { waitUntil: "networkidle" }); await page.waitForTimeout(1200); await shot("runs");
expect(/check/.test(await page.locator("body").innerText()) && /okay|✓/.test(await page.locator("body").innerText()), "Runs lists the check run");
await page.goto(`${base}/app/api`, { waitUntil: "networkidle" }); await page.waitForTimeout(800); await shot("api");
expect(!/sign in to/i.test((await page.locator("body").innerText()).slice(0, 300)), "API page is open for the account");
await page.goto(`${base}/app/projects`, { waitUntil: "networkidle" }); await page.waitForTimeout(800);
const newProject = page.getByRole("button", { name: /new project/i }).first();
expect(await newProject.count() > 0, "Projects offers New project");
if (await newProject.count()) {
    await newProject.click();
    const d = page.getByRole("dialog");
    await d.waitFor({ timeout: 5000 }).catch(() => {});
    await d.getByRole("textbox").first().fill(`Project ${stamp}`);
    const fileToggle = d.getByText(`Demo ${stamp}`).first();
    if (await fileToggle.count()) await fileToggle.click();
    await shot("project-dialog");
    await d.getByRole("button", { name: /create|save/i }).first().click();
    await page.waitForTimeout(1500);
    await shot("projects");
    expect((await page.locator("body").innerText()).includes(`Project ${stamp}`), "the project appears in the list");
}

await shot("end");
await browser.close();
if (pageErrors.length) console.log("page errors:\n" + pageErrors.join("\n"));
console.log(failures.length ? `${failures.length} failure(s)` : "all signed-in checks passed");
process.exit(failures.length ? 1 : 0);
