import { chromium } from 'playwright';
import fs from 'fs';

const url = process.argv[2];
if (!url) { console.error('usage: node acceptance_probe.mjs <url>'); process.exit(2); }
const browser = await chromium.launch({ headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
const errors = [];
page.on('console', m => { if (m.type() === 'error') errors.push('console: ' + m.text()); });
page.on('pageerror', e => errors.push('pageerror: ' + e.message));
page.on('requestfailed', r => errors.push('reqfail: ' + r.url() + ' ' + r.failure()?.errorText));
const resp = await page.goto(url, { waitUntil: 'networkidle', timeout: 20000 });
await page.waitForTimeout(1200);
const info = await page.evaluate(() => ({
  title: document.title,
  globals: ['R2VRichText','R2VTimestampRules','R2VProject','R2VFixPanel','R2VPerf','ImmersivePreview']
    .filter(k => !!window[k]),
  r2vMode: document.querySelector('.r2v-mode')?.outerHTML?.slice(0, 400) || null,
  taskCount: document.getElementById('task-count')?.textContent,
  reviewHidden: document.getElementById('review')?.hidden,
  homeDoc: document.getElementById('home-doc')?.textContent?.slice(0, 120),
  imgs: [...document.querySelectorAll('img')].map(i => ({src:i.getAttribute('src'),loading:i.loading,ds:i.dataset.r2vPrepared})),
  status: document.getElementById('status')?.textContent,
  inputError: document.getElementById('input-error')?.textContent,
  projectType: window.projectType || null,
}));
console.log(JSON.stringify({ status: resp?.status(), errors, info }, null, 2));
await page.screenshot({ path: '/tmp/r2v_probe.png', fullPage: false });
await browser.close();
