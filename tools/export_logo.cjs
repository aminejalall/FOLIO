// Exports a logo version's SVG masters to PNG (transparent corners) at 1024/512/256/128/64/32.
//   node tools/export_logo.cjs v2
// Uses the puppeteer + Edge already set up in production/brand-film (chrome-path.txt).
const fs = require('fs'), path = require('path');
const ROOT = path.resolve(__dirname, '..');
const puppeteer = require(path.join(ROOT, 'production', 'brand-film', 'node_modules', 'puppeteer'));
const version = process.argv[2] || 'v2';
const dir = path.join(ROOT, 'assets', 'logo', version), out = path.join(dir, 'png');
const SIZES = [1024, 512, 256, 128, 64, 32], NAMES = ['folio-icon-dark', 'folio-icon-light', 'folio-mark'];
(async () => {
  fs.mkdirSync(out, { recursive: true });
  const exe = fs.readFileSync(path.join(ROOT, 'production', 'brand-film', 'chrome-path.txt'), 'utf8').trim();
  const b = await puppeteer.launch({ headless: true, executablePath: exe });
  const p = await b.newPage();
  for (const name of NAMES) {
    const svg = fs.readFileSync(path.join(dir, `${name}.svg`), 'utf8');
    for (const s of SIZES) {
      await p.setViewport({ width: s, height: s, deviceScaleFactor: 1 });
      await p.setContent(`<html><body style="margin:0;background:transparent">${svg.replace('<svg ', `<svg style="display:block;width:${s}px;height:${s}px" `)}</body></html>`);
      await p.screenshot({ path: path.join(out, `${name}-${s}.png`), omitBackground: true });
    }
    console.log(name, 'exported');
  }
  await b.close();
})();
