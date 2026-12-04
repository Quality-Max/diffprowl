import { test, expect } from '@playwright/test';
// The formatter lives with the reporting scripts, which the scope lists as inert.
import { formatRow } from '../scripts/report/format';
const { legacyCode } = require('./legacy');

test('formats a legacy row', async () => {
  expect(formatRow(legacyCode)).toBe('[L-1]');
});

test('known defect: rejects an empty code', async () => {
  test.fail();
  expect(formatRow('')).toBe('rejected');
});
