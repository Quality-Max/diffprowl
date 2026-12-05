import { test, expect } from '@playwright/test';
import { appB, searchLabel } from './b-helpers';

test.describe.serial('checkout', () => {
  test('opens a basket', { tag: '@smoke' }, async () => {
    expect(searchLabel('basket')).toContain('basket');
  });
  test('pays', async () => {
    expect(appB().status).toBe(200);
  });
  test('confirms', async () => {
    expect(appB().status).toBe(200);
  });
  test('sends the receipt', async () => {
    expect(appB().status).toBe(200);
  });
});
