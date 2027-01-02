import path from 'node:path';
import { fileURLToPath } from 'node:url';
import base from '../../../playwright.config';

const here = path.dirname(fileURLToPath(import.meta.url));
const webRoot = path.resolve(here, '../../..');
const webServer = base.webServer as {
  command: string;
  url: string;
  reuseExistingServer: boolean;
};

export default {
  ...base,
  testDir: here,
  testMatch: /factory-.*\.spec\.ts$/,
  fullyParallel: false,
  workers: 1,
  globalSetup: path.resolve(webRoot, 'tests/e2e/helpers/agentEyes.ts'),
  outputDir: path.resolve(webRoot, 'test-results', 'factory-fixture'),
  webServer: { ...webServer, cwd: webRoot },
};
