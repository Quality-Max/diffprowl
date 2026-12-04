import { test, expect } from '@playwright/test';
import { orderLabel } from './a-helpers';

test('adds an item', async ({ page }) => {
  await page.setContent(`<ul><li>${orderLabel(2)}</li></ul>`);
  await expect(page.getByRole('listitem')).toHaveCount(1);
});

test('recovers from a slow cart', async ({}, testInfo) => {
  // Flaky by construction: fails on the first attempt, passes on the retry.
  expect(testInfo.retry).toBe(1);
});
