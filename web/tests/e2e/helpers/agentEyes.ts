import fs from 'node:fs';
import path from 'node:path';
import { expect, test, type Page } from '@playwright/test';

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
