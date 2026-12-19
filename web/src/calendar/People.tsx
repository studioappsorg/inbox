/**
 * Who's invited, and when they're free: the People part of an event's pop-up. People in the
 * business come up as you type; anyone else by their email address. Beside them, that day's
 * busy times (only the times, never what), and Find a time to step to the next slot that suits
 * everyone in the business.
 */

import { Ic } from '../icons';
import { Button } from '@studioapps/ui';
import { useEffect, useMemo, useState } from 'preact/hooks';
import { api, TZ, type Attendee, type AttendeeStatus, type Busy, type Person } from '../api';
import { addDays, addMinutes, dayOf, momentOf, parseMoment, showTime } from './dates';

export const STATUS_WORD: Record<AttendeeStatus, string> = {
  accepted: 'Going', tentative: 'Maybe', declined: 'Not going', 'needs-action': 'Not answered',
};
export const STATUS_MARK: Record<AttendeeStatus, preact.ComponentChildren> = {
  accepted: <Ic name="check" />, tentative: <Ic name="question" />, declined: <Ic name="x" />, 'needs-action': <Ic name="dot" />,
};

let directory: Promise<Person[]> | null = null;
/** Everyone with a mailbox here (loaded once). */
export function usePeople(): Person[] {
  const [people, setPeople] = useState<Person[]>([]);
  useEffect(() => {
    directory ??= api<{ data: Person[] }>('/calendar/people').then((r) => r.data).catch(() => []);
    void directory.then(setPeople);
  }, []);
  return people;
}

const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

export function PeopleField({ value, onValue, start, end, allDay, workStart, workEnd, onFindTime, existing }: {
  value: Person[];
  onValue: (people: Person[]) => void;
  start: string;
  end: string;
  allDay: boolean;
  workStart: number;
  workEnd: number;
  onFindTime: (start: string, end: string) => void;
  /** Their answers so far, when changing an event. */
  existing?: Attendee[];
}) {
  const people = usePeople();
  const [typed, setTyped] = useState('');
  const [problem, setProblem] = useState<string | null>(null);
  const known = new Map(people.map((p) => [p.email, p]));
  const add = (raw: string) => {
    const text = raw.trim().replace(/,$/, '');
    if (!text) return;
    const match = people.find((p) => p.email === text.toLowerCase() || p.name.toLowerCase() === text.toLowerCase());
    const email = (match?.email ?? text).toLowerCase();
    if (!EMAIL.test(email)) {
      setProblem(`${text} doesn't look like an email address`);
      return;
    }
    if (value.length >= 19) {
      setProblem('An event can have up to 20 people');
      return;
    }
    setProblem(null);
    if (!value.some((p) => p.email === email)) onValue([...value, { email, name: match?.name ?? '' }]);
    setTyped('');
  };
  const answers = new Map((existing ?? []).map((a) => [a.email, a.status]));
  const day = start.slice(0, 10);
  const inside = value.filter((p) => known.has(p.email) && !known.get(p.email)?.team);
  const [busy, setBusy] = useState<Record<string, Busy[] | null>>({});
  const key = inside.map((p) => p.email).join(',');
  useEffect(() => {
    if (!inside.length) { setBusy({}); return; }
    let live = true;
    void api<{ data: Record<string, Busy[] | null> }>('/calendar/freebusy', 'POST', {
      emails: inside.map((p) => p.email), start: day, end: dayOf(addDays(parseMoment(day), 13)), tz: TZ,
    }).then((r) => live && setBusy(r.data)).catch(() => undefined);
    return () => { live = false; };
  }, [key, day]);

  // The next slot as long as this one, in working hours, that nobody in the business is busy in.
  const findTime = () => {
    const length = parseMoment(end).getTime() - parseMoment(start).getTime();
    const blocks = Object.values(busy).flatMap((b) => b ?? []).map((b) => [parseMoment(b.start).getTime(), parseMoment(b.end).getTime()] as const);
    let at = parseMoment(start);
    at = addMinutes(at, 30 - (at.getMinutes() % 30 || 30));
    for (let i = 0; i < 14 * 48; i++, at = addMinutes(at, 30)) {
      const from = at.getTime();
      const to = from + length;
      const s = at.getHours() + at.getMinutes() / 60;
      const e = s + length / 3_600_000;
      if (s < workStart || e > workEnd || at.getDay() === 0 || at.getDay() === 6) continue;
      if (blocks.every(([b0, b1]) => to <= b0 || from >= b1)) {
        onFindTime(momentOf(at), momentOf(new Date(to)));
        return;
      }
    }
    setProblem("There's no time in the next two weeks when everyone's free.");
  };

  const dayBusy = (email: string) => (busy[email] ?? []).filter((b) => b.start.slice(0, 10) <= day && b.end.slice(0, 10) >= day);
  const span = Math.max(1, workEnd - workStart);
  const pos = (m: string) => {
    const t = parseMoment(m);
    const h = dayOf(t) < day ? 0 : dayOf(t) > day ? 24 : t.getHours() + t.getMinutes() / 60;
    return Math.max(0, Math.min(100, ((h - workStart) / span) * 100));
  };
  const suggestions = useMemo(
    () => people.filter((p) => !value.some((v) => v.email === p.email) && (!typed || `${p.name} ${p.email}`.toLowerCase().includes(typed.toLowerCase()))).slice(0, 8),
    [people, value, typed],
  );

  return (
    <div class="people">
      <label class="field"><span>People</span>
        <div class="people__box">
          {value.map((p) => {
            const status = answers.get(p.email);
            return (
              <span key={p.email} class="people__chip" title={p.email}>
                {status && <span class={`people__status people__status--${status}`} title={STATUS_WORD[status]}>{STATUS_MARK[status]}</span>}
                {p.name || known.get(p.email)?.name || p.email}
                <button type="button" aria-label={`Take ${p.name || p.email} off`} onClick={() => onValue(value.filter((x) => x.email !== p.email))}>×</button>
              </span>
            );
          })}
          <input list="people-list" value={typed} placeholder={value.length ? 'Add someone' : 'Names or email addresses'}
                 onInput={(e) => { setTyped(e.currentTarget.value); if (e.currentTarget.value.endsWith(',')) add(e.currentTarget.value); }}
                 onKeyDown={(e) => { if (e.key === 'Enter' || e.key === 'Tab') { if (typed.trim()) { e.preventDefault(); add(typed); } } }}
                 onBlur={() => typed.trim() && add(typed)} />
          <datalist id="people-list">
            {suggestions.map((p) => <option key={p.email} value={p.email}>{p.name}{p.team ? ' (team)' : ''}</option>)}
          </datalist>
        </div>
      </label>
      {problem && <small class="field__error">{problem}</small>}
      {value.length > 0 && <small class="muted">They'll get an invitation when you save: people here in their calendar, others by email.</small>}
      {inside.length > 0 && !allDay && (
        <div class="busy">
          <div class="busy__head">
            <Button onClick={findTime}>Find a time</Button>
            <div class="busy__scale" aria-hidden="true">{Array.from({ length: span + 1 }, (_, i) => <i key={i} style={{ left: `${(i / span) * 100}%` }}>{i % 2 === 0 ? workStart + i : ''}</i>)}</div>
          </div>
          {inside.map((p) => (
            <div key={p.email} class="busy__row">
              <span class="busy__who">{known.get(p.email)?.name ?? p.email}</span>
              <span class="busy__line">
                {busy[p.email] === null && <em class="muted small">Not shown</em>}
                {dayBusy(p.email).map((b, i) => (
                  <b key={i} class={b.tentative ? 'is-maybe' : ''} title={`Busy ${showTime(parseMoment(b.start))} – ${showTime(parseMoment(b.end))}`}
                     style={{ left: `${pos(b.start)}%`, width: `${Math.max(1, pos(b.end) - pos(b.start))}%` }} />
                ))}
                <s style={{ left: `${pos(start)}%`, width: `${Math.max(1, pos(end) - pos(start))}%` }} title="This event" />
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
