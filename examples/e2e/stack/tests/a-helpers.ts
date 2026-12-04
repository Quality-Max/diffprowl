import { label } from './shared';
import { component } from './stack';
export * from './cycle-a';

export function orderLabel(id: number): string {
  return label(`order-${id}`);
}

export function appA() {
  return component('app-a');
}
