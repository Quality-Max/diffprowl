import { label } from './shared';
import { component } from './stack';

export function searchLabel(term: string): string {
  return label(`search-${term}`);
}

export function appB() {
  return component('app-b');
}
