// Bring-your-own-key scenario, run by byok.sh (TEST_EMAIL / TEST_PASSWORD of a confirmed account).
import { chromium } from "playwright";
import fs from "node:fs";

const base = (process.argv[2] || "https://by-eureka.org").replace(/\/+$/, "");
const SB_URL = "https://oqbbhjzhxcjpbaajvvzn.supabase.co", SB_REF = "oqbbhjzhxcjpbaajvvzn";
const SB_KEY = "sb_publishable_j4JNxDDrMcRM0n7bqa2cdA_gKMV-uW5";
const out = new URL("./out/byok/", import.meta.url).pathname;
fs.mkdirSync(out, { recursive: true });
const failures = [];
const expect = (cond, msg) => { if (!cond) { failures.push(msg); console.log("FAIL", msg); } else console.log("ok  ", msg); };
const shot = (name) => page.screenshot({ path: `${out}/${name}.png`, fullPage: true });

const r = await fetch(`${SB_URL}/auth/v1/token?grant_type=password`, { method: "POST",
    headers: { apikey: SB_KEY, "Content-Type": "application/json" }, body: JSON.stringify({ email: process.env.TEST_EMAIL, password: process.env.TEST_PASSWORD }) });
const session = await r.json();
if (!session.access_token) { console.log("sign-in failed", session); process.exit(2); }
const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 1400, height: 1000 } });
await ctx.addInitScript(([k, v]) => localStorage.setItem(k, v), [`sb-${SB_REF}-auth-token`, JSON.stringify(session)]);
const page = await ctx.newPage();
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));
page.on("console", (m) => { if (m.type() === "error") pageErrors.push(m.text()); });
page.on("response", async (res) => { if (res.status() >= 400) pageErrors.push(`${res.status()} ${res.request().method()} ${res.url().slice(0, 160)} :: ${(await res.text().catch(() => "")).slice(0, 300)}`); });

// The status bar on /app/prove: prover state and "no key of your own".
await page.goto(`${base}/app/prove`, { waitUntil: "networkidle" });
const bar = page.getByRole("status", { name: "Prover status" });
await bar.waitFor({ timeout: 10000 });
await page.waitForTimeout(1500);
let text = await bar.innerText();
expect(/VISTA (online|offline)|Sandbox pool|Prover/.test(text), `status bar reports the prover (${JSON.stringify(text.slice(0, 80))})`);
expect(/no key of your own/.test(text), "status bar says no key is set up yet");
const offline = /VISTA offline/.test(text);
const poolDown = /Sandbox pool unreachable/.test(text);
await shot("prove-before");

// Add a key: the spend limit is required; a fake key is enough for the routing test.
await bar.getByRole("button", { name: /Add your DeepSeek key/ }).click();
const panel = page.getByRole("region", { name: /Your own model key/ });
await panel.waitFor({ timeout: 5000 });
await panel.getByLabel(/DeepSeek API key/).fill("sk-eureka-browser-test-0000000000000000");
await panel.getByLabel(/Spend limit/).fill("1");
await panel.getByLabel(/Use my key/).selectOption("offline");
await panel.getByRole("button", { name: /Save key/ }).click();
await page.waitForTimeout(2000);
await shot("key-saved");
text = await bar.innerText();
expect(/your DeepSeek key/.test(text) && /\$0\.00 of \$1\.00/.test(text), `status bar shows the key and its budget (${JSON.stringify(text.slice(0, 160))})`);
expect(/…0000/.test(await panel.innerText()), "panel shows the key hint, not the key");
const keyLeak = await page.evaluate(async () => {
    // The browser must not be able to read the key back.
    const s = JSON.parse(localStorage.getItem("sb-oqbbhjzhxcjpbaajvvzn-auth-token"));
    const r = await fetch("https://oqbbhjzhxcjpbaajvvzn.supabase.co/rest/v1/model_keys?select=api_key", { headers: { apikey: "sb_publishable_j4JNxDDrMcRM0n7bqa2cdA_gKMV-uW5", Authorization: `Bearer ${s.access_token}` } });
    return { status: r.status, body: (await r.text()).slice(0, 200) };
});
expect(keyLeak.status >= 400 || !keyLeak.body.includes("sk-eureka"), `the key column is not readable by the user (HTTP ${keyLeak.status}: ${keyLeak.body.slice(0, 80)})`);

// Submit a job. Offline: it must run on the user's key.
await page.getByRole("button", { name: /Load an example/ }).click();
await page.waitForTimeout(500);
await page.getByRole("button", { name: /^Prove with Eureka$/ }).click();
await page.waitForTimeout(2500);
text = await page.locator("body").innerText();
const open = !/Submissions aren't open/.test(text);
expect(/Queued/.test(text) || !open, `job submitted (${open ? "queued" : "submissions closed for this account"})`);
await shot("job-queued");
if (open && poolDown) {
    // Jobs are held while the sandboxes cannot be reached; the bar must say so.
    expect(/Queued/.test(await page.locator("body").innerText()), "the job waits in the queue while the sandbox pool is unreachable");
    console.log("skip: job routing not exercised (sandbox pool unreachable)");
} else if (open && offline) {
    const deadline = Date.now() + 9 * 60 * 1000;
    let row = "";
    while (Date.now() < deadline) {
        row = await page.locator("li", { hasText: /your DeepSeek key/ }).first().innerText().catch(() => "");
        if (/No proof found|Proved/.test(row)) break;
        await page.waitForTimeout(10000);
    }
    expect(/your DeepSeek key/.test(row), `the job ran on the user's key (${JSON.stringify(row.slice(0, 120))})`);
    expect(/No proof found|Proved/.test(row), "the job finished within 9 minutes");
    expect(/\d+ in .* \d+ out/.test(row.replace(/\n/g, " ")), `the job reports its tokens (${JSON.stringify(row.replace(/\n/g, " ").slice(0, 200))})`);
    await page.locator("li", { hasText: /your DeepSeek key/ }).first().getByRole("button").first().click();
    await page.waitForTimeout(500);
    await shot("job-finished");
    // "Manage key" toggles the panel; open it only if it is not already on the page.
    if (await page.getByRole("region", { name: /Your own model key/ }).count() === 0) {
        await page.getByRole("status", { name: "Prover status" }).getByRole("button", { name: /Manage key/ }).click();
    }
    await page.waitForTimeout(1500);
    const panelText = await page.getByRole("region", { name: /Your own model key/ }).innerText().catch(() => "");
    expect(/1 job/.test(panelText), `the key's counters updated (${JSON.stringify(panelText.slice(0, 200))})`);
    await shot("key-after-job");
} else {
    console.log("skip: job routing not exercised (open:", open, "offline:", offline, ")");
}

// /app/status shows the prover card.
await page.goto(`${base}/app/status`, { waitUntil: "networkidle" });
await page.waitForTimeout(1500);
expect(/VISTA (online|offline)|Sandbox pool unreachable/.test(await page.locator("body").innerText()), "status page has the prover card");
await shot("status");

// Remove the key.
await page.goto(`${base}/app/prove`, { waitUntil: "networkidle" });
await page.waitForTimeout(1500);
page.on("dialog", (d) => d.accept());
if (await page.getByRole("region", { name: /Your own model key/ }).count() === 0) {
    await page.getByRole("status", { name: "Prover status" }).getByRole("button", { name: /Manage key/ }).click();
}
await page.getByRole("region", { name: /Your own model key/ }).getByRole("button", { name: /Remove key/ }).click();
await page.waitForTimeout(2000);
expect(/no key of your own/.test(await page.getByRole("status", { name: "Prover status" }).innerText()), "key removed");

await browser.close();
// The deliberate api_key read above is expected to be refused.
const real = pageErrors.filter((e) => !/favicon|401 .*deepseek|model_keys\?select=api_key|Failed to load resource: the server responded with a status of 403/.test(e));
if (real.length) console.log("page errors:\n" + real.join("\n"));
expect(real.length === 0, "no page errors");
console.log(failures.length ? `${failures.length} failure(s)` : "all byok checks passed");
process.exit(failures.length ? 1 : 0);
