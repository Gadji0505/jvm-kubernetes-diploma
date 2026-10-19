// Render the actual provisioned Grafana UI in an isolated headless browser.
import { createRequire } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { existsSync, openSync, closeSync, writeFileSync, readFileSync } from 'node:fs';
import { execFileSync, spawn } from 'node:child_process';
import { createServer } from 'node:net';
import { randomUUID } from 'node:crypto';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(resolve(dirname(process.execPath), '../node_modules/package.json'));
const { chromium } = require('playwright');
const chrome = resolve(process.env.ProgramFiles ?? 'C:/Program Files', 'Google/Chrome/Application/chrome.exe');
if (!existsSync(chrome)) throw new Error('A local Chrome executable is required for visual QA');
const run = randomUUID().replaceAll('-', '').slice(0, 12);
const evidence = resolve(root, 'docs/evidence');
const config = resolve(root, 'artifacts/runtime/kubeconfig-kind.yaml');
const common = ['--request-timeout=20s', '--kubeconfig', config, '--context', 'kind-jvm-opt'];
const secret = JSON.parse(execFileSync('kubectl', [...common, '-n', 'monitoring', 'get', 'secret', 'jvm-monitoring-grafana', '-o', 'json'],
  { encoding: 'utf8', windowsHide: true, timeout: 25000 })).data;
const username = Buffer.from(secret['admin-user'], 'base64').toString();
const password = Buffer.from(secret['admin-password'], 'base64').toString();
const reservation = createServer();
await new Promise((done, fail) => { reservation.once('error', fail); reservation.listen(0, '127.0.0.1', done); });
const port = reservation.address().port;
await new Promise(done => reservation.close(done));
const origin = `http://127.0.0.1:${port}`;
const log = openSync(resolve(evidence, `phase-5-grafana-forward-${run}.txt`), 'wx');
const forward = spawn('kubectl', [...common, '-n', 'monitoring', 'port-forward', 'service/jvm-monitoring-grafana',
  `${port}:80`, '--address=127.0.0.1'], { windowsHide: true, stdio: ['ignore', log, log] });
let browser;
const report = { status: 'STARTED', run_id: run, transport_pid: forward.pid, screenshots: [] };
const wait = ms => new Promise(done => setTimeout(done, ms));
try {
  let healthy = false;
  for (let i = 0; i < 100; i++) {
    if (forward.exitCode !== null) throw new Error('Grafana transport exited');
    try { healthy = (await fetch(origin + '/api/health', { signal: AbortSignal.timeout(1500) })).ok; } catch { healthy = false; }
    if (healthy) break;
    await wait(200);
  }
  if (!healthy) throw new Error('Grafana did not become available');
  browser = await chromium.launch({ executablePath: chrome, headless: true });
  const context = await browser.newContext({ viewport: { width: 1920, height: 1500 }, deviceScaleFactor: 1 });
  // Authenticate once into a scoped, ephemeral cookie jar. Repeated Basic auth
  // on every frontend resource can delay initialization on a CPU-capped Grafana.
  const login = await context.request.post(origin + '/login', { data: { user: username, password }, maxRedirects: 0 });
  if (!login.ok()) throw new Error('Grafana local login failed');
  // Block external browser traffic; credentials are never attached globally.
  await context.route('**/*', async route => {
    const url = new URL(route.request().url());
    if (url.origin !== origin) { await route.abort(); return; }
    await route.continue();
  });
  for (const name of ['jvm-runtime.json', 'kubernetes-resources.json', 'telemetry-pipeline.json']) {
    const source = JSON.parse(readFileSync(resolve(root, 'infra/monitoring/dashboards', name), 'utf8'));
    const page = await context.newPage();
    const failures = [];
    const clientErrors = [];
    page.on('pageerror', error => { if (clientErrors.length < 20) clientErrors.push(error.message); });
    page.on('response', response => {
      const url = new URL(response.url());
      if (url.pathname.startsWith('/api/ds/query') && response.status() >= 400) failures.push({ path: url.pathname, status: response.status() });
    });
    const query = new URLSearchParams({ orgId: '1', from: 'now-15m', to: 'now', 'var-datasource': 'prometheus',
      'var-pod': '$__all', 'var-jvm': '$__all', refresh: '1m', kiosk: 'tv' });
    await page.goto(`${origin}/d/${source.uid}?${query}`, { waitUntil: 'domcontentloaded', timeout: 45000 });
    await page.getByText(source.panels[0].title, { exact: true }).first().waitFor({ timeout: 30000 });
    let paintTimeout = false;
    try {
      await page.waitForFunction(() => document.querySelectorAll('canvas').length >= 4, undefined, { timeout: 60000 });
    } catch { paintTimeout = true; }
    await wait(5000);
    const screenshot = `phase-5-grafana-${source.uid}-${run}.png`;
    await page.screenshot({ path: resolve(evidence, screenshot), fullPage: true });
    const noData = await page.getByText('No data', { exact: true }).count();
    writeFileSync(resolve(evidence, `phase-5-grafana-dom-${source.uid}-${run}.txt`), await page.locator('body').innerText());
    const item = { uid: source.uid, file: screenshot, data_query_errors: failures, client_errors: clientErrors,
      paint_timeout: paintTimeout, no_data_messages: noData,
      canvas_count: await page.locator('canvas').count() };
    report.screenshots.push(item);
    if (paintTimeout || failures.length || noData > (source.uid === 'jvm-opt-pipeline' ? 1 : 0)) {
      throw new Error('A dashboard has query errors or unexpected empty panels: ' + source.uid);
    }
    await page.close();
  }
  report.status = 'PASS';
  console.log('PASS actual Grafana dashboards rendered; inspect all 3 PNGs for visual QA');
} catch (error) {
  report.status = 'FAIL'; report.error = String(error); throw error;
} finally {
  if (browser) await browser.close();
  if (forward.exitCode === null && forward.signalCode === null) {
    forward.kill();
    await Promise.race([new Promise(done => forward.once('exit', done)), wait(10000)]);
    if (forward.exitCode === null && forward.signalCode === null) forward.kill('SIGKILL');
  }
  closeSync(log);
  report.transport_stopped = forward.exitCode !== null || forward.signalCode !== null;
  writeFileSync(resolve(evidence, `phase-5-grafana-render-${run}.json`), JSON.stringify(report, null, 2) + '\n');
}
