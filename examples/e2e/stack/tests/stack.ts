import fs from 'node:fs';

// Stands in for HTTP calls to the containers. A digest containing "broken" makes
// that component answer with an error, like a defective image.
export function component(name: 'app-a' | 'app-b'): { status: number } {
  const file = process.env.FIXTURE_STACK;
  const stack: Record<string, string> = file ? JSON.parse(fs.readFileSync(file, 'utf8')) : {};
  return { status: (stack[`image:${name}`] ?? '').includes('broken') ? 500 : 200 };
}
