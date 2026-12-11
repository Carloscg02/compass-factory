import { test } from '@playwright/test';
import { attachConsoleGuard, expectHealthyView } from './helpers/agentEyes.ts';
import { mockApi } from './helpers/mockApi.ts';

test('home view is healthy across viewports', async ({ page }) => {
  await mockApi(page);
  const guard = attachConsoleGuard(page);
  await page.goto('/');
  await expectHealthyView(page, 'home', guard);
});
