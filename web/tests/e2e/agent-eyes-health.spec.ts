import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import {
  attachConsoleGuard,
  captureMobileEvidence,
  expectHealthyView,
  localVisualDir,
} from './helpers/agentEyes';

async function failureOf(action: () => Promise<unknown>): Promise<Error> {
  try {
    await action();
  } catch (error) {
    return error as Error;
  }
  throw new Error('Expected the health check to fail');
}

function ariaFile(name: string): string {
  const project = test.info().project.name;
  return path.resolve(process.cwd(), 'test-results', 'aria', `${name}-${project}.yml`);
}

function restoreEnv(previous: { labels?: string; artifacts?: string }): void {
  if (previous.labels === undefined) delete process.env.KBAND_VISUAL_LABELS;
  else process.env.KBAND_VISUAL_LABELS = previous.labels;
  if (previous.artifacts === undefined) delete process.env.COMPASS_ARTIFACTS_DIR;
  else process.env.COMPASS_ARTIFACTS_DIR = previous.artifacts;
}

test('expectHealthyView registers the aria snapshot with and without local capture', async ({ page }) => {
  const project = test.info().project.name;
  const previous = {
    labels: process.env.KBAND_VISUAL_LABELS,
    artifacts: process.env.COMPASS_ARTIFACTS_DIR,
  };
  delete process.env.COMPASS_ARTIFACTS_DIR;
  const capturePath = path.join(localVisualDir(), `health-capture-${project}.png`);
  try {
    await page.setContent('<main><h1>Vista sana</h1><p>Contenido sintético</p></main>');
    const guard = attachConsoleGuard(page);

    const withoutCapture = await expectHealthyView(page, `health-without-${project}`, guard);
    expect(withoutCapture).toContain('Vista sana');
    expect(fs.existsSync(ariaFile(`health-without-${project}`))).toBe(true);

    process.env.KBAND_VISUAL_LABELS = 'health-capture';
    await captureMobileEvidence(page, 'health-capture');
    expect(fs.existsSync(capturePath)).toBe(true);
    expect(fs.statSync(capturePath).size).toBeGreaterThan(0);

    const withCapture = await expectHealthyView(page, `health-with-${project}`, guard);
    expect(withCapture).toContain('Vista sana');
    expect(fs.existsSync(ariaFile(`health-with-${project}`))).toBe(true);
  } finally {
    restoreEnv(previous);
    fs.rmSync(capturePath, { force: true });
  }
});

test('capture never replaces unique h1, overflow and console assertions', async ({ page }) => {
  const project = test.info().project.name;
  const previous = {
    labels: process.env.KBAND_VISUAL_LABELS,
    artifacts: process.env.COMPASS_ARTIFACTS_DIR,
  };
  delete process.env.COMPASS_ARTIFACTS_DIR;
  process.env.KBAND_VISUAL_LABELS = 'health-bad';
  const capturePath = path.join(localVisualDir(), `health-bad-${project}.png`);
  try {
    await page.setContent('<main><h1>Uno</h1><h1>Dos</h1></main>');
    const h1Guard = attachConsoleGuard(page);
    await captureMobileEvidence(page, 'health-bad');
    expect(fs.existsSync(capturePath)).toBe(true);
    const h1Error = await failureOf(() => expectHealthyView(page, `health-bad-h1-${project}`, h1Guard));
    expect(h1Error.message).toMatch(/toHaveCount|Expected: 1|Received: 2/i);

    await page.setContent('<main><h1>Uno</h1><div style="width: 2000px; height: 10px"></div></main>');
    const overflowGuard = attachConsoleGuard(page);
    const overflowError = await failureOf(() =>
      expectHealthyView(page, `health-bad-overflow-${project}`, overflowGuard),
    );
    expect(overflowError.message).toMatch(/Horizontal overflow detected/);

    await page.setContent('<main><h1>Uno</h1></main>');
    const consoleGuard = attachConsoleGuard(page);
    await page.evaluate(() => {
      console.error('forced console failure');
    });
    await expect.poll(() => consoleGuard.errors.length).toBeGreaterThan(0);
    const consoleError = await failureOf(() =>
      expectHealthyView(page, `health-bad-console-${project}`, consoleGuard),
    );
    expect(consoleError.message).toMatch(/forced console failure/);
  } finally {
    restoreEnv(previous);
    fs.rmSync(capturePath, { force: true });
  }
});
