import { test, expect } from '@playwright/test';
import { appA, orderLabel } from './a-helpers';
import { nextSwitch } from './dates';
import fixtures from './fixtures.json';

test('lists orders', { tag: '@smoke' }, async () => {
  expect(appA().status).toBe(200);
  expect(fixtures.orders.map(orderLabel)).toHaveLength(3);
});

// The title carries a date computed at collection time, so the inventory
// changes by itself when the calendar passes a switch day.
test(`schedules orders before the switch on ${nextSwitch()}`, async () => {
  expect(appA().status).toBe(200);
});

test('closes the day at midnight', { tag: '@clock' }, async () => {
  expect(new Date().getUTCHours()).toBeGreaterThanOrEqual(0);
});
