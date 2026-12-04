import { test, expect } from '@playwright/test';
// A spec of app B's project that uses app A's helpers.
import { orderLabel, cycleDepth } from './a-helpers';
import { searchLabel } from './b-helpers';

test('links a search to an order', async ({ page }) => {
  await page.setContent(`<a href="#">${orderLabel(3)}</a><span>${searchLabel('3')}</span>`);
  await expect(page.getByRole('link')).toHaveText(orderLabel(3));
  expect(cycleDepth()).toBe(2);
});
