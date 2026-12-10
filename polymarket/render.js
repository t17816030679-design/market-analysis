// node polymarket/render.js in.html out.png  -> PNG 400 CSS px wide at 2x
const { chromium } = require("playwright");
const fs = require("fs");
(async () => {
  const [inp, out] = process.argv.slice(2);
  const b = await chromium.launch();
  const p = await b.newPage({ viewport: { width: 400, height: 300 }, deviceScaleFactor: 2 });
  await p.setContent(fs.readFileSync(inp, "utf8"));
  const h = await p.evaluate(() => document.body.scrollHeight);
  await p.setViewportSize({ width: 400, height: h });
  await p.screenshot({ path: out, fullPage: true });
  await b.close();
})();
