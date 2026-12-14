import { createHash } from 'node:crypto';
import fs from 'node:fs';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';

export const DIST_DIR = path.resolve('dist');

function buildDigest(): string {
  const hash = createHash('sha256');
  for (const name of fs.readdirSync(DIST_DIR, { recursive: true, encoding: 'utf8' }).sort()) {
    const file = path.join(DIST_DIR, name);
    const stat = fs.lstatSync(file);
    if (stat.isDirectory()) continue;
    if (!stat.isFile()) throw new Error(`Unexpected build entry: ${name}`);
    // Include filenames and frame each file with a fixed-width content digest.
    hash.update(name).update('\0').update(createHash('sha256').update(fs.readFileSync(file)).digest());
  }
  return hash.digest('hex');
}

// Playwright runs globalSetup once after webServer builds and before it forks workers.
export default function recordBuild(): void {
  process.env.KBAND_TEST_BUILD_SHA256 = buildDigest();
}

export async function captureMobileEvidence(page: Page, label: string): Promise<void> {
  const dir = process.env.COMPASS_ARTIFACTS_DIR;
  if (!dir || test.info().project.name !== 'mobile') return;
  const labels = (process.env.COMPASS_EVIDENCE_LABELS ?? '').split(',')
    .map(value => value.trim()).filter(value => /^[a-z0-9][a-z0-9-]{0,63}$/.test(value));
  if (![...new Set(labels)].slice(0, 2).includes(label)) return;

  const image = await page.screenshot({ animations: 'disabled' });
  const digest = buildDigest();
  expect(digest, 'The build changed during verification').toBe(process.env.KBAND_TEST_BUILD_SHA256);
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, `${label}.png`);
  // A retry can follow a failure during teardown after the capture was saved.
  if (test.info().retry > 0) {
    fs.rmSync(`${file}.sha256`, { force: true });
    fs.rmSync(file, { force: true });
  }
  fs.writeFileSync(file, image, { flag: 'wx' });
  fs.writeFileSync(`${file}.sha256`, digest, { flag: 'wx' });
}

export interface ConsoleGuard {
  errors: string[];
}

export interface ConsoleGuardOptions {
  ignoreResourceStatuses?: number[];
  ignoreNetErrors?: boolean;
}

export function attachConsoleGuard(page: Page, options: ConsoleGuardOptions = {}): ConsoleGuard {
  const errors: string[] = [];
  const ignoredStatuses = new Set(options.ignoreResourceStatuses ?? []);

  page.on('pageerror', (err) => {
    errors.push(`pageerror: ${err.message}`);
  });
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const text = msg.text();
      if (text.startsWith('Failed to load resource:')) {
        const statusMatch = /status of (\d{3})\b/.exec(text);
        if (statusMatch && ignoredStatuses.has(Number(statusMatch[1]))) {
          return;
        }
        if (options.ignoreNetErrors && text.includes('net::ERR_')) {
          return;
        }
      }
      errors.push(`console.error: ${text}`);
    }
  });
  return { errors };
}

export async function expectHealthyView(
  page: Page,
  name: string,
  guard: ConsoleGuard,
): Promise<string> {
  const testInfo = test.info();
  const snap = await page.locator('body').ariaSnapshot();
  const ariaDir = path.resolve(process.cwd(), 'test-results', 'aria');
  fs.mkdirSync(ariaDir, { recursive: true });
  const ariaFile = path.join(ariaDir, `${name}-${testInfo.project.name}.yml`);
  fs.writeFileSync(ariaFile, snap.endsWith('\n') ? snap : `${snap}\n`, 'utf8');

  await expect(page.getByRole('heading', { level: 1 })).toHaveCount(1);

  const noOverflow = await page.evaluate(
    () => document.documentElement.scrollWidth <= document.documentElement.clientWidth,
  );
  expect(noOverflow, 'Horizontal overflow detected on documentElement').toBe(true);

  expect(guard.errors, guard.errors.join('\n')).toEqual([]);

  return snap;
}
