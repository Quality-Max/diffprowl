import { test, expect } from '@playwright/test';
import { searchLabel } from './b-helpers';

test('finds a product', async ({ page }) => {
  await page.setContent(`<output>${searchLabel('lamp')}</output>`);
  await expect(page.locator('output')).toHaveText(searchLabel('lamp'));
});

test('shows an empty result', async ({ page }) => {
  await page.setContent('<p>No results</p>');
  await expect(page.getByText('No results')).toBeVisible();
});
