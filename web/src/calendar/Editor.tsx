/**
 * An event in a pop-up: seeing it, and making or changing it. A repeating event asks whether a
 * change or a delete is for this one or all of them.
 */

import { Button, Modal, Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, TZ, type AttendeeStatus, type Calendar, type CalendarEvent, type EventBody, type Frequency, type Person, type Repeat } from '../api';
import { PeopleField, STATUS_MARK, STATUS_WORD } from './People';
import { useAction } from '../ui';
import {
  addDays, addMinutes, dayOf, momentOf, parseDay, parseMoment, REMINDERS, reminderText, showWhen, WEEKDAYS, weekdayIndex,
} from './dates';

const DAY_NAMES: Record<string, string> = { mo: 'Mon', tu: 'Tue', we: 'Wed', th: 'Thu', fr: 'Fri', sa: 'Sat', su: 'Sun' };

/** The details of an event, with Edit and Delete. */
export function EventView({ event, calendar, onEdit, onClose, onChanged }: {
  event: CalendarEvent;
  calendar: Calendar | undefined;
  onEdit: () => void;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [busy, error, run] = useAction();
  const [asking, setAsking] = useState(false);
  const writable = (calendar?.can_write ?? false);
  const theirs = event.invitation;
  const answer = (status: Exclude<AttendeeStatus, 'needs-action'>) =>
    run(async () => {
      await api(`/calendar/events/${encodeURIComponent(event.series_id)}/reply`, 'POST', { status });
      onChanged();
      onClose();
    });
  const remove = (scope: 'this' | 'all') =>
    run(async () => {
      await api(`/calendar/events/${encodeURIComponent(scope === 'all' ? event.series_id : event.id)}?scope=${scope}`, 'DELETE');
      onChanged();
      onClose();
    });
  return (
    <Modal title={event.title} intro={showWhen(event.start, event.end, event.all_day)} onClose={onClose}>
      <div class="ui-modal__body event-view">
        {error && <Notice tone="error">{error}</Notice>}
        <dl class="event-view__facts">
          {calendar && <div><dt>Calendar</dt><dd><span class="cal-dot" style={{ background: calendar.colour }} /> {calendar.name}</dd></div>}
          {event.repeat && <div><dt>Repeats</dt><dd>{repeatText(event.repeat)}</dd></div>}
          {event.location && <div><dt>Where</dt><dd>{event.location}</dd></div>}
          {event.video && <div><dt>Video</dt><dd><a href={event.video} target="_blank" rel="noopener noreferrer">{event.video}</a></dd></div>}
          {event.reminders.length > 0 && <div><dt>Reminders</dt><dd>{event.reminders.map(reminderText).join(', ')}</dd></div>}
          {!event.all_day && event.time_zone && event.time_zone !== TZ && <div><dt>Time zone</dt><dd>{event.time_zone}</dd></div>}
          {event.attendees.length > 0 && (
            <div><dt>People</dt><dd>
              <ul class="attendees">
                {event.attendees.map((a) => (
                  <li key={a.email} title={a.email}>
                    <span class={`people__status people__status--${a.status}`} title={STATUS_WORD[a.status]}>{STATUS_MARK[a.status]}</span>
                    {a.name || a.email}{a.me ? ' (you)' : ''}
                    <span class="muted small">{a.organiser ? ' · sent the invitation' : ` · ${STATUS_WORD[a.status]}`}</span>
                  </li>
                ))}
              </ul>
            </dd></div>
          )}
        </dl>
        {theirs && (
          <div class="answer">
            <span>Going?</span>
            {(['accepted', 'tentative', 'declined'] as const).map((st) => (
              <button key={st} type="button" class={`chip${event.my_status === st ? ' is-on' : ''}`} aria-pressed={event.my_status === st}
                      disabled={busy} onClick={() => void answer(st)}>{({ accepted: 'Yes', tentative: 'Maybe', declined: 'No' } as const)[st]}</button>
            ))}
          </div>
        )}
        {event.notes && <p class="event-view__notes">{event.notes}</p>}
        {!writable && calendar?.read_only_reason && <p class="muted small">{calendar.read_only_reason}</p>}
      </div>
      {writable && (
        <div class="ui-modal__foot">
          {asking ? (
            <>
              <Button variant="danger" busy={busy} onClick={() => void remove('this')}>Delete this one</Button>
              <Button variant="danger" busy={busy} onClick={() => void remove('all')}>Delete all of them</Button>
              <Button onClick={() => setAsking(false)}>Keep it</Button>
            </>
          ) : (
            <>
              {!theirs && <Button variant="primary" onClick={onEdit}>Edit</Button>}
              <Button variant="danger" busy={busy} onClick={() => (event.repeating ? setAsking(true) : void remove('all'))}>
                {theirs ? 'Delete (says no)' : event.attendees.length ? 'Cancel the event' : 'Delete'}
              </Button>
            </>
          )}
        </div>
      )}
    </Modal>
  );
}

export function repeatText(r: Repeat): string {
  const every = r.interval > 1
    ? `Every ${r.interval} ${({ daily: 'days', weekly: 'weeks', monthly: 'months', yearly: 'years' } as const)[r.frequency]}`
    : ({ daily: 'Every day', weekly: 'Every week', monthly: 'Every month', yearly: 'Every year' } as const)[r.frequency];
  const on = r.frequency === 'weekly' && r.days.length ? ` on ${r.days.map((d) => DAY_NAMES[d]).join(', ')}` : '';
  const ends = r.until ? `, until ${new Date(parseDay(r.until)).toLocaleDateString()}` : r.count ? `, ${r.count} times` : '';
  return every + on + ends;
}

/** What a new event starts as. */
export interface Draft {
  start: string;
  end: string;
  all_day?: boolean;
  calendar_id?: string;
}

type Ends = 'never' | 'until' | 'count';

/** Making an event, or changing one. */
export function EventEditor({ event, draft, calendars, defaultReminder, workStart = 8, workEnd = 18, onClose, onSaved }: {
  event?: CalendarEvent;
  draft?: Draft;
  calendars: Calendar[];
  defaultReminder: number | null;
  workStart?: number;
  workEnd?: number;
  onClose: () => void;
  onSaved: () => void;
}) {
  const writable = calendars.filter((c) => c.can_write);
  const startAt = event?.start ?? draft?.start ?? momentOf(new Date());
  const endAt = event?.end ?? draft?.end ?? momentOf(addMinutes(parseMoment(startAt), 60));
  const allDayAt = event?.all_day ?? draft?.all_day ?? false;
  const [title, setTitle] = useState(event?.title ?? '');
  const [calendarId, setCalendarId] = useState(
    event?.calendar_id ?? draft?.calendar_id ?? writable.find((c) => c.default)?.id ?? writable[0]?.id ?? '',
  );
  const [allDay, setAllDay] = useState(allDayAt);
  const [startDay, setStartDay] = useState(startAt.slice(0, 10));
  const [startTime, setStartTime] = useState(startAt.slice(11, 16) || '09:00');
  // An all-day event's end is the day after its last day; the form shows the last day.
  const [endDay, setEndDay] = useState(allDayAt ? dayOf(addDays(parseMoment(endAt), -1)) : endAt.slice(0, 10));
  const [endTime, setEndTime] = useState(endAt.slice(11, 16) || '10:00');
  const [location, setLocation] = useState(event?.location ?? '');
  const [video, setVideo] = useState(event?.video ?? '');
  const [notes, setNotes] = useState(event?.notes ?? '');
  const [frequency, setFrequency] = useState<Frequency | ''>(event?.repeat?.frequency ?? '');
  const [interval, setInterval] = useState(String(event?.repeat?.interval ?? 1));
  const [days, setDays] = useState<string[]>(event?.repeat?.days ?? []);
  const [ends, setEnds] = useState<Ends>(event?.repeat?.until ? 'until' : event?.repeat?.count ? 'count' : 'never');
  const [until, setUntil] = useState(event?.repeat?.until ?? dayOf(addDays(parseDay(startAt), 90)));
  const [count, setCount] = useState(String(event?.repeat?.count ?? 10));
  const [reminder, setReminder] = useState(
    event ? (event.reminders[0] === undefined ? '' : String(event.reminders[0])) : defaultReminder === null ? '' : String(defaultReminder),
  );
  const [people, setPeople] = useState<Person[]>(
    (event?.attendees ?? []).filter((a) => !a.organiser).map((a) => ({ email: a.email, name: a.name })),
  );
  const [busy, error, run, setError] = useAction();

  // Moving the start moves the end with it, keeping the length.
  const moveStart = (day: string, time: string) => {
    const before = parseMoment(`${startDay}T${startTime}`);
    const after = parseMoment(`${day}T${time}`);
    const shift = after.getTime() - before.getTime();
    const end = new Date(parseMoment(`${endDay}T${endTime}`).getTime() + shift);
    setStartDay(day);
    setStartTime(time);
    setEndDay(dayOf(end));
    setEndTime(momentOf(end).slice(11));
  };

  const body = (): EventBody | null => {
    const start = allDay ? `${startDay}T00:00` : `${startDay}T${startTime}`;
    const end = allDay ? `${dayOf(addDays(parseDay(endDay), 1))}T00:00` : `${endDay}T${endTime}`;
    if (parseMoment(end) <= parseMoment(start)) {
      setError(allDay ? 'The last day is before the first.' : 'The end is before the start.');
      return null;
    }
    if (!calendarId) {
      setError('Choose a calendar.');
      return null;
    }
    const repeat: Repeat | null = frequency
      ? {
          frequency,
          interval: Math.max(1, Math.min(99, Number(interval) || 1)),
          days: frequency === 'weekly' ? days : [],
          until: ends === 'until' ? until : null,
          count: ends === 'count' ? Math.max(1, Math.min(999, Number(count) || 1)) : null,
        }
      : null;
    return {
      calendar_id: calendarId, title: title.trim(), start, end, all_day: allDay,
      time_zone: event?.time_zone ?? TZ, location, video, notes, repeat,
      reminders: reminder === '' ? [] : [Number(reminder)],
      attendees: people.map((p) => ({ email: p.email, name: p.name })),
    };
  };

  const save = (scope: 'this' | 'all') =>
    run(async () => {
      const b = body();
      if (!b) return;
      if (event) await api(`/calendar/events/${encodeURIComponent(scope === 'all' ? event.series_id : event.id)}`, 'PUT', { event: b, scope });
      else await api('/calendar/events', 'POST', b);
      onSaved();
      onClose();
    });

  const toggleDay = (d: string) => setDays(days.includes(d) ? days.filter((x) => x !== d) : [...days, d]);
  const repeating = Boolean(event?.repeating);
  return (
    <Modal title={event ? 'Edit event' : 'New event'} onClose={onClose}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save('all'); }}>
        <div class="ui-modal__body event-form">
          {error && <Notice tone="error">{error}</Notice>}
          <div class="event-form__top">
            <label class="field"><span>Title</span>
              <input value={title} onInput={(e) => setTitle(e.currentTarget.value)} autoFocus placeholder="What's happening" maxLength={500} />
            </label>
            <label class="field"><span>Calendar</span>
              <select value={calendarId} onChange={(e) => setCalendarId(e.currentTarget.value)} disabled={repeating}>
                {writable.map((c) => <option key={c.id} value={c.id}>{c.owner && c.owner !== c.name ? `${c.name} (${c.owner})` : c.name}</option>)}
              </select>
            </label>
            <label class="check event-form__allday"><input type="checkbox" checked={allDay} onChange={(e) => setAllDay(e.currentTarget.checked)} /> <span>All day</span></label>
          </div>
          <div class="event-form__when">
            <label class="field"><span>{allDay ? 'First day' : 'Starts'}</span>
              <span class="event-form__pair">
                <input type="date" value={startDay} required onInput={(e) => e.currentTarget.value && moveStart(e.currentTarget.value, startTime)} />
                {!allDay && <input type="time" step={300} value={startTime} required onInput={(e) => e.currentTarget.value && moveStart(startDay, e.currentTarget.value)} />}
              </span>
            </label>
            <label class="field"><span>{allDay ? 'Last day' : 'Ends'}</span>
              <span class="event-form__pair">
                <input type="date" value={endDay} required onInput={(e) => setEndDay(e.currentTarget.value)} />
                {!allDay && <input type="time" step={300} value={endTime} required onInput={(e) => setEndTime(e.currentTarget.value)} />}
              </span>
            </label>
          </div>
          <div class="event-form__row">
            <label class="field"><span>Repeats</span>
              <select value={frequency} onChange={(e) => {
                const f = e.currentTarget.value as Frequency | '';
                setFrequency(f);
                if (f === 'weekly' && !days.length) setDays([WEEKDAYS[weekdayIndex(parseDay(startDay))]!]);
              }}>
                <option value="">Doesn't repeat</option>
                <option value="daily">Every day</option>
                <option value="weekly">Every week</option>
                <option value="monthly">Every month</option>
                <option value="yearly">Every year</option>
              </select>
            </label>
            {!frequency && (
              <label class="field"><span>Reminder</span>
                <select value={reminder} onChange={(e) => setReminder(e.currentTarget.value)}>
                  <option value="">None</option>
                  {REMINDERS.map((m) => <option key={m} value={String(m)}>{reminderText(m)}</option>)}
                </select>
              </label>
            )}
            {frequency && (
              <label class="field event-form__interval"><span>Every</span>
                <span class="event-form__pair">
                  <input type="number" min={1} max={99} value={interval} onInput={(e) => setInterval(e.currentTarget.value)} />
                  <span class="muted">{({ daily: 'day', weekly: 'week', monthly: 'month', yearly: 'year' } as const)[frequency]}{Number(interval) > 1 ? 's' : ''}</span>
                </span>
              </label>
            )}
            {frequency && (
              <label class="field"><span>Stops</span>
                <span class="event-form__pair">
                  <select value={ends} onChange={(e) => setEnds(e.currentTarget.value as Ends)}>
                    <option value="never">Never</option>
                    <option value="until">On</option>
                    <option value="count">After</option>
                  </select>
                  {ends === 'until' && <input type="date" value={until} onInput={(e) => setUntil(e.currentTarget.value)} />}
                  {ends === 'count' && <><input type="number" min={1} max={999} value={count} onInput={(e) => setCount(e.currentTarget.value)} /><span class="muted">times</span></>}
                </span>
              </label>
            )}
          </div>
          {frequency === 'weekly' && (
            <div class="event-form__days" role="group" aria-label="On these days">
              {WEEKDAYS.map((d) => (
                <button key={d} type="button" class={`chip${days.includes(d) ? ' is-on' : ''}`} aria-pressed={days.includes(d)} onClick={() => toggleDay(d)}>{DAY_NAMES[d]}</button>
              ))}
            </div>
          )}
          <div class="event-form__row">
            <label class="field"><span>Where</span><input value={location} onInput={(e) => setLocation(e.currentTarget.value)} placeholder="A place or address" maxLength={500} /></label>
            <label class="field"><span>Video link</span><input type="url" value={video} onInput={(e) => setVideo(e.currentTarget.value)} placeholder="https://…" maxLength={2000} /></label>
            {frequency && (
              <label class="field"><span>Reminder</span>
                <select value={reminder} onChange={(e) => setReminder(e.currentTarget.value)}>
                  <option value="">None</option>
                  {REMINDERS.map((m) => <option key={m} value={String(m)}>{reminderText(m)}</option>)}
                </select>
              </label>
            )}
          </div>
          <PeopleField value={people} onValue={setPeople} existing={event?.attendees}
                       start={allDay ? `${startDay}T00:00` : `${startDay}T${startTime}`} end={allDay ? `${endDay}T23:59` : `${endDay}T${endTime}`}
                       allDay={allDay} workStart={workStart} workEnd={workEnd}
                       onFindTime={(s, e) => { setStartDay(s.slice(0, 10)); setStartTime(s.slice(11)); setEndDay(e.slice(0, 10)); setEndTime(e.slice(11)); }} />
          <label class="field"><span>Notes</span><textarea rows={2} value={notes} onInput={(e) => setNotes(e.currentTarget.value)} maxLength={20000} /></label>
        </div>
        <div class="ui-modal__foot">
          {repeating ? (
            <>
              <Button variant="primary" busy={busy} onClick={() => void save('this')}>Save this one</Button>
              <Button busy={busy} onClick={() => void save('all')}>Save all of them</Button>
            </>
          ) : <Button variant="primary" type="submit" busy={busy}>Save</Button>}
          <Button onClick={onClose}>Cancel</Button>
        </div>
      </form>
    </Modal>
  );
}
