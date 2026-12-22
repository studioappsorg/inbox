/**
 * Inbox's icons: simple line drawings, all drawn the same way (24-unit grid, 1.8 stroke, round
 * ends) and in one colour. In place of emoji, so every icon is the same size and has no coloured
 * parts. They draw in `currentColor`; styles.css (`.ic`) gives them the highlight colour chosen in
 * Appearance, and inside a filled or red button the button's own colour.
 *
 *   <Ic name="mail" />          an icon beside words: 1.15× the text, lined up with it
 *   <MailIcon /> …              the toolbar's, 22px
 */

import type { ComponentChildren } from 'preact';

const PATHS = {
  mail: <><rect x="3" y="5" width="18" height="14" rx="2.5" /><path d="m4 7 8 6 8-6" /></>,
  user: <><circle cx="12" cy="8.5" r="3.5" /><path d="M5 19.5c1.2-3.4 3.9-5 7-5s5.8 1.6 7 5" /></>,
  users: <><circle cx="9" cy="9" r="3" /><path d="M3.5 18.5c.9-2.8 3-4.2 5.5-4.2s4.6 1.4 5.5 4.2" /><path d="M15.5 6.3a3 3 0 0 1 0 5.4M17.5 14.6c1.5.6 2.5 1.9 3 3.9" /></>,
  calendar: <><rect x="3.5" y="5" width="17" height="15" rx="2.5" /><path d="M3.5 10h17M8 3v4M16 3v4" /></>,
  folder: <path d="M3.5 7.5a2 2 0 0 1 2-2h4l2 2.5h7a2 2 0 0 1 2 2v7.5a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" />,
  folders: <><path d="M6.5 9.5a2 2 0 0 1 2-2h3l1.8 2h5.7a2 2 0 0 1 2 2v6a2 2 0 0 1-2 2h-10.5a2 2 0 0 1-2-2z" /><path d="M3.5 15V7a2 2 0 0 1 2-2h3.5l1.5 1.5" /></>,
  note: <><path d="M6 3.5h9l4 4v11a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2v-13a2 2 0 0 1 2-2z" /><path d="M14.5 3.5v4.5H19M8 12.5h8M8 16h5" /></>,
  key: <><circle cx="8" cy="15" r="4" /><path d="m10.8 12.2 8.7-8.7M16.5 6.5l2.5 2.5M14 9l2 2" /></>,
  inbox: <><path d="M3.5 13.5 6 5.5h12l2.5 8v4a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2z" /><path d="M3.5 13.5h5l1.5 2.5h4l1.5-2.5h5" /></>,
  drafts: <><path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17z" /><path d="m14 8 3 3" /></>,
  sent: <path d="M20.5 3.5 10 14M20.5 3.5 14 20.5l-4-6.5-6.5-4z" />,
  archive: <><rect x="3" y="4.5" width="18" height="4.5" rx="1.5" /><path d="M5 9v9a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V9M10 13h4" /></>,
  junk: <><circle cx="12" cy="12" r="8.5" /><path d="m6 6 12 12" /></>,
  trash: <><path d="M4 6.5h16M9.5 6.5V4.5h5v2M6.5 6.5l.8 12a2 2 0 0 0 2 1.9h5.4a2 2 0 0 0 2-1.9l.8-12" /><path d="M10 10.5v6M14 10.5v6" /></>,
  attach: <path d="m20 11.5-7.6 7.6a5 5 0 0 1-7.1-7.1l8.3-8.3a3.3 3.3 0 0 1 4.7 4.7l-8.3 8.3a1.7 1.7 0 0 1-2.4-2.4l7.6-7.6" />,
  link: <><path d="M10 13.5a4 4 0 0 0 5.7.4l3-3a4 4 0 0 0-5.7-5.7l-1.6 1.6" /><path d="M14 10.5a4 4 0 0 0-5.7-.4l-3 3a4 4 0 0 0 5.7 5.7l1.6-1.6" /></>,
  globe: <><circle cx="12" cy="12" r="8.5" /><path d="M3.5 12h17M12 3.5c2.4 2.4 3.5 5.2 3.5 8.5s-1.1 6.1-3.5 8.5c-2.4-2.4-3.5-5.2-3.5-8.5S9.6 5.9 12 3.5z" /></>,
  lock: <><rect x="5" y="10.5" width="14" height="10" rx="2" /><path d="M8 10.5V7.5a4 4 0 0 1 8 0v3" /></>,
  unlock: <><rect x="5" y="10.5" width="14" height="10" rx="2" /><path d="M8 10.5V7.5a4 4 0 0 1 7.8-1.2" /></>,
  pin: <><path d="M9 3.5h6l-1 5.5 3.5 3.5v1.5h-11V12.5L10 9z" /><path d="M12 14v6.5" /></>,
  picture: <><rect x="3.5" y="4.5" width="17" height="15" rx="2.5" /><circle cx="9" cy="9.5" r="1.7" /><path d="m4 17.5 4.5-4.5 3.5 3.5 2.5-2.5 5.5 5" /></>,
  file: <><path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z" /><path d="M14 3.5V8.5h5" /></>,
  'file-text': <><path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z" /><path d="M14 3.5V8.5h5M8.5 12.5h7M8.5 16h7" /></>,
  'file-pdf': <><path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z" /><path d="M14 3.5V8.5h5M8.5 16.5v-4h1.5a1.3 1.3 0 0 1 0 2.6H8.5" /></>,
  film: <><rect x="3.5" y="4.5" width="17" height="15" rx="2" /><path d="M8 4.5v15M16 4.5v15M3.5 9h4.5M3.5 15h4.5M16 9h4.5M16 15h4.5" /></>,
  music: <><path d="M9 17.5V5.5l11-2v12" /><circle cx="6.5" cy="17.5" r="2.5" /><circle cx="17.5" cy="15.5" r="2.5" /></>,
  sheet: <><rect x="3.5" y="4.5" width="17" height="15" rx="2" /><path d="M3.5 9.5h17M3.5 14.5h17M9.5 9.5v10" /></>,
  slides: <><rect x="3" y="4" width="18" height="12" rx="2" /><path d="M12 16v4M8 20h8" /></>,
  zip: <><path d="M6 3.5h8.5l4.5 4.5v12.5H6a1 1 0 0 1-1-1v-15a1 1 0 0 1 1-1z" /><path d="M10 3.5v2M10 7.5v2M10 11.5v2M9 15.5h2v2.5H9z" /></>,
  upload: <><path d="M12 15.5V4.5M7.5 9 12 4.5 16.5 9" /><path d="M4.5 15v3a2 2 0 0 0 2 2h11a2 2 0 0 0 2-2v-3" /></>,
  pencil: <><path d="M4 20h4L19 9a2.1 2.1 0 0 0-3-3L5 17z" /><path d="m14 8 3 3" /></>,
  sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4" /></>,
  moon: <path d="M19.5 14.5A8 8 0 0 1 9.5 4.5a8 8 0 1 0 10 10z" />,
  check: <path d="m4.5 12.5 5 5 10-11" />,
  'check-circle': <><circle cx="12" cy="12" r="8.5" /><path d="m8 12.2 2.8 2.8 5.2-5.8" /></>,
  x: <path d="M6 6l12 12M18 6 6 18" />,
  'x-circle': <><circle cx="12" cy="12" r="8.5" /><path d="m9 9 6 6M15 9l-6 6" /></>,
  info: <><circle cx="12" cy="12" r="8.5" /><path d="M12 11v5.5M12 7.8v.2" /></>,
  question: <><circle cx="12" cy="12" r="8.5" /><path d="M9.6 9.5a2.5 2.5 0 1 1 3.4 2.3c-.6.3-1 .8-1 1.5v.5M12 16.8v.2" /></>,
  dot: <circle cx="12" cy="12" r="1.6" />,
  star: <path d="m12 3.8 2.5 5.2 5.6.7-4.1 3.9 1 5.6-5-2.7-5 2.7 1-5.6-4.1-3.9 5.6-.7z" />,
  reply: <><path d="M9.5 6 4 11.5 9.5 17" /><path d="M4 11.5h9.5a6 6 0 0 1 6 6v1" /></>,
  forward: <><path d="M14.5 6 20 11.5 14.5 17" /><path d="M20 11.5h-9.5a6 6 0 0 0-6 6v1" /></>,
  'chevron-left': <path d="M14.5 5.5 8 12l6.5 6.5" />,
  'chevron-right': <path d="M9.5 5.5 16 12l-6.5 6.5" />,
  checklist: <><rect x="3.5" y="4" width="6" height="6" rx="1.5" /><path d="m5 7 1.2 1.2L8.5 6M12.5 7h8M12.5 17h8" /><rect x="3.5" y="14" width="6" height="6" rx="1.5" /></>,
  quote: <path d="M5.5 5v14M9.5 8h9M9.5 12h9M9.5 16h6" />,
  'reply-all': <><path d="M7.5 6 2 11.5 7.5 17" /><path d="M12.5 6 7 11.5l5.5 5.5" /><path d="M7 11.5h8.5a6 6 0 0 1 6 6v1" /></>,
  unread: <><path d="M20.5 11v6a2 2 0 0 1-2 2h-13a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2H14" /><path d="m4 7.5 8 6 3.5-2.6" /><circle cx="19" cy="6" r="2.5" fill="currentColor" /></>,
  code: <path d="M8 6.5 2.5 12 8 17.5M16 6.5l5.5 5.5-5.5 5.5M13.5 5l-3 14" />,
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
  plus: <path d="M12 5v14M5 12h14" />,
} satisfies Record<string, ComponentChildren>;

export type IconName = keyof typeof PATHS;

/** One icon, sized to the words beside it. `filled` fills it too (a set star). */
export function Ic({ name, filled = false, label }: { name: IconName; filled?: boolean; label?: string }) {
  return (
    <svg class={`ic ic--${name}`} viewBox="0 0 24 24" fill={filled ? 'currentColor' : 'none'} stroke="currentColor"
         stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" focusable="false"
         {...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' })}>
      {label && <title>{label}</title>}
      {PATHS[name]}
    </svg>
  );
}

function Rail({ name }: { name: IconName }) {
  return (
    <svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="currentColor" stroke-width="1.8"
         stroke-linecap="round" stroke-linejoin="round" aria-hidden="true" focusable="false">
      {PATHS[name]}
    </svg>
  );
}

export const MailIcon = () => <Rail name="mail" />;
export const ContactsIcon = () => <Rail name="user" />;
export const CalendarIcon = () => <Rail name="calendar" />;
export const FilesIcon = () => <Rail name="folder" />;
export const NotesIcon = () => <Rail name="note" />;
export const VaultIcon = () => <Rail name="key" />;
