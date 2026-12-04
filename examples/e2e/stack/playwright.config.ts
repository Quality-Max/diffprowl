import { defineConfig } from '@playwright/test';
import { smokeGrep } from './tests/tier';

// The smoke tier is chosen by environment variables, as in the application CI.
const grep = smokeGrep();

export default defineConfig({
  testDir: './tests',
  retries: 1,
  workers: '100%',
  globalSetup: './tests/global-setup.ts',
  globalTeardown: './tests/global-teardown.ts',
  reporter: [
    ['list'],
    ['junit', { outputFile: 'test-results/junit.xml' }],
    ...(process.env.DIFFPROWL_PLAYWRIGHT_REPORTER ? [[process.env.DIFFPROWL_PLAYWRIGHT_REPORTER] as [string]] : []),
  ],
  projects: [
    { name: 'a-ui', testMatch: /a-ui-.*\.spec\.ts/, use: { browserName: 'chromium' }, ...grep },
    { name: 'b-ui', testMatch: /b-ui-.*\.spec\.ts/, use: { browserName: 'chromium' }, ...grep },
    { name: 'a-api', testMatch: /a-api-.*\.spec\.ts/, ...grep },
    { name: 'b-api', testMatch: /b-api-.*\.spec\.ts/, ...grep },
  ],
});
