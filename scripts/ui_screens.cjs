// Screenshots of the UI states (idle → executed, busy, error, undone, cancelled) at phone, tablet,
// desktop, dark and 1920/2560 widths, against the offline demo (scripts/ui_demo.py). No network.
//   VIEWS=desktop,phone node scripts/ui_screens.cjs   (default: every view)
//   node scripts/ui_screens.cjs            -> docs/screens/*.png
// Each viewport gets a fresh demo server, so each run starts from the seeded checklist.
// The page's real code path runs: typed turn -> brain stand-in -> router/ledger/guard ->
// TTS (silence) -> /spoken ack -> later-turn yes -> EXECUTED with its audit hash.
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const path = require("path");
const fs = require("fs");

const ROOT = path.resolve(__dirname, "..");
const OUT = path.join(ROOT, "docs", "screens");

const VIEWS = [
  { name: "desktop", port: 8791, viewport: { width: 1440, height: 900 }, scheme: "light" },
  { name: "phone", port: 8792, viewport: { width: 390, height: 844 }, scheme: "light", mobile: true },
  { name: "desktop-dark", port: 8793, viewport: { width: 1440, height: 900 }, scheme: "dark", only: ["3-proposed", "3b-proposed-scrolled", "4-executed", "7-busy", "8-error"] },
  { name: "phone-dark", port: 8796, viewport: { width: 390, height: 844 }, scheme: "dark", mobile: true, only: ["1-idle", "3-proposed", "4-executed", "5-executed-checklist", "7-busy"] },
  { name: "tablet", port: 8797, viewport: { width: 820, height: 1180 }, scheme: "light", mobile: true, only: ["1-idle", "3-proposed", "4-executed", "5-executed-checklist", "8-error", "9-undone"] },
  { name: "wide-1920", port: 8798, viewport: { width: 1920, height: 1080 }, scheme: "light", only: ["1-idle", "3-proposed", "4-executed"] },
  { name: "wide-2560", port: 8799, viewport: { width: 2560, height: 1440 }, scheme: "light", only: ["1-idle", "4-executed"] },
  // Live mode, idle only: proves the label and that turn-based controls are really hidden (no Live call is made)
  { name: "desktop-live", port: 8794, viewport: { width: 1440, height: 900 }, scheme: "light", backend: "live", idleOnly: true },
  { name: "phone-live", port: 8795, viewport: { width: 390, height: 844 }, scheme: "light", mobile: true, backend: "live", idleOnly: true },
];

const LABEL = { live: "Gemini Live · native audio", fallback: "Turn-based · browser speech + Gemini" };

// Runtime check: every [hidden] element renders as display:none, the other mode's blocks are hidden,
// and the backend label names the pipeline the server is configured for.
async function checkHonest(page, backend) {
  const r = await page.evaluate(() => ({
    leaks: [...document.querySelectorAll("[hidden]")].filter((e) => getComputedStyle(e).display !== "none")
      .map((e) => e.id || e.className),
    shown: [...document.querySelectorAll("[data-mode]")].filter((e) => getComputedStyle(e).display !== "none")
      .map((e) => e.dataset.mode),
    label: document.getElementById("backend").textContent,
  }));
  const wrongMode = r.shown.filter((m) => m !== backend);
  if (r.leaks.length || wrongMode.length || r.label !== LABEL[backend]) {
    throw new Error(`honesty check failed (${backend}): ${JSON.stringify(r)}`);
  }
  console.log(`${backend}: hidden blocks hidden, label "${r.label}", visible modes ${JSON.stringify(r.shown)}`);
}

async function waitHealthy(port) {
  for (let i = 0; i < 100; i++) {
    try { if ((await fetch(`http://127.0.0.1:${port}/healthz`)).ok) return; } catch {}
    await new Promise((r) => setTimeout(r, 150));
  }
  throw new Error(`demo server on ${port} did not start`);
}

async function say(page, text) {
  await page.waitForSelector("#typed-submit:not([disabled])");
  await page.fill("#typed-text", text);
  await page.click("#typed-submit");
  await page.waitForSelector("body[data-call=thinking]");
  await page.waitForSelector("body[data-call=listening]", { timeout: 15000 });
  await page.waitForTimeout(450);  // let the entrance motion settle
}

async function run(browser, v) {
  const server = spawn("uv", ["run", "python", "scripts/ui_demo.py", String(v.port), v.backend ?? "fallback"], { cwd: ROOT, stdio: "inherit" });
  try {
    await waitHealthy(v.port);
    const ctx = await browser.newContext({
      viewport: v.viewport, deviceScaleFactor: 2, colorScheme: v.scheme,
      isMobile: !!v.mobile, hasTouch: !!v.mobile,
    });
    // Harness only: no speech recognition (typed turns instead), instant browser voice.
    await ctx.addInitScript(() => {
      delete window.SpeechRecognition; delete window.webkitSpeechRecognition;
      if (window.speechSynthesis) window.speechSynthesis.speak = (u) => setTimeout(() => { u.onstart?.(); u.onend?.(); }, 30);
    });
    // The stand-in brain answers instantly; hold each turn briefly so "thinking" is observable.
    await ctx.route("**/turn", async (route) => { await new Promise((r) => setTimeout(r, 900)); await route.continue(); });
    const page = await ctx.newPage();
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    const shot = async (state, opts = {}) => {
      if (v.only && !v.only.includes(state)) return;
      const file = `${v.name}-${state}.png`;
      await page.screenshot({ path: path.join(OUT, file), ...opts });
      console.log("saved", file);
    };
    await page.goto(`http://127.0.0.1:${v.port}/`);
    await page.waitForSelector("#client-select option", { state: "attached" });
    // Harness only: say on every render that the model and audio here are offline stand-ins.
    await page.evaluate(() => document.querySelector("#footnote p").append(
      " Screenshot from the offline demo: scripted stand-in for Gemini, silent audio."));
    await page.waitForTimeout(300);
    await shot("1-idle");
    await checkHonest(page, v.backend ?? "fallback");
    if (v.idleOnly) return;

    await page.click("#start");
    await say(page, "नमस्ते, नवंबर के लिए क्या बाकी है?");
    await shot("2-listening");

    await page.fill("#typed-text", "Deccan bank ka November statement de diya hai, record kar do");
    await page.click("#typed-submit");
    await page.waitForSelector("body[data-call=thinking]");
    await shot("2b-thinking");
    await page.waitForSelector("#pending[data-variant=proposed]:not([hidden])");
    await page.waitForSelector("body[data-call=listening]", { timeout: 15000 });
    await page.waitForTimeout(450);
    await shot("3-proposed");
    // the waiting proposal is sticky: show content scrolling beneath it (and the phone dock)
    await page.evaluate(() => window.scrollBy(0, 520));
    await page.waitForTimeout(300);
    await shot("3b-proposed-scrolled");
    await page.evaluate(() => window.scrollTo(0, 0));

    await page.waitForTimeout(500);  // the yes comes in a later turn, after the read-back played
    await say(page, "Haan, kar do");
    await page.waitForSelector("#pending[data-variant=executed]:not([hidden])");
    await page.evaluate(() => window.scrollTo(0, 0));  // outcome bars sit at the top of the page
    await page.waitForTimeout(300);
    await shot("4-executed");
    // below the fold: the checklist and audit trail (viewport shots; full-page captures misplace sticky bars)
    await page.evaluate(() => document.getElementById("checklist-h").scrollIntoView({ block: "start" }));
    await page.waitForTimeout(300);
    await shot("5-executed-checklist");
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight));
    await page.waitForTimeout(300);
    await shot("6-bottom-footnote");
    await checkHonest(page, "fallback");

    // Failure and outcome states, through the real error path and the real undo/cancel tools.
    const callTop = async () => {
      await page.evaluate(() => { const c = document.querySelector(".call");
        const bar = document.querySelector(".topbar").offsetHeight;
        window.scrollTo(0, Math.max(0, c.getBoundingClientRect().top + window.scrollY - bar - 10)); });
      await page.waitForTimeout(300);
    };
    await say(page, "Abhi busy ho kya?");  // stand-in raises 503 twice: retried once, then "busy"
    await page.waitForSelector("#alert[data-kind=busy]:not([hidden])");
    await callTop();
    await shot("7-busy");
    await say(page, "broken line, phir se bolo");  // stand-in raises 500: model error
    await page.waitForSelector("#alert[data-kind=error]:not([hidden])");
    await callTop();
    await shot("8-error");
    await say(page, "Purchase invoices ka kya?");  // a good turn clears the alert
    if (await page.isVisible("#alert")) throw new Error("alert should clear on the next turn");
    await say(page, "undo karo, galat statement tha");
    await page.waitForSelector("#pending[data-outcome=undone]:not([hidden])");
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    await shot("9-undone");
    await say(page, "Bank statement dobara diya");
    await page.waitForSelector("#pending[data-variant=proposed]:not([hidden])");
    await page.waitForTimeout(500);
    await say(page, "nahi ruko, abhi nahi");
    await page.waitForSelector("#pending[data-outcome=cancelled]:not([hidden])");
    await page.evaluate(() => window.scrollTo(0, 0));
    await page.waitForTimeout(300);
    await shot("10-cancelled");

    // isMobile widens the layout viewport to fit overflowing content, so measure against the spec width
    const overflow = await page.evaluate((w) => Math.max(document.documentElement.scrollWidth,
      ...[...document.querySelectorAll("body *")].map((e) => Math.ceil(e.getBoundingClientRect().right))) - w, v.viewport.width);
    console.log(`${v.name}: horizontal overflow ${overflow}px, page errors ${errors.length}`, errors);
    await ctx.close();
  } finally {
    server.kill("SIGTERM");
  }
}

(async () => {
  fs.mkdirSync(OUT, { recursive: true });
  const browser = await chromium.launch({ args: ["--autoplay-policy=no-user-gesture-required"] });
  const pick = process.env.VIEWS?.split(",");
  try { for (const v of VIEWS) if (!pick || pick.includes(v.name)) await run(browser, v); } finally { await browser.close(); }
})().catch((e) => { console.error(e); process.exit(1); });
