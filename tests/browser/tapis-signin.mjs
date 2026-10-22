// Sign in with Tapis, the parts that need no TACC account: the button is on /app/signin and
// leads to /auth/tapis/login, and an error coming back from the server is shown and cleared
// from the address bar.  docker run ... node tapis-signin.mjs [BASE_URL] [OUT_DIR]
import { chromium } from "playwright";

const base = (process.argv[2] || "https://by-eureka.org").replace(/\/+$/, "");
const out = process.argv[3] || new URL("./out/", import.meta.url).pathname;
const failures = [];
const expect = (cond, msg) => { if (!cond) { failures.push(msg); console.log("FAIL", msg); } else console.log("ok  ", msg); };

const browser = await chromium.launch();
const page = await browser.newPage({ viewport: { width: 1200, height: 800 } });
const pageErrors = [];
page.on("pageerror", (e) => pageErrors.push(String(e)));

await page.goto(`${base}/app/signin`, { waitUntil: "networkidle" });
const button = page.getByRole("link", { name: /Continue with TACC/ });
expect(await button.count() === 1, "sign-in page offers Continue with TACC (Tapis)");
expect((await button.getAttribute("href")) === "/auth/tapis/login", "the button goes to /auth/tapis/login");
await page.screenshot({ path: `${out}/tapis-signin.png` });

await page.goto("about:blank");
await page.goto(`${base}/app/signin#tapis_error=${encodeURIComponent("Tapis: access denied")}`, { waitUntil: "networkidle" });
await page.waitForTimeout(500);
expect(await page.getByRole("alert").filter({ hasText: "Tapis: access denied" }).count() === 1, "an error from the callback is shown");
expect(!page.url().includes("#"), "the fragment is cleared from the address bar");

await page.goto("about:blank");
await page.goto(`${base}/app/signin#tapis=not-a-real-token`, { waitUntil: "networkidle" });
await page.waitForTimeout(1500);
const alert = await page.getByRole("alert").innerText().catch(() => "");
expect(alert.length > 0, `a bad sign-in token is refused (${JSON.stringify(alert.slice(0, 80))})`);
await page.screenshot({ path: `${out}/tapis-signin-error.png` });

await browser.close();
expect(pageErrors.length === 0, "no page errors" + (pageErrors.length ? ": " + pageErrors.join("; ") : ""));
console.log(failures.length ? `${failures.length} failure(s)` : "all tapis sign-in checks passed");
process.exit(failures.length ? 1 : 0);
