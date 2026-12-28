import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { defineConfig } from '@playwright/test';

const localLibDir = path.join(os.homedir(), '.local', 'lib');
if (fs.existsSync(localLibDir)) {
  const current = process.env.LD_LIBRARY_PATH;
  if (!current || !current.split(':').includes(localLibDir)) {
    process.env.LD_LIBRARY_PATH = current ? `${localLibDir}:${current}` : localLibDir;
  }
}

export default defineConfig({
  testDir: 'tests/e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  reporter: process.env.COMPASS_ARTIFACTS_DIR
    ? [
        ['list'],
        [
          'json',
          {
            outputFile: path.join(
              process.env.COMPASS_ARTIFACTS_DIR,
              `criterion-tests-playwright-${process.pid}-${Date.now()}.json`
            ),
          },
        ],
      ]
    : 'list',
  globalSetup: './tests/e2e/helpers/agentEyes.ts',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'on-first-retry',
  },
  webServer: {
    command: 'VITE_ENABLE_KITCHEN=1 npm run build -- --emptyOutDir && npm run preview',
    url: 'http://127.0.0.1:4173',
    reuseExistingServer: false,
  },
  projects: [
    {
      name: 'mobile',
      use: {
        browserName: 'chromium',
        viewport: { width: 375, height: 812 },
        isMobile: true,
        hasTouch: true,
        deviceScaleFactor: 3,
      },
    },
    {
      name: 'desktop',
      use: {
        browserName: 'chromium',
        viewport: { width: 1280, height: 800 },
      },
    },
  ],
});
