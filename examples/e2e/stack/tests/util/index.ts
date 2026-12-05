import type { Report } from '../types';

export function summarize(report: Report): string {
  return `${report.name}:${report.rows}`;
}
