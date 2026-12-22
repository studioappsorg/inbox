/** The person's own look on Inbox's own install (My settings > Appearance). The work is in look.js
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
