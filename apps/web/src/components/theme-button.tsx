'use client';
import { Moon, Sun } from 'lucide-react';
import { setTheme, useDark } from '@/lib/theme';

export function ThemeButton() {
  const dark = useDark(), label = dark ? 'Use light colours' : 'Use dark colours';
  return <button className="icon-btn" aria-label={label} title={label} onClick={() => setTheme(dark ? 'light' : 'dark')}>{dark ? <Sun size={16} /> : <Moon size={16} />}</button>;
}
