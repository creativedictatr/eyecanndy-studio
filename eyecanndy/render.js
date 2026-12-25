// Headless Chromium layer renderer for Eyecanndy Studio.
// Usage: node render.js plan_runtime.json out_dir [layers=back,front] [--at=T | --times=t1,t2,...] [--base-dir=DIR]
const fs = require('fs');
const path = require('path');
const { fileURLToPath, pathToFileURL } = require('url');
const { chromium } = require('playwright');

// Values that reach styles or markup as numbers. A plan that holds text there is refused.
const NUMBERS = new Set([
  'x', 'y', 'size', 'w', 'h', 'scale', 't_in', 't_out', 'dur_in', 'dur_out', 'float', 'phase', 'rot', 'rot0', 'fromX', 'ry0', 'maxWidth',
  'stagger', 'width', 't_text', 't_cta', 'angle', 'exitY', 'rotate', 'radius', 'tilt', 'spin', 'gap', 'click_at', 'arrow', 'front_below',
  'pin', 'extrude', 'perspective', 'turns', 'speed', 'fontSize', 'follow', 't', 't0', 't_mark', 'strike_at', 'outline_at', 'from', 'to',
  'dur', 'target', 'day', 'days', 'first_weekday',
]);

function checkNumbers(part, name) {
  for (const [key, value] of Object.entries(part || {})) {
    if (value === null || value === undefined) continue;
    if (typeof value === 'string' && (key === 'w' && part.t0 !== undefined || key === 'from' && part.text !== undefined)) continue; // a spoken word; the sender of a message
    if (NUMBERS.has(key) && !Number.isFinite(value)) throw new Error(`${name}: ${key} must be a number`);
    if (typeof value === 'object') checkNumbers(value, name);
  }
}

function parseFlag(args, flag) {
  const hit = args.find((a) => a.startsWith(flag));
  return hit ? hit.slice(flag.length) : null;
}

async function launchBrowser() {
  const webglArgs = [
    '--use-gl=angle',
    '--use-angle=swiftshader',
    '--enable-webgl',
    '--ignore-gpu-blocklist',
    '--disable-background-networking',
    '--disable-sync',
    '--host-resolver-rules=MAP * ~NOTFOUND',
  ];
  try {
    return await chromium.launch({ args: webglArgs });
  } catch (err) {
    return await chromium.launch({ args: ['--host-resolver-rules=MAP * ~NOTFOUND'] });
  }
}

let browser = null;

async function main() {
  const args = process.argv.slice(2);
  const [planPath, outDir, layersArg = 'back,front'] = args.filter((a) => !a.startsWith('--'));
  const atRaw = parseFlag(args, '--at=');
  const timesRaw = parseFlag(args, '--times=');
  const baseDirArg = parseFlag(args, '--base-dir=');
  const layers = layersArg.split(',').filter(Boolean);
  const plan = JSON.parse(fs.readFileSync(planPath, 'utf8'));
  const [W, H] = plan.size;
  const N = plan.n_frames;
  for (const [key, value] of Object.entries({ 'size width': W, 'size height': H, fps: plan.fps })) {
    if (!(Number.isFinite(value) && value > 0)) throw new Error(`the plan needs a ${key} above 0`);
  }
  for (const e of plan.elements) checkNumbers(e, e.id);
  // Never trust plan.base_dir from an unverified plan JSON: accept only explicit --base-dir or planPath's parent.
  const baseDir = baseDirArg || path.dirname(path.resolve(planPath));
  const realOrResolve = (p) => {
    const abs = path.resolve(p);
    try {
      return fs.realpathSync(abs);
    } catch {
      return abs;
    }
  };
  const allowedRoots = Array.from(
    new Set([realOrResolve(__dirname), realOrResolve(baseDir), realOrResolve(path.dirname(path.resolve(planPath)))])
  );
  const isInsideAllowedRoot = (targetPath) => {
    let realTarget;
    try {
      realTarget = fs.realpathSync(path.resolve(targetPath));
    } catch {
      return false;
    }
    return allowedRoots.some((root) => realTarget === root || realTarget.startsWith(root + path.sep));
  };
  const assetUrl = (rel) => {
    if (!rel || typeof rel !== 'string') return null;
    if (rel.startsWith('http://') || rel.startsWith('https://')) {
      return null;
    }
    if (rel.startsWith('data:')) {
      return rel.startsWith('data:image/') ? rel : null;
    }
    if (rel.startsWith('file://')) {
      try {
        const fp = fileURLToPath(rel);
        return isInsideAllowedRoot(fp) ? pathToFileURL(fp).href : null;
      } catch {
        return null;
      }
    }
    const resolved = path.resolve(baseDir, rel);
    return isInsideAllowedRoot(resolved) ? pathToFileURL(resolved).href : null;
  };
  for (const e of plan.elements) {
    if (e.type === 'image' && e.src) e.src_url = assetUrl(e.src);
    if (e.type === 'profile' && e.avatar) e.avatar_url = assetUrl(e.avatar);
    if (e.type === 'orbit_cards' && Array.isArray(e.cards)) {
      e.cards.forEach((c) => {
        if (c && c.src) c.src_url = assetUrl(c.src);
      });
    }
    if (e.type === 'collage_scene' && Array.isArray(e.strips)) {
      e.strips.forEach((s) => {
        if (s && s.src) s.src_url = assetUrl(s.src);
      });
    }
  }
  const timeList = timesRaw
    ? timesRaw.split(',').filter(Boolean).map((s) => Number(s))
    : atRaw !== null
      ? [Number(atRaw)]
      : null;
  if (timeList && !timeList.every(Number.isFinite)) throw new Error('every time must be a number of seconds');

  browser = await launchBrowser();
  const context = await browser.newContext({ viewport: { width: W, height: H }, deviceScaleFactor: 1, serviceWorkers: 'block', acceptDownloads: false });
  const onlyLocalFiles = (route) => {
    const u = route.request().url();
    if (u.startsWith('data:image/')) {
      return route.continue();
    }
    if (u.startsWith('file://')) {
      try {
        const fp = fileURLToPath(u);
        if (isInsideAllowedRoot(fp)) {
          return route.continue();
        }
      } catch {
        return route.abort('blockedbyclient');
      }
    }
    return route.abort('blockedbyclient');
  };
  // The context covers windows that a page opens, the page alone does not.
  await context.route('**/*', onlyLocalFiles);
  await context.routeWebSocket('**/*', (ws) => ws.close());
  const page = await context.newPage();
  await page.route('**/*', onlyLocalFiles);
  page.on('popup', (popup) => popup.close().catch(() => {}));
  page.on('pageerror', (err) => {
    console.error('[comp.html pageerror]', err.message);
  });
  await page.goto(pathToFileURL(path.join(__dirname, 'comp.html')).href, { waitUntil: 'load' });
  const ready = await (await page.waitForFunction(() => window.READY)).jsonValue();
  if (ready !== true) throw new Error(ready);
  const report = {};
  for (const layer of layers) {
    const dir = path.join(outDir, layer);
    fs.mkdirSync(dir, { recursive: true });
    const stats = await page.evaluate(({ p, l }) => window.mountPlan(p, l), { p: plan, l: layer });
    const total = timeList ? timeList.length : N;
    const t0 = Date.now();
    const cut = new Map();
    const covering = new Map();
    for (let i = 0; i < total; i++) {
      const t = timeList ? timeList[i] : i / plan.fps;
      const wrong = await page.evaluate((tm) => window.renderAt(tm), t);
      for (const c of wrong.cut) if (!cut.has(c.id)) cut.set(c.id, { ...c, t: +t.toFixed(3) });
      for (const c of wrong.covering) if (!covering.has(c.ids.join())) covering.set(c.ids.join(), { ...c, t: +t.toFixed(3) });
      await page.evaluate(() => document.fonts.ready.then(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)))));
      await page.screenshot({ path: path.join(dir, String(i + 1).padStart(5, '0') + '.png'), omitBackground: true });
    }
    report[layer] = { frames: total, seconds: +((Date.now() - t0) / 1000).toFixed(2), ...stats, cut: [...cut.values()], covering: [...covering.values()] };
  }
  const chromiumVersion = browser.version();
  await browser.close();
  console.log(JSON.stringify({ render: report, chromium_version: chromiumVersion }));
}

main().catch(async (err) => {
  console.error(process.env.EYECANNDY_DEBUG ? err.stack : String(err.message || err).split('\n')[0]);
  if (browser) await browser.close().catch(() => {});
  process.exit(1);
});
