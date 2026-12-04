import fs from 'node:fs';

export function checkStack() {
  const file = process.env.FIXTURE_STACK;
  if (file && !fs.existsSync(file)) throw new Error('the stack description is missing');
}
