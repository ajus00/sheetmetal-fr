// Print the offline seminar deck to a PDF, one page per slide (1920 x 1080 px).
//   python seminar/build_offline.py      (first)
//   node seminar/make_pdf.cjs
// Needs Playwright with Chromium: npm install playwright && npx playwright install chromium
const path = require("path");
const { chromium } = require("playwright");

(async () => {
  const dir = __dirname;
  const src = path.join(dir, "Sheet_Metal_Feature_Recognition_Seminar.html");
  const out = path.join(dir, "Sheet_Metal_Feature_Recognition_Seminar.pdf");
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto("file://" + src);
  await page.evaluate(() => document.fonts.ready);
  await page.emulateMedia({ media: "print" });
  await page.pdf({ path: out, width: "1920px", height: "1080px", printBackground: true, preferCSSPageSize: true });
  await browser.close();
  console.log("wrote", path.basename(out));
})();
