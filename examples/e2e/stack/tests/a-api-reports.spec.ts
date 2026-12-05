import { test, expect } from '@playwright/test';
import { summarize } from './util';
import type { Report } from './types';
import { isWeekend } from './dates';
import { appA } from './a-helpers';

const report: Report = { name: 'daily', rows: 4 };

test('summarizes a report', async () => {
  expect(appA().status).toBe(200);
  expect(summarize(report)).toBe('daily:4');
});

test.describe('weekday batch', () => {
  test.skip(isWeekend(), 'the batch runs on weekdays only');
  test('exports the batch', async () => {
    expect(summarize({ name: 'batch', rows: 1 })).toBe('batch:1');
  });
});
