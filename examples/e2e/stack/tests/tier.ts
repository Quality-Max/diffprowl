// Read by the configuration only: a smoke run adds a project grep made of a tag
// and extra spec-name patterns.
export function smokeGrep(): { grep?: RegExp } {
  if (process.env.FIXTURE_TIER !== 'smoke') return {};
  const extra = (process.env.FIXTURE_SMOKE_SPECS ?? '').split(',').filter(Boolean);
  return { grep: new RegExp(['@smoke', ...extra].join('|')) };
}
