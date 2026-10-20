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
let page;
const shot = (name, p = page) => p.screenshot({ path: `${out}/${name}.png` });

async function signIn(email, password) {
    const r = await fetch(`${SB_URL}/auth/v1/token?grant_type=password`, { method: "POST",
        headers: { apikey: SB_KEY, "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) });
    const session = await r.json();
    if (!session.access_token) { console.log("sign-in failed", session); process.exit(2); }
    return session;
}
const browser = await chromium.launch();
const pageErrors = [];
async function newPage(session) {
    const ctx = await browser.newContext({ viewport: { width: 1400, height: 900 } });
    await ctx.addInitScript(([k, v]) => localStorage.setItem(k, v), [`sb-${SB_REF}-auth-token`, JSON.stringify(session)]);
    const p = await ctx.newPage();
    p.on("pageerror", (e) => pageErrors.push(String(e)));
    p.on("console", (m) => { if (m.type() === "error") pageErrors.push(m.text()); });
    p.on("response", async (res) => { if (res.status() >= 400) pageErrors.push(`${res.status()} ${res.request().method()} ${res.url().slice(0, 160)} :: ${(await res.text().catch(() => "")).slice(0, 300)}`); });
    return p;
}
page = await newPage(await signIn(process.env.TEST_EMAIL, process.env.TEST_PASSWORD));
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
    const row = d.locator("label, li, div").filter({ hasText: `Demo ${stamp}` }).last();
    const box = row.getByRole("checkbox").first();
    if (await box.count()) await box.check(); else await d.getByText(`Demo ${stamp}`).first().click();
    expect(/1 chosen/i.test(await d.innerText()), "the file is chosen in the project dialog");
    await shot("project-dialog");
    await d.getByRole("button", { name: /create|save/i }).first().click();
    await page.waitForTimeout(1500);
    await shot("projects");
    expect((await page.locator("body").innerText()).includes(`Project ${stamp}`), "the project appears in the list");
}

// Multi-file workbench: the Explorer shows the project; add a second file from the project's
// menu, edit it, save, switch tabs; the first file keeps its own text.
if ((await page.locator("body").innerText()).includes(`Project ${stamp}`)) {
    const href = await page.getByRole("link", { name: `Project ${stamp}` }).first().getAttribute("href");
    const pid = (href || "").split("/").pop();
    await page.goto(`${base}/app/?project=${pid}`, { waitUntil: "networkidle" });
    await page.waitForTimeout(2000);
    const toggle = page.locator('button[aria-label="Toggle Explorer"]');
    if ((await toggle.getAttribute("aria-pressed")) !== "true") await toggle.click();
    await page.waitForTimeout(500);
    await shot("workbench-project");
    const explorer = page.locator('nav[aria-label="Explorer"]');
    expect(await explorer.count() > 0, "Explorer panel is shown");
    const projectRow = explorer.locator(`[role=treeitem][data-project-id="${pid}"]:not([data-file-id])`).first();
    expect(await projectRow.count() > 0, "Explorer lists the project");
    if ((await projectRow.getAttribute("aria-expanded")) !== "true") await projectRow.locator("> button").first().click();
    await page.waitForTimeout(500);
    expect((await explorer.innerText()).includes(`Demo ${stamp}`), "the project's file is in the tree");
    expect((await page.locator('[role=tablist][aria-label="Open files"] [role=tab]').count()) >= 1, "the first file is open as a tab");
    await projectRow.hover();
    await page.locator(`button[aria-label="Actions for project Project ${stamp}"]`).first().click();
    await page.getByRole("menuitem", { name: /new file in project/i }).click();
    const d = page.getByRole("dialog", { name: /new file in/i });
    await d.waitFor({ timeout: 5000 });
    await d.getByRole("textbox").first().fill(`Lemmas/Second ${stamp}.lean`);
    await d.getByRole("button", { name: "Create" }).click();
    await page.waitForTimeout(2000);
    const tabs = page.locator('[role=tablist][aria-label="Open files"] [role=tab]');
    expect(await tabs.count() >= 2, `two tabs are open (found ${await tabs.count()})`);
    await page.locator(".cm-content").first().click();
    await page.keyboard.press("Control+End");
    await page.keyboard.type(`\ntheorem second_${stamp} : 2 = 2 := rfl\n`);
    await page.waitForTimeout(300);
    expect(await page.locator('[role=tab][aria-selected="true"] [aria-label="unsaved"]').count() > 0, "the edited tab shows the unsaved dot");
    await page.keyboard.press("Control+s");
    await page.waitForTimeout(2000);
    expect(await page.locator('[role=tab][aria-selected="true"] [aria-label="unsaved"]').count() === 0, "Ctrl+S saves the existing file (no unsaved dot)");
    await shot("workbench-two-tabs");
    await page.keyboard.press("Alt+ArrowLeft");
    await page.waitForTimeout(600);
    const editorText = await page.locator(".cm-content").first().innerText();
    expect(editorText.includes(`demo_${stamp}`), "Alt+Left switches to the first file with its own text");
    await shot("workbench-switched");
    expect((await explorer.innerText()).includes(`Second ${stamp}.lean`), "Explorer lists the new file under its folder");
    await page.goto(`${base}/app/projects`, { waitUntil: "networkidle" });
    await page.waitForTimeout(1000);
}

// Collaboration: owner analyzes the project and invites a collaborator; the collaborator sees it,
// claims the theorem and leaves a note; the owner sees both in the activity feed.
const body = () => page.locator("body").innerText();
if (process.env.TEST_EMAIL2 && (await body()).includes(`Project ${stamp}`)) {
    await page.getByRole("link", { name: `Project ${stamp}` }).first().click();
    await page.waitForTimeout(1200);
    const analyze = page.getByRole("button", { name: /analy[sz]e/i }).first();
    expect(await analyze.count() > 0, "project page offers Analyze");
    await analyze.click();
    await page.locator(`text=demo_${stamp}`).first().waitFor({ timeout: 180000 }).catch(() => {});
    await shot("project-analyzed");
    expect((await body()).includes(`demo_${stamp}`), "analysis lists the theorem");
    await page.getByRole("tab", { name: /people/i }).or(page.getByRole("button", { name: /^people/i })).first().click().catch(() => {});
    await page.waitForTimeout(500);
    const inviteBox = page.getByPlaceholder(/email|@/i).first();
    expect(await inviteBox.count() > 0, "People tab has an invite form");
    await inviteBox.fill(process.env.TEST_EMAIL2);
    await page.getByRole("button", { name: /invite/i }).first().click();
    await page.waitForTimeout(1200);
    await shot("project-people");
    expect((await body()).includes(process.env.TEST_EMAIL2) && /pending/i.test(await body()), "invitation listed as pending");
    const projectUrl = page.url();

    const page2 = await newPage(await signIn(process.env.TEST_EMAIL2, process.env.TEST_PASSWORD2));
    await page2.goto(`${base}/app/projects`, { waitUntil: "networkidle" });
    await page2.waitForTimeout(2000);
    await shot("collab-projects", page2);
    const b2 = () => page2.locator("body").innerText();
    expect(/shared with you/i.test(await b2()) && (await b2()).includes(`Project ${stamp}`), "collaborator sees the project under Shared with you");
    await page2.goto(projectUrl, { waitUntil: "networkidle" });
    await page2.locator(`text=demo_${stamp}`).first().waitFor({ timeout: 20000 }).catch(() => {});
    await shot("collab-project", page2);
    expect((await b2()).includes(`demo_${stamp}`), "collaborator's project page lists the theorem");
    if (!(await b2()).includes(`demo_${stamp}`)) { await page2.context().close(); throw new Error("stop: collaborator cannot see declarations"); }
    await page2.locator(`text=demo_${stamp}`).first().click();
    await page2.waitForTimeout(800);
    await shot("collab-declaration", page2);
    const claim = page2.getByRole("button", { name: /claim/i }).first();
    expect(await claim.count() > 0, "collaborator can claim the declaration");
    await claim.click();
    await page2.waitForTimeout(1200);
    const composer = page2.getByRole("textbox").last();
    await composer.fill(`Working on demo_${stamp} tonight`);
    await page2.getByRole("button", { name: /^(add|post|send|comment|note)/i }).first().click().catch(() => {});
    await page2.waitForTimeout(1500);
    await shot("collab-claimed", page2);
    expect((await b2()).includes(process.env.TEST_EMAIL2), "claim shows the collaborator");

    await page.reload({ waitUntil: "networkidle" });
    await page.waitForTimeout(1500);
    await page.getByRole("tab", { name: /activity/i }).or(page.getByRole("button", { name: /^activity/i })).first().click().catch(() => {});
    await page.waitForTimeout(800);
    await shot("owner-activity");
    expect(/claim/i.test(await body()) && (await body()).includes(process.env.TEST_EMAIL2), "owner's activity feed shows the claim");
    await page2.context().close();
}
await shot("end");
await browser.close();
if (pageErrors.length) console.log("page errors:\n" + pageErrors.join("\n"));
console.log(failures.length ? `${failures.length} failure(s)` : "all signed-in checks passed");
process.exit(failures.length ? 1 : 0);
