/**
 * A small client-side router: the address bar is the state. The server answers
 * every app path with index.html, so links, reloads and bookmarks all work.
 */

import type { ComponentChildren } from 'preact';
import { useEffect, useState } from 'preact/hooks';

/** Where the app lives: "" on its own, "/inbox" behind StudioHub (index.html says). */
export const BASE: string = ((window as unknown as { __BASE__?: string }).__BASE__ ?? '').replace(/\/$/, '');

/** True behind StudioHub: it signs people in and manages who can use the app. */
export const HUB: boolean = (window as unknown as { __HUB__?: boolean }).__HUB__ === true;

/** An app path ("/mail") as a full address path ("/inbox/mail" behind StudioHub). */
/** The business's own area: Owner on its own install (as in AstrologyStudio), Settings behind
 * StudioHub, where the hub's Settings sits beside it. */
export const OWNER: string = HUB ? '/settings' : '/owner';
export const OWNER_LABEL: string = HUB ? 'Settings' : 'Owner';

const RENAMED: Record<string, string> = { sending: 'email', branding: 'business' };

/** A section of the owner's area, from its name or an older /settings/… address. */
export function ownerPath(section: string): string {
  const name = section.replace(/^\/?(settings|owner)\/?/, '').replace(/^\//, '');
  const [first = '', ...rest] = name.split('/');
  return [OWNER, RENAMED[first] ?? first, ...rest].filter(Boolean).join('/');
}

export function href(path: string): string {
  return BASE + path;
}

function appPath(): string {
  const path = location.pathname;
  return BASE && path.startsWith(BASE) ? path.slice(BASE.length) || '/' : path;
}

const listeners = new Set<() => void>();
const notify = () => listeners.forEach((listener) => listener());
window.addEventListener('popstate', notify);

type LeaveGuard = () => Promise<unknown> | void;
let leaveGuard: LeaveGuard | null = null;

/**
 * Lets a screen finish something (like saving) before the app moves to another screen.
 * Returns a function that removes the guard. One at a time: the newest replaces any other.
 */
export function onLeave(guard: LeaveGuard): () => void {
  leaveGuard = guard;
  return () => {
    if (leaveGuard === guard) leaveGuard = null;
  };
}

/** Go to `to` within the app, once any `onLeave` guard has finished. */
export function navigate(to: string, { replace = false } = {}): void {
  if (to === appPath() + location.search) return;
  const go = () => {
    history[replace ? 'replaceState' : 'pushState'](null, '', BASE + to);
    notify();
  };
  const guard = leaveGuard;
  if (!guard) return go();
  leaveGuard = null;
  Promise.resolve()
    .then(guard)
    .catch(() => undefined) // a failed save still lets you leave; the editor showed the error
    .finally(go);
}

/**
 * The app path, without the query. The screen redraws when either changes: `/mail/x?folder=a`
 * to `?folder=b` keeps the path the same, and must still show the other folder.
 */
export function usePath(): string {
  const [where, setWhere] = useState(appPath() + location.search);
  useEffect(() => {
    const update = () => setWhere(appPath() + location.search);
    listeners.add(update);
    return () => {
      listeners.delete(update);
    };
  }, []);
  const at = where.indexOf('?');
  return at < 0 ? where : where.slice(0, at);
}

/** `match('/campaigns/:id', '/campaigns/cmp_1')` → `{ id: 'cmp_1' }`; null when it doesn't match. */
export function match(pattern: string, path: string): Record<string, string> | null {
  const want = pattern.split('/').filter(Boolean);
  const got = path.split('/').filter(Boolean);
  if (want.length !== got.length) return null;
  const params: Record<string, string> = {};
  for (const [i, part] of want.entries()) {
    if (part.startsWith(':')) params[part.slice(1)] = decodeURIComponent(got[i]!);
    else if (part !== got[i]) return null;
  }
  return params;
}

interface LinkProps {
  href: string;
  children: ComponentChildren;
  class?: string;
  'aria-current'?: 'page';
  'aria-label'?: string;
}

/** An ordinary link that navigates in-app on a plain left click. */
export function Link({ href, children, ...rest }: LinkProps) {
  const onClick = (event: MouseEvent) => {
    if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    navigate(href);
  };
  return (
    <a href={BASE + href} onClick={onClick} {...rest}>
      {children}
    </a>
  );
}
