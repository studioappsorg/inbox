/** Small building blocks shared by every screen (the rest come from @studioapps/ui). */

import { useCallback, useEffect, useRef, useState } from 'preact/hooks';
import { ApiError } from './api';

export type Loaded<T> = { state: 'loading' } | { state: 'error'; error: string } | { state: 'ready'; data: T };

/** Run `load` on mount (and when `reload` is called). A reload keeps showing what's there until
 * the fresh data arrives, so nothing jumps; new `deps` start from "loading". */
export function useLoad<T>(load: () => Promise<T>, deps: unknown[] = []): [Loaded<T>, () => void] {
  const [result, setResult] = useState<Loaded<T>>({ state: 'loading' });
  const [version, setVersion] = useState(0);
  const loadedFor = useRef<unknown[] | null>(null);
  useEffect(() => {
    let current = true;
    const previous = loadedFor.current;
    const same = previous !== null && previous.length === deps.length && deps.every((d, i) => Object.is(d, previous[i]));
    loadedFor.current = deps;
    if (!same) setResult({ state: 'loading' });
    load()
      .then((data) => current && setResult({ state: 'ready', data }))
      .catch((error: unknown) => current && setResult({ state: 'error', error: describe(error) }));
    return () => {
      current = false;
    };
  }, [...deps, version]);
  const reload = useCallback(() => setVersion((v) => v + 1), []);
  return [result, reload];
}

export class UserError extends Error {}

export function describe(error: unknown): string {
  if (error instanceof ApiError) return error.summary;
  if (error instanceof UserError) return error.message;
  if (error instanceof TypeError) return "Couldn't reach Inbox. Check your connection and try again.";
  return 'Something went wrong. Please try again.';
}

/** A busy flag and an error for one action at a time. */
export function useAction(): [boolean, string | null, (work: () => Promise<unknown>) => Promise<boolean>, (e: string | null) => void] {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try {
      await work();
      return true;
    } catch (e) {
      setError(describe(e));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return [busy, error, run, setError];
}

/** "a@b.com, Name <c@d.com>" → addresses. Unrecognisable parts are returned as `bad`. */
export function parseAddresses(text: string): { list: Array<{ name: string | null; email: string }>; bad: string[] } {
  const list: Array<{ name: string | null; email: string }> = [];
  const bad: string[] = [];
  for (const raw of text.split(/[,;\n]/)) {
    const part = raw.trim();
    if (!part) continue;
    const angled = /^(.*)<\s*([^<>\s]+@[^<>\s]+)\s*>$/.exec(part);
    const email = angled ? angled[2]! : part;
    const name = angled ? angled[1]!.trim().replace(/^"|"$/g, '') || null : null;
    if (/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) list.push({ name, email });
    else bad.push(part);
  }
  return { list, bad };
}

export function addressesText(list: Array<{ name: string | null; email: string }>): string {
  return list.map((a) => (a.name ? `${a.name} <${a.email}>` : a.email)).join(', ');
}
