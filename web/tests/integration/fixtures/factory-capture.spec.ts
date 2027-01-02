import fs from 'node:fs';
import path from 'node:path';
import { expect, test } from '@playwright/test';
import { buildDigest, captureMobileEvidence } from '../../e2e/helpers/agentEyes';

function stagingDir(): string {
  const dir = process.env.COMPASS_ARTIFACTS_DIR;
  if (!dir) throw new Error('COMPASS_ARTIFACTS_DIR is required for Factory fixtures');
  return dir;
}

test.describe('Factory capture contract', () => {
  test('captures only the first two distinct valid labels on mobile', async ({ page }) => {
    const dir = stagingDir();
    await page.setContent('<main><h1>Synthetic Factory view</h1></main>');

    if (test.info().project.name === 'desktop') {
      for (const label of ['valid-one', 'valid-two', 'valid-third']) {
        await captureMobileEvidence(page, label);
      }
      expect(fs.readdirSync(dir)).toEqual([]);
      return;
    }

    for (const label of ['valid-one', 'valid-two', 'valid-third']) {
      await captureMobileEvidence(page, label);
    }
    const digest = buildDigest();
    for (const label of ['valid-one', 'valid-two']) {
      const image = path.join(dir, `${label}.png`);
      const sidecar = `${image}.sha256`;
      expect(fs.existsSync(image)).toBe(true);
      expect(fs.statSync(image).size).toBeGreaterThan(0);
      expect(fs.readFileSync(sidecar, 'utf8')).toBe(digest);
    }
    expect(fs.existsSync(path.join(dir, 'valid-third.png'))).toBe(false);
  });

  test.describe('retry handling', () => {
    test.describe.configure({ retries: 1 });

    test('replaces a saved capture on retry without duplicates', async ({ page }) => {
      if (test.info().project.name !== 'mobile') return;
      const dir = stagingDir();
      await page.setContent('<main><h1>Retry view</h1></main>');
      const label = 'valid-one';
      const image = path.join(dir, `${label}.png`);
      const sidecar = `${image}.sha256`;
      if (test.info().retry === 0) {
        fs.rmSync(image, { force: true });
        fs.rmSync(sidecar, { force: true });
      }
      await captureMobileEvidence(page, label);
      if (test.info().retry === 0) throw new Error('force retry after capture');

      expect(fs.existsSync(image)).toBe(true);
      expect(fs.readFileSync(sidecar, 'utf8')).toBe(buildDigest());
      const matches = fs.readdirSync(dir).filter((entry) => entry.startsWith(`${label}.png`));
      expect(matches.sort()).toEqual([`${label}.png`, `${label}.png.sha256`]);
    });
  });
});
