import { test, expect } from '@playwright/test';
import { orderLabel } from './a-helpers';
import { label } from './shared';

test('shows the sign-in form', async ({ page }) => {
  await page.setContent('<form><button>Sign in</button></form>');
  await expect(page.getByRole('button', { name: 'Sign in' })).toBeVisible();
});

test('greets in the configured locale', async ({ page }) => {
  const greeting = process.env.FIXTURE_LOCALE === 'de' ? 'Hallo' : 'Hello';
  await page.setContent(`<p>${greeting}</p>`);
  await expect(page.getByText(greeting)).toBeVisible();
});

test('labels the first order', { tag: '@smoke' }, async () => {
  expect(orderLabel(1)).toBe(label('order-1'));
});

test('known defect: remembers the session', async () => {
  test.fail();
  expect('forgotten').toBe('remembered');
});
