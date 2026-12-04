// Collection-time calendar values. FIXTURE_TODAY pins today's date (YYYY-MM-DD).
export function today(): Date {
  return process.env.FIXTURE_TODAY ? new Date(`${process.env.FIXTURE_TODAY}T12:00:00Z`) : new Date();
}

// The next daylight-saving switch in the EU zone: last Sunday of March or October.
export function nextSwitch(): string {
  const now = today();
  const candidates = [now.getUTCFullYear(), now.getUTCFullYear() + 1].flatMap(year =>
    [2, 9].map(month => {
      const last = new Date(Date.UTC(year, month + 1, 0));
      last.setUTCDate(last.getUTCDate() - last.getUTCDay());
      return last;
    }));
  return candidates.find(day => day >= now)!.toISOString().slice(0, 10);
}

export function isWeekend(): boolean {
  return [0, 6].includes(today().getUTCDay());
}
