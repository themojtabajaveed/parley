// Keyboard path, aria-live and reduced-motion probe against the offline demo (127.0.0.1 only).
//   node scripts/ui_a11y.cjs [docs/screens]   -> PASS/FAIL lines; exit 1 on any FAIL
const { chromium } = require("playwright");
const { spawn } = require("child_process");
const ROOT = require("path").resolve(__dirname, ".."), PORT = 8800, OUT = process.argv[2];  // OUT: optional dir for the focus-ring shot
const ok = (c, m) => { console.log(`${c ? "PASS" : "FAIL"}  ${m}`); if (!c) process.exitCode = 1; };
(async () => {
  const srv = spawn("uv", ["run", "python", "scripts/ui_demo.py", String(PORT)], { cwd: ROOT, stdio: "ignore" });
  for (let i = 0; i < 100; i++) { try { if ((await fetch(`http://127.0.0.1:${PORT}/healthz`)).ok) break; } catch {} await new Promise(r => setTimeout(r, 150)); }
  const b = await chromium.launch();
  try {
    for (const rm of ["no-preference", "reduce"]) {
      const ctx = await b.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: rm, deviceScaleFactor: 1 });
      await ctx.addInitScript(() => { delete window.SpeechRecognition; delete window.webkitSpeechRecognition;
        window.speechSynthesis && (window.speechSynthesis.speak = (u) => setTimeout(() => { u.onstart?.(); u.onend?.(); }, 30)); });
      const p = await ctx.newPage();
      await p.goto(`http://127.0.0.1:${PORT}/`);
      await p.waitForSelector("#client-select option", { state: "attached" });
      await p.evaluate(() => { window.__said = []; new MutationObserver(() => __said.push(document.getElementById("status").textContent))
        .observe(document.getElementById("status"), { childList: true, characterData: true, subtree: true }); });
      if (rm === "no-preference") {
        const order = [];
        for (let i = 0; i < 6; i++) { await p.keyboard.press("Tab");
          order.push(await p.evaluate(() => { const e = document.activeElement, cs = getComputedStyle(e);
            return { el: e.id || e.className || e.tagName, ring: cs.outlineStyle !== "none" && parseFloat(cs.outlineWidth) >= 2 }; })); }
        console.log("tab order:", order.map(o => o.el).join(" → "));
        ok(order[0].el === "skip", "first Tab lands on the skip link");
        ok(order.findIndex(o => o.el === "client-select") < order.findIndex(o => o.el === "start"), "client select comes before Start");
        ok(order.filter(o => o.el !== "skip").every(o => o.ring), "every focused control shows a 2px focus ring");
        await p.focus("#start"); await p.keyboard.press("Enter");
        await p.waitForSelector("#typed-submit:not([disabled])");
        ok(await p.evaluate(() => document.body.dataset.call === "listening"), "Enter on Start call starts the call");
        for (const t of ["namaste", "bank statement diya", "purchase invoices?", "credit notes?"]) {
          await p.waitForSelector("#typed-submit:not([disabled])"); await p.focus("#typed-text");
          await p.keyboard.type(t); await p.keyboard.press("Enter");
          await p.waitForSelector("body[data-call=thinking]").catch(() => {});
          await p.waitForSelector("body[data-call=listening]", { timeout: 15000 }); await p.waitForTimeout(150); }
        ok(await p.evaluate(() => document.querySelectorAll("#captions .msg").length >= 8), "Enter in the text box submits a turn");
        await p.focus("#earlier"); const before = await p.getAttribute("#earlier", "aria-expanded");
        await p.keyboard.press("Space");
        ok(await p.evaluate(() => document.getElementById("captions").classList.contains("show-all")), "Space on 'Show earlier lines' unfolds them");
        const after = await p.getAttribute("#earlier", "aria-expanded");
        ok(before === "false" && after === "true", `#earlier aria-expanded ${before} → ${after}`);
        await p.focus("#earlier"); await p.keyboard.press("Enter");
        ok(await p.evaluate(() => !document.getElementById("captions").classList.contains("show-all")), "Enter folds them again");
        const said = await p.evaluate(() => [...new Set(__said)]);
        console.log("  aria-live #status said:", said.join(" | "));
        ok(said.some(s => /listen/i.test(s)) && said.some(s => /think/i.test(s)), "aria-live status announces listening and thinking");
        ok(await p.evaluate(() => document.getElementById("pending").getAttribute("aria-labelledby") === "confirm-kicker"), "confirm bar is a labelled region");
        const ann = await p.textContent("#announce");
        console.log("  aria-live #announce:", ann);
        ok(/Proposed, waiting for the client's yes/.test(ann), "aria-live announces the proposal");
        await p.evaluate(() => document.activeElement.blur()); await p.focus("#stop");
        if (OUT) await p.screenshot({ path: `${OUT}/desktop-11-keyboard-focus.png`, clip: { x: 1100, y: 0, width: 340, height: 70 } });
        await p.keyboard.press("Space");
        await p.waitForTimeout(300);
        ok(await p.evaluate(() => document.body.dataset.call === "idle"), "Space on End call ends the call");
      } else {
        await p.click("#start"); await p.waitForSelector("#typed-submit:not([disabled])");
        const a = await p.evaluate(() => ({
          ring: getComputedStyle(document.querySelector(".viz"), "::after").animationName,
          ringOpacity: getComputedStyle(document.querySelector(".viz"), "::after").opacity,
          msg: [...document.querySelectorAll(".msg, .alert, .confirm-inner")].map(e => getComputedStyle(e).animationName),
        }));
        ok(a.ring === "none" && Number(a.ringOpacity) > 0, `reduced motion: listening ring is static but visible (anim ${a.ring}, opacity ${a.ringOpacity})`);
        await p.fill("#typed-text", "bank statement diya"); await p.click("#typed-submit");
        await p.waitForSelector("#pending[data-variant=proposed]:not([hidden])");
        await p.waitForSelector("body[data-call=listening]", { timeout: 15000 });
        const anims = await p.evaluate(() => [...document.querySelectorAll("*")].flatMap(e =>
          [e, ...["::before", "::after"]].map(x => typeof x === "string" ? getComputedStyle(e, x).animationName : getComputedStyle(e).animationName))
          .filter(n => n && n !== "none"));
        ok(anims.length === 0, `reduced motion: no running animations on the page (${anims.length})`);
        const smooth = await p.evaluate(() => getComputedStyle(document.documentElement).scrollBehavior);
        ok(smooth !== "smooth", `reduced motion: scroll-behavior ${smooth}`);
      }
      await ctx.close();
    }
  } finally { await b.close(); srv.kill("SIGTERM"); }
})().catch(e => { console.error(e); process.exit(1); });
