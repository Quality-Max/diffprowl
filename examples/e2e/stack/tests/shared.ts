// Imported, directly or through app helpers, by every spec.
export function runPrefix(): string {
  return 'run-1';
}

export function label(text: string): string {
  return `${runPrefix()}:${text}`;
}
