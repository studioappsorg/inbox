/** The person's own look on Inbox's own install (the top bar's palette button). The work is in look.js
 * (a copy of StudioHub's /_hub/look.js), which index.html loads before anything is drawn. */

import { useEffect, useState } from 'preact/hooks';
import { api } from './api';

export type Mode = 'light' | 'dark';

export interface Look {
  mode: Mode | 'system';
  light: string;
  dark: string;
  /** Six hex digits, or "app": Inbox's own colour. */
  accent: string;
  buttons: 'left' | 'right';
}

interface Background { name: string; bg: string; surface: string; border: string; text: string }

export interface StudioLook {
  STANDARD: Look;
  BACKGROUNDS: Record<Mode, Record<string, Background>>;
  ACCENTS: Array<[hex: string, name: string]>;
  tokens: (look: Look, mode: Mode) => Record<string, string>;
  set: (look: Look | null) => void;
  sync: (look: Look | null) => void;
  current: () => Look | null;
  onSwitch: ((mode: Mode) => void) | null;
}

declare global {
  interface Window { StudioLook?: StudioLook }
}

export const look = (): StudioLook | undefined => window.StudioLook;

/** The look in use, or null for the standard one; follows changes made anywhere. */
export function useLook(): Look | null {
  const [, force] = useState(0);
  useEffect(() => {
    const changed = () => force((n) => n + 1);
    window.addEventListener('studiolook', changed);
    return () => window.removeEventListener('studiolook', changed);
  }, []);
  return look()?.current() ?? null;
}

/** The theme's colours as they are now, for what's drawn outside the page's own styles (the message
 * reader's frame). Follows light/dark and the person's look, wherever they're changed. */
export function useThemeColours(): ThemeColours {
  const [colours, setColours] = useState(themeColours);
  useEffect(() => {
    const read = () => setColours((was) => {
      const now = themeColours();
      return JSON.stringify(now) === JSON.stringify(was) ? was : now;
    });
    const watch = new MutationObserver(read);
    watch.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    window.addEventListener('studiolook', read);
    read();
    return () => { watch.disconnect(); window.removeEventListener('studiolook', read); };
  }, []);
  return colours;
}

const COLOURS = ['bg', 'surface', 'border', 'text', 'muted', 'link'] as const;
export type ThemeColours = Record<(typeof COLOURS)[number], string> & { dark: boolean };

function themeColours(): ThemeColours {
  const root = document.documentElement;
  const styles = getComputedStyle(root);
  const found = Object.fromEntries(COLOURS.map((c) => [c, styles.getPropertyValue(`--ui-${c}`).trim()]));
  return { ...found, dark: root.dataset.theme === 'dark' } as ThemeColours;
}

export const saveLook = (next: Look | null): Promise<unknown> =>
  next ? api('/me/look', 'PUT', next) : api('/me/look', 'DELETE');

/** Signed in on Inbox's own install: catch up with the look kept on the server, and keep Inbox's
 * own light/dark switch saved there too. */
export function startLook(): void {
  const kit = look();
  if (!kit) return;
  kit.onSwitch = (mode) => { void api('/me/look', 'PATCH', { mode }).catch(() => undefined); };
  void api<{ look: Look | null }>('/me/look').then((r) => kit.sync(r.look)).catch(() => undefined);
}
