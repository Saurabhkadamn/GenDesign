'use client';
import { useSyncExternalStore } from 'react';

const KEY = 'theme', system = '(prefers-color-scheme: dark)';
const listeners = new Set<() => void>();
const dark = () => (document.documentElement.dataset.theme ?? (matchMedia(system).matches ? 'dark' : 'light')) === 'dark';
function watch(changed: () => void) {
  listeners.add(changed);
  matchMedia(system).addEventListener('change', changed);
  return () => {
    listeners.delete(changed);
    matchMedia(system).removeEventListener('change', changed);
  };
}
export const useDark = () => useSyncExternalStore(watch, dark, () => false);
export function setTheme(value: 'light' | 'dark') {
  document.documentElement.dataset.theme = value;
  try {
    localStorage.setItem(KEY, value);
  } catch {
    // Private windows may refuse storage. The choice then lasts until the page closes.
  }
  listeners.forEach((changed) => changed());
}
