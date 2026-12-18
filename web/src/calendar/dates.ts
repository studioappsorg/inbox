/**
 * Days and times for the calendar. Everything is local to the browser, as plain strings the
 * server also speaks: a day "2026-12-21", a moment "2026-12-21T10:00".
 */

export const DAY_MS = 86_400_000;
export const WEEKDAYS = ['mo', 'tu', 'we', 'th', 'fr', 'sa', 'su'] as const;
export type Weekday = (typeof WEEKDAYS)[number];

const pad = (n: number) => String(n).padStart(2, '0');

export function dayOf(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}
export function momentOf(d: Date): string {
  return `${dayOf(d)}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
export function parseDay(s: string): Date {
  const [y, m, d] = s.slice(0, 10).split('-').map(Number);
  return new Date(y!, (m ?? 1) - 1, d ?? 1);
}
export function parseMoment(s: string): Date {
  const d = parseDay(s);
  const [h, mi] = (s.slice(11, 16) || '00:00').split(':').map(Number);
  d.setHours(h ?? 0, mi ?? 0, 0, 0);
  return d;
}
export function addDays(d: Date, n: number): Date {
  const out = new Date(d);
  out.setDate(out.getDate() + n);
  return out;
}
export function addMinutes(d: Date, n: number): Date {
  return new Date(d.getTime() + n * 60_000);
}
export function today(): string {
  return dayOf(new Date());
}
export function isValidDay(s: string | null): s is string {
  return !!s && /^\d{4}-\d{2}-\d{2}$/.test(s) && !Number.isNaN(parseDay(s).getTime());
}

/** 0 for Monday … 6 for Sunday. */
export function weekdayIndex(d: Date): number {
  return (d.getDay() + 6) % 7;
}
export function weekStart(d: Date, first: 'mo' | 'su'): Date {
  const back = first === 'mo' ? weekdayIndex(d) : d.getDay();
  return addDays(new Date(d.getFullYear(), d.getMonth(), d.getDate()), -back);
}
export function monthGridStart(d: Date, first: 'mo' | 'su'): Date {
  return weekStart(new Date(d.getFullYear(), d.getMonth(), 1), first);
}

export function minutesInto(d: Date): number {
  return d.getHours() * 60 + d.getMinutes();
}

const timeFmt = new Intl.DateTimeFormat(undefined, { hour: 'numeric', minute: '2-digit' });
const dayFmt = new Intl.DateTimeFormat(undefined, { weekday: 'short', day: 'numeric' });
const longFmt = new Intl.DateTimeFormat(undefined, { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric' });
const monthFmt = new Intl.DateTimeFormat(undefined, { month: 'long', year: 'numeric' });
const shortMonthFmt = new Intl.DateTimeFormat(undefined, { day: 'numeric', month: 'short' });

export const showTime = (d: Date) => timeFmt.format(d);
export const showDay = (d: Date) => dayFmt.format(d);
export const showLong = (d: Date) => longFmt.format(d);
export const showMonth = (d: Date) => monthFmt.format(d);
export const showShort = (d: Date) => shortMonthFmt.format(d);
export function showHour(h: number): string {
  return timeFmt.format(new Date(2000, 0, 1, h, 0)).replace(':00', '');
}

/** "Mon 21 Dec, 10:00 – 11:00", or the days for an all-day event. */
export function showWhen(start: string, end: string, allDay: boolean): string {
  const s = parseMoment(start);
  const e = parseMoment(end);
  if (allDay) {
    const last = addDays(e, -1);
    return dayOf(last) === dayOf(s) ? `${showLong(s)}, all day` : `${showShort(s)} – ${showShort(last)}, all day`;
  }
  if (dayOf(s) === dayOf(e)) return `${showLong(s)}, ${showTime(s)} – ${showTime(e)}`;
  return `${showShort(s)} ${showTime(s)} – ${showShort(e)} ${showTime(e)}`;
}

export function reminderText(m: number): string {
  if (m === 0) return 'At the start';
  if (m % 1440 === 0) return m === 1440 ? '1 day before' : `${m / 1440} days before`;
  if (m % 60 === 0) return m === 60 ? '1 hour before' : `${m / 60} hours before`;
  return `${m} minutes before`;
}
export const REMINDERS: number[] = [0, 5, 10, 15, 30, 60, 120, 1440, 2880];
