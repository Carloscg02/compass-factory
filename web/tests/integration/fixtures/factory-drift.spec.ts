import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { captureMobileEvidence, DIST_DIR } from '../../e2e/helpers/agentEyes';

test('refuses to publish a capture when the build changes', async ({ page }) => {
  const dir = process.env.COMPASS_ARTIFACTS_DIR;
  if (!dir) throw new Error('COMPASS_ARTIFACTS_DIR is required for Factory fixtures');
  const before = fs.readdirSync(dir).sort();
  const probe = path.join(DIST_DIR, 'drift-probe.txt');
  await page.setContent('<main><h1>Drift view</h1></main>');
  fs.writeFileSync(probe, 'drift');
  try {
    let capturedError: unknown;
    try {
      await captureMobileEvidence(page, 'drift-case');
    } catch (error) {
      capturedError = error;
    }
    expect(String(capturedError)).toContain('The build changed during verification');
    expect(fs.readdirSync(dir).sort()).toEqual(before);
    expect(fs.existsSync(path.join(dir, 'drift-case.png'))).toBe(false);
    expect(fs.existsSync(path.join(dir, 'drift-case.png.sha256'))).toBe(false);
  } finally {
    fs.rmSync(probe, { force: true });
  }
});
