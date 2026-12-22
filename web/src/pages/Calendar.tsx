/**
 * Calendar (design §4): the calendars to show on the left, and a day, week or month in the
 * middle. The address says which (/calendar?view=week&date=2026-12-21), so back and bookmarks
 * work. Click an empty time to make an event there (or drag down over the times it takes); drag
 * an event to move it, or its bottom edge to change how long it is; click it to see it.
 */

import { Ic } from '../icons';
import { Button, Modal, Notice, toCss, usePref, oneOf, type PanelContent } from '@studioapps/ui';
import type { ComponentChildren } from 'preact';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'preact/hooks';
import { api, TZ, type Calendar, type CalendarEvent } from '../api';
import { EventEditor, EventView, type Draft } from '../calendar/Editor';
import { usePeople } from '../calendar/People';
import {
  addDays, addMinutes, dayOf, isValidDay, minutesInto, momentOf, monthGridStart, parseDay, parseMoment, showDay, showHour,
  showLong, showMonth, showShort, showTime, today, weekStart,
} from '../calendar/dates';
import { navigate, usePath } from '../router';
import { useAction, useLoad } from '../ui';
import { Screen, rememberPlace } from './Shell';

type View = 'day' | 'week' | 'month';
const VIEWS: Array<[View, string]> = [['day', 'Day'], ['week', 'Week'], ['month', 'Month']];
const isHour = (v: unknown): v is number => typeof v === 'number' && v >= 0 && v <= 24;
const isReminder = (v: unknown): v is number | null => v === null || (typeof v === 'number' && v >= 0);

/** The calendar's own settings (My settings › Calendar), kept for this browser. */
export function useCalendarPrefs() {
  const [weekStarts, setWeekStarts] = usePref<'mo' | 'su'>('cal_week_start', 'mo', oneOf('mo', 'su'));
  const [workStart, setWorkStart] = usePref<number>('cal_work_start', 8, isHour);
  const [workEnd, setWorkEnd] = usePref<number>('cal_work_end', 18, isHour);
  const [reminder, setReminder] = usePref<number | null>('cal_reminder', 15, isReminder);
  return { weekStarts, setWeekStarts, workStart, setWorkStart, workEnd, setWorkEnd, reminder, setReminder };
}

export function CalendarScreen() {
  const path = usePath();
  const params = new URLSearchParams(location.search);
  const view: View = (['day', 'week', 'month'] as const).find((v) => v === params.get('view')) ?? (innerWidth <= 760 ? 'day' : 'week');
  const date = isValidDay(params.get('date')) ? params.get('date')! : today();
  const prefs = useCalendarPrefs();
  const go = (v: View, d: string) => navigate(`/calendar?view=${v}&date=${d}`);
  useEffect(() => rememberPlace('calendar', `/calendar?view=${view}&date=${date}`), [view, date]);

  const [cals, reloadCals] = useLoad(() => api<{ data: Calendar[]; colours: string[] }>('/calendar/calendars'), []);
  const calendars = cals.state === 'ready' ? cals.data.data : [];
  const colours = cals.state === 'ready' ? cals.data.colours : [];
  const shown = calendars.filter((c) => c.visible);

  // The days on screen.
  const anchor = parseDay(date);
  const first = view === 'day' ? anchor : view === 'week' ? weekStart(anchor, prefs.weekStarts) : monthGridStart(anchor, prefs.weekStarts);
  const count = view === 'day' ? 1 : view === 'week' ? 7 : 42;
  const days = useMemo(() => Array.from({ length: count }, (_, i) => addDays(first, i)), [dayOf(first), count]);
  const last = days[days.length - 1]!;

  const [version, setVersion] = useState(0);
  const reload = () => setVersion((n) => n + 1);
  const key = shown.map((c) => c.id).join(',');
  const [loaded] = useLoad(
    () => (cals.state !== 'ready' ? new Promise<{ data: CalendarEvent[] }>(() => undefined)
      : key ? api<{ data: CalendarEvent[] }>(`/calendar/events?start=${dayOf(first)}&end=${dayOf(last)}&tz=${encodeURIComponent(TZ)}&calendars=${encodeURIComponent(key)}`)
        : Promise.resolve({ data: [] })),
    [dayOf(first), dayOf(last), key, version, cals.state],
  );
  // What's showing stays until the next lot has loaded, so moving between weeks doesn't flash.
  const latest = useRef<CalendarEvent[]>([]);
  if (loaded.state === 'ready') latest.current = loaded.data.data;
  const events = latest.current;
  const byId = new Map(calendars.map((c) => [c.id, c]));

  const [open, setOpen] = useState<CalendarEvent | null>(null);
  const [editing, setEditing] = useState<{ event?: CalendarEvent; draft?: Draft } | null>(null);
  const [calBox, setCalBox] = useState<Calendar | 'new' | null>(null);
  const [moveError, setMoveError] = useState<string | null>(null);

  const step = (n: number) => {
    const next = view === 'day' ? addDays(anchor, n) : view === 'week' ? addDays(anchor, 7 * n) : new Date(anchor.getFullYear(), anchor.getMonth() + n, 1);
    go(view, dayOf(next));
  };
  const title = view === 'month' ? showMonth(anchor)
    : view === 'day' ? showLong(anchor)
      : `${showShort(days[0]!)} – ${showShort(last)} ${last.getFullYear()}`;

  const move = async (e: CalendarEvent, start: Date, end: Date) => {
    setMoveError(null);
    try {
      await api(`/calendar/events/${encodeURIComponent(e.id)}/move`, 'POST', { start: momentOf(start), end: momentOf(end), tz: TZ });
    } catch (err) {
      setMoveError(err instanceof Error ? err.message : "That didn't move");
    }
    reload();
  };
  const create = (draft: Draft) => setEditing({ draft });

  const toggle = async (c: Calendar) => {
    await api(`/calendar/calendars/${encodeURIComponent(c.id)}`, 'PATCH', { visible: !c.visible }).catch(() => undefined);
    reloadCals();
  };

  const left: PanelContent = {
    title: 'Calendars',
    body: (
      <div class="cal-side">
        <Button variant="primary" onClick={() => create(newDraft(date))} disabled={!calendars.some((c) => c.can_write)}>+ New event</Button>
        <MiniMonth date={date} weekStarts={prefs.weekStarts} onPick={(d) => go(view, d)} marks={new Set(events.map((e) => e.start.slice(0, 10)))} />
        <h3 class="side-title">My calendars</h3>
        <ul class="cal-list">
          {calendars.filter((c) => !c.owner).map((c) => (
            <CalendarRow key={c.id} c={c} onToggle={() => void toggle(c)} onEdit={() => setCalBox(c)} />
          ))}
        </ul>
        <button type="button" class="link-button" onClick={() => setCalBox('new')}>+ New calendar</button>
        {calendars.some((c) => c.team) && (
          <>
            <h3 class="side-title">Teams</h3>
            <ul class="cal-list">
              {calendars.filter((c) => c.team).map((c) => <CalendarRow key={c.id} c={c} onToggle={() => void toggle(c)} />)}
            </ul>
          </>
        )}
        {calendars.some((c) => c.owner && !c.team) && (
          <>
            <h3 class="side-title">Shared with me</h3>
            <ul class="cal-list">
              {calendars.filter((c) => c.owner && !c.team).map((c) => <CalendarRow key={c.id} c={c} onToggle={() => void toggle(c)} />)}
            </ul>
          </>
        )}
      </div>
    ),
  };

  return (
    <Screen path={path} left={left}>
      {calendars.some((c) => c.can_write) && (
        <button type="button" class="btn btn--primary phone-write" onClick={() => create(newDraft(date))}><Ic name="plus" /> Event</button>
      )}
      <div class="cal">
        <header class="cal__head">
          <div class="cal__nav">
            <Button onClick={() => go(view, today())}>Today</Button>
            <button type="button" class="btn cal__step" aria-label="Back" onClick={() => step(-1)}><Ic name="chevron-left" /></button>
            <button type="button" class="btn cal__step" aria-label="Next" onClick={() => step(1)}><Ic name="chevron-right" /></button>
            <h1 class="cal__title">{title}</h1>
          </div>
          <div class="seg cal__views" role="group" aria-label="Show">
            {VIEWS.map(([v, label]) => (
              <button key={v} type="button" class={v === view ? 'is-on' : ''} aria-pressed={v === view} onClick={() => go(v, date)}>{label}</button>
            ))}
          </div>
        </header>
        {cals.state === 'error' && <Notice tone="error">{cals.error}</Notice>}
        {loaded.state === 'error' && <Notice tone="error">{loaded.error}</Notice>}
        {moveError && <Notice tone="error">{moveError}</Notice>}
        {view === 'month'
          ? <MonthGrid days={days} month={anchor.getMonth()} events={events} calendars={byId} onOpen={setOpen}
                       onDay={(d) => go('day', d)} onCreate={create} />
          : <TimeGrid days={days} events={events} calendars={byId} workStart={prefs.workStart} workEnd={prefs.workEnd}
                      onOpen={setOpen} onCreate={create} onMove={(e, s, en) => void move(e, s, en)} onDay={(d) => go('day', d)} />}
      </div>
      {open && !editing && (
        <EventView event={open} calendar={open.calendar_id ? byId.get(open.calendar_id) : undefined}
                   onClose={() => setOpen(null)} onChanged={reload}
                   onEdit={() => { setEditing({ event: open }); setOpen(null); }} />
      )}
      {editing && (
        <EventEditor event={editing.event} draft={editing.draft} calendars={calendars} defaultReminder={prefs.reminder}
                     workStart={prefs.workStart} workEnd={prefs.workEnd}
                     onClose={() => setEditing(null)} onSaved={reload} />
      )}
      {calBox && (
        <CalendarBox calendar={calBox === 'new' ? undefined : calBox} colours={colours}
                     onClose={(changed) => { setCalBox(null); if (changed) { reloadCals(); reload(); } }} />
      )}
    </Screen>
  );
}

function newDraft(day: string): Draft {
  const now = new Date();
  const start = day === today() ? new Date(now.getFullYear(), now.getMonth(), now.getDate(), now.getHours() + 1) : parseMoment(`${day}T09:00`);
  return { start: momentOf(start), end: momentOf(addMinutes(start, 60)) };
}

function CalendarRow({ c, onToggle, onEdit }: { c: Calendar; onToggle: () => void; onEdit?: () => void }) {
  return (
    <li class="cal-list__item">
      <label class="cal-list__name" title={c.owner ? `${c.name} (${c.owner})` : c.name}>
        <input type="checkbox" checked={c.visible} onChange={onToggle} style={{ accentColor: c.colour }} />
        <span class="cal-dot" style={{ background: c.colour }} aria-hidden="true" />
        <span class="cal-list__text">{c.name}{c.owner && !c.team && c.owner !== c.name && <span class="muted small"> · {c.owner}</span>}</span>
      </label>
      {onEdit && <button type="button" class="folder__edit" aria-label={`Change ${c.name}`} onClick={onEdit}>⋯</button>}
    </li>
  );
}

// ---------------------------------------------------------------------------- a month to jump around

function MiniMonth({ date, weekStarts, onPick, marks }: { date: string; weekStarts: 'mo' | 'su'; onPick: (day: string) => void; marks: Set<string> }) {
  const [shown, setShown] = useState(() => parseDay(date));
  useEffect(() => setShown(parseDay(date)), [date.slice(0, 7)]);
  const start = monthGridStart(shown, weekStarts);
  const cells = Array.from({ length: 42 }, (_, i) => addDays(start, i));
  const names = Array.from({ length: 7 }, (_, i) => showDay(addDays(start, i)).replace(/[\d\s]/g, '').slice(0, 2));
  const now = today();
  return (
    <div class="mini-month">
      <div class="mini-month__head">
        <button type="button" class="mini-month__step" aria-label="Month before" onClick={() => setShown(new Date(shown.getFullYear(), shown.getMonth() - 1, 1))}><Ic name="chevron-left" /></button>
        <span>{showMonth(shown)}</span>
        <button type="button" class="mini-month__step" aria-label="Month after" onClick={() => setShown(new Date(shown.getFullYear(), shown.getMonth() + 1, 1))}><Ic name="chevron-right" /></button>
      </div>
      <div class="mini-month__grid">
        {names.map((n, i) => <span key={`n${i}`} class="mini-month__name">{n}</span>)}
        {cells.map((d) => {
          const day = dayOf(d);
          return (
            <button key={day} type="button" onClick={() => onPick(day)}
                    class={`mini-month__day${d.getMonth() !== shown.getMonth() ? ' is-out' : ''}${day === now ? ' is-today' : ''}${day === date ? ' is-chosen' : ''}${marks.has(day) ? ' has-events' : ''}`}>
              {d.getDate()}
            </button>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------- day and week

interface Placed { e: CalendarEvent; top: number; height: number; col: number; cols: number }

/** Events in one day's column, side by side where they overlap. */
function place(events: CalendarEvent[], day: Date): Array<Omit<Placed, 'top' | 'height'> & { from: number; to: number }> {
  const startOf = day.getTime();
  const endOf = addDays(day, 1).getTime();
  const items = events
    .filter((e) => {
      const s = parseMoment(e.start).getTime();
      const en = parseMoment(e.end).getTime();
      return s < endOf && (en > startOf || (en === s && s >= startOf));
    })
    .map((e) => ({ e, from: Math.max(parseMoment(e.start).getTime(), startOf), to: Math.min(parseMoment(e.end).getTime(), endOf) }))
    .map((x) => ({ ...x, from: (x.from - startOf) / 60000, to: Math.max((x.to - startOf) / 60000, (x.from - startOf) / 60000 + 15) }))
    .sort((a, b) => a.from - b.from || b.to - a.to);
  const out: Array<Omit<Placed, 'top' | 'height'> & { from: number; to: number }> = [];
  let group: typeof out = [];
  let groupEnd = -1;
  const flush = () => {
    const cols = Math.max(1, ...group.map((g) => g.col + 1));
    group.forEach((g) => { g.cols = cols; });
    out.push(...group);
    group = [];
  };
  for (const item of items) {
    if (item.from >= groupEnd && group.length) flush();
    const used = new Set(group.filter((g) => g.to > item.from).map((g) => g.col));
    let col = 0;
    while (used.has(col)) col += 1;
    group.push({ e: item.e, from: item.from, to: item.to, col, cols: 1 });
    groupEnd = Math.max(groupEnd, item.to);
  }
  if (group.length) flush();
  return out;
}

const snap = (minutes: number, by = 15) => Math.round(minutes / by) * by;

type Drag =
  | { kind: 'new'; day: number; from: number; to: number; startY: number }
  | { kind: 'move'; e: CalendarEvent; day: number; offset: number; length: number; from: number; startX: number; startY: number; moved: boolean }
  | { kind: 'resize'; e: CalendarEvent; day: number; from: number; to: number; moved: boolean };

function TimeGrid({ days, events, calendars, workStart, workEnd, onOpen, onCreate, onMove, onDay }: {
  days: Date[];
  events: CalendarEvent[];
  calendars: Map<string, Calendar>;
  workStart: number;
  workEnd: number;
  onOpen: (e: CalendarEvent) => void;
  onCreate: (d: Draft) => void;
  onMove: (e: CalendarEvent, start: Date, end: Date) => void;
  onDay: (day: string) => void;
}) {
  const scroller = useRef<HTMLDivElement>(null);
  const columns = useRef<Array<HTMLDivElement | null>>([]);
  const [hour, setHour] = useState(44);
  const [drag, setDrag] = useState<Drag | null>(null);
  const dragRef = useRef<Drag | null>(null);
  const now = new Date();

  // An hour's height: the working day fits the window; the rest is a scroll away.
  useLayoutEffect(() => {
    const box = scroller.current;
    if (!box) return;
    const fit = () => {
      const span = Math.max(4, workEnd - workStart + 1);
      setHour(Math.max(32, Math.min(96, Math.floor(box.clientHeight / span))));
    };
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(box);
    return () => watch.disconnect();
  }, [workStart, workEnd]);
  useLayoutEffect(() => {
    if (scroller.current) scroller.current.scrollTop = Math.max(0, workStart - 0.5) * hour;
  }, [hour, days.length, dayOf(days[0]!)]);

  const allDay = events.filter((e) => e.all_day || dayOf(parseMoment(e.start)) !== dayOf(addMinutes(parseMoment(e.end), -1)));
  const timed = events.filter((e) => !allDay.includes(e));
  const writable = (e: CalendarEvent) => (e.calendar_id ? calendars.get(e.calendar_id)?.can_write ?? false : false);

  /** Minutes into the day under the pointer, in a day's column. */
  const minutesAt = (clientY: number, day: number) => {
    const col = columns.current[day];
    if (!col) return 0;
    return Math.max(0, Math.min(1440, (toCss(clientY - col.getBoundingClientRect().top) / hour) * 60));
  };
  const dayAt = (clientX: number) => {
    const found = columns.current.findIndex((col) => {
      if (!col) return false;
      const r = col.getBoundingClientRect();
      return clientX >= r.left && clientX < r.right;
    });
    return found;
  };
  const at = (day: number, minutes: number) => addMinutes(days[day]!, minutes);

  /** Starts dragging: the window's pointer events are followed straight away, so a quick click
   * (down and up before the next frame) still lands. */
  const begin = (start: Drag) => {
    dragRef.current = start;
    setDrag(start);
    const update = (d: Drag) => { dragRef.current = d; setDrag(d); };
    const moveTo = (ev: PointerEvent) => {
      const d = dragRef.current;
      if (!d) return;
      if (d.kind === 'new') update({ ...d, to: snap(minutesAt(ev.clientY, d.day)) });
      else if (d.kind === 'resize') update({ ...d, to: Math.max(d.from + 15, snap(minutesAt(ev.clientY, d.day))), moved: true });
      else {
        const day = dayAt(ev.clientX);
        const far = Math.abs(ev.clientX - d.startX) + Math.abs(ev.clientY - d.startY) > 4;
        update({ ...d, day: day >= 0 ? day : d.day, from: snap(minutesAt(ev.clientY, day >= 0 ? day : d.day) - d.offset), moved: d.moved || far });
      }
    };
    const finish = (ev: PointerEvent) => {
      removeEventListener('pointermove', moveTo);
      removeEventListener('pointerup', finish);
      removeEventListener('pointercancel', finish);
      const d = dragRef.current;
      dragRef.current = null;
      setDrag(null);
      if (!d || ev.type === 'pointercancel') return;
      if (d.kind === 'new') {
        const far = Math.abs(ev.clientY - d.startY) > 4;
        const a = Math.min(d.from, d.to);
        const b = Math.max(d.from, d.to);
        const start = far ? a : Math.floor(d.from / 30) * 30;
        const end = far ? Math.max(b, a + 15) : start + 60;
        onCreate({ start: momentOf(at(d.day, start)), end: momentOf(at(d.day, end)) });
      } else if (d.kind === 'resize') {
        if (d.moved) onMove(d.e, at(d.day, d.from), at(d.day, d.to));
      } else if (!d.moved) onOpen(d.e);
      else onMove(d.e, at(d.day, d.from), at(d.day, d.from + d.length));
    };
    addEventListener('pointermove', moveTo);
    addEventListener('pointerup', finish);
    addEventListener('pointercancel', finish);
  };

  const block = (p: Placed, ghost = false) => {
    const c = p.e.calendar_id ? calendars.get(p.e.calendar_id) : undefined;
    const colour = c?.colour ?? '#4768da';
    const can = writable(p.e);
    const s = parseMoment(p.e.start);
    return (
      <div key={p.e.id + (ghost ? ':ghost' : '')}
           class={`cal-event${ghost ? ' is-ghost' : ''}${p.height < 36 ? ' is-short' : ''}`}
           style={{ top: `${p.top}px`, height: `${p.height}px`, left: `calc(${(p.col / p.cols) * 100}% + 1px)`, width: `calc(${100 / p.cols}% - 3px)`, '--ev': colour }}
           role="button" tabIndex={0}
           onKeyDown={(ev) => { if (ev.key === 'Enter') onOpen(p.e); }}
           onPointerDown={(ev) => {
             if (ev.button !== 0) return;
             ev.stopPropagation();
             if (!can) { onOpen(p.e); return; }
             ev.preventDefault();
             const day = days.findIndex((d) => dayOf(d) === dayOf(s));
             const from = minutesInto(s);
             const length = (parseMoment(p.e.end).getTime() - s.getTime()) / 60000;
             begin({ kind: 'move', e: p.e, day: day < 0 ? 0 : day, offset: minutesAt(ev.clientY, day < 0 ? 0 : day) - from, length, from, startX: ev.clientX, startY: ev.clientY, moved: false });
           }}>
        <span class="cal-event__title">{p.e.title}</span>
        {p.height >= 36 && <span class="cal-event__time">{showTime(s)}{p.e.location ? ` · ${p.e.location}` : ''}</span>}
        {can && !ghost && (
          <span class="cal-event__resize" aria-hidden="true"
                onPointerDown={(ev) => {
                  if (ev.button !== 0) return;
                  ev.stopPropagation();
                  ev.preventDefault();
                  const day = Math.max(0, days.findIndex((d) => dayOf(d) === dayOf(s)));
                  begin({ kind: 'resize', e: p.e, day, from: minutesInto(s), to: minutesInto(parseMoment(p.e.end)) || 1440, moved: false });
                }} />
        )}
      </div>
    );
  };

  return (
    <div class="cal-grid" style={{ '--days': days.length }}>
      <div class="cal-grid__head">
        <span class="cal-grid__corner" />
        {days.map((d) => (
          <button key={dayOf(d)} type="button" class={`cal-grid__day${dayOf(d) === today() ? ' is-today' : ''}`} onClick={() => onDay(dayOf(d))}>
            {showDay(d)}
          </button>
        ))}
      </div>
      {allDay.length > 0 && (
        <div class="cal-grid__allday">
          <span class="cal-grid__corner muted small">All day</span>
          {days.map((d) => (
            <div key={dayOf(d)} class="cal-grid__allday-day">
              {allDay.filter((e) => e.start.slice(0, 10) <= dayOf(d) && dayOf(addMinutes(parseMoment(e.end), -1)) >= dayOf(d)).map((e) => (
                <button key={e.id} type="button" class="cal-chip" style={{ '--ev': (e.calendar_id && calendars.get(e.calendar_id)?.colour) || '#4768da' }}
                        onClick={() => onOpen(e)}>{e.title}</button>
              ))}
            </div>
          ))}
        </div>
      )}
      <div class="cal-grid__scroll" ref={scroller}>
        <div class="cal-grid__body" style={{ height: `${24 * hour}px`, '--hour': `${hour}px` }}>
          <div class="cal-grid__hours">
            {Array.from({ length: 24 }, (_, h) => <span key={h} style={{ top: `${h * hour}px` }}>{h ? showHour(h) : ''}</span>)}
          </div>
          {days.map((d, i) => {
            const mine = place(timed, d).map((p) => ({ ...p, top: (p.from / 60) * hour, height: Math.max(((p.to - p.from) / 60) * hour - 2, 16) }));
            const isToday = dayOf(d) === dayOf(now);
            return (
              <div key={dayOf(d)} class="cal-grid__col" ref={(el) => { columns.current[i] = el; }}
                   onPointerDown={(ev) => {
                     if (ev.button !== 0 || ev.target !== ev.currentTarget) return;
                     ev.preventDefault();
                     const m = snap(minutesAt(ev.clientY, i));
                     begin({ kind: 'new', day: i, from: m, to: m, startY: ev.clientY });
                   }}>
                <div class="cal-grid__off" style={{ top: 0, height: `${workStart * hour}px` }} />
                <div class="cal-grid__off" style={{ top: `${workEnd * hour}px`, height: `${(24 - workEnd) * hour}px` }} />
                {mine.filter((p) => !(drag && drag.kind !== 'new' && drag.e.id === p.e.id && (drag.kind === 'resize' || drag.moved))).map((p) => block(p))}
                {isToday && <div class="cal-grid__now" style={{ top: `${(minutesInto(now) / 60) * hour}px` }} />}
                {drag?.kind === 'new' && drag.day === i && Math.abs(drag.to - drag.from) >= 15 && (
                  <div class="cal-event is-ghost" style={{ top: `${(Math.min(drag.from, drag.to) / 60) * hour}px`, height: `${(Math.abs(drag.to - drag.from) / 60) * hour}px`, left: '1px', width: 'calc(100% - 3px)' }}>
                    <span class="cal-event__time">{showTime(at(i, Math.min(drag.from, drag.to)))} – {showTime(at(i, Math.max(drag.from, drag.to)))}</span>
                  </div>
                )}
                {drag && drag.kind === 'move' && drag.moved && drag.day === i &&
                  block({ e: { ...drag.e, start: momentOf(at(i, drag.from)), end: momentOf(at(i, drag.from + drag.length)) }, top: (drag.from / 60) * hour, height: Math.max((drag.length / 60) * hour - 2, 16), col: 0, cols: 1 }, true)}
                {drag && drag.kind === 'resize' && drag.day === i &&
                  block({ e: drag.e, top: (drag.from / 60) * hour, height: Math.max(((drag.to - drag.from) / 60) * hour - 2, 16), col: 0, cols: 1 }, true)}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------- month

function MonthGrid({ days, month, events, calendars, onOpen, onDay, onCreate }: {
  days: Date[];
  month: number;
  events: CalendarEvent[];
  calendars: Map<string, Calendar>;
  onOpen: (e: CalendarEvent) => void;
  onDay: (day: string) => void;
  onCreate: (d: Draft) => void;
}) {
  const grid = useRef<HTMLDivElement>(null);
  const [fits, setFits] = useState(3);
  useLayoutEffect(() => {
    const box = grid.current;
    if (!box) return;
    const fit = () => setFits(Math.max(1, Math.floor((box.clientHeight / 6 - 26) / 21)));
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(box);
    return () => watch.disconnect();
  }, []);
  const names = days.slice(0, 7).map((d) => showDay(d).replace(/[\d\s]/g, ''));
  const now = today();
  return (
    <div class="cal-month">
      <div class="cal-month__names">{names.map((n, i) => <span key={i}>{n}</span>)}</div>
      <div class="cal-month__grid" ref={grid}>
        {days.map((d) => {
          const day = dayOf(d);
          const on = events.filter((e) => e.start.slice(0, 10) <= day && dayOf(addMinutes(parseMoment(e.end), e.all_day ? -1 : -1)) >= day);
          const room = on.length > fits ? fits - 1 : fits;
          return (
            <div key={day} class={`cal-month__day${d.getMonth() !== month ? ' is-out' : ''}${day === now ? ' is-today' : ''}`}
                 onClick={(ev) => { if (ev.target === ev.currentTarget) onCreate({ start: `${day}T09:00`, end: `${day}T10:00` }); }}>
              <button type="button" class="cal-month__num" onClick={() => onDay(day)}>{d.getDate()}</button>
              {on.slice(0, room).map((e) => (
                <button key={e.id} type="button" class={`cal-chip${e.all_day ? '' : ' cal-chip--timed'}`}
                        style={{ '--ev': (e.calendar_id && calendars.get(e.calendar_id)?.colour) || '#4768da' }} onClick={() => onOpen(e)}>
                  {!e.all_day && e.start.slice(0, 10) === day && <span class="cal-chip__time">{showTime(parseMoment(e.start))}</span>} {e.title}
                </button>
              ))}
              {on.length > room && <button type="button" class="link-button cal-month__more" onClick={() => onDay(day)}>+{on.length - room} more</button>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

// ---------------------------------------------------------------------------- a calendar's own settings

function CalendarBox({ calendar, colours, onClose }: { calendar?: Calendar; colours: string[]; onClose: (changed: boolean) => void }) {
  const [name, setName] = useState(calendar?.name ?? '');
  const [colour, setColour] = useState(calendar?.colour ?? colours[1] ?? '#2e8b57');
  const [asking, setAsking] = useState(false);
  const [busy, error, run] = useAction();
  const save = () =>
    run(async () => {
      if (calendar) await api(`/calendar/calendars/${encodeURIComponent(calendar.id)}`, 'PATCH', { name, colour });
      else await api('/calendar/calendars', 'POST', { name, colour });
      onClose(true);
    });
  const remove = () =>
    run(async () => {
      await api(`/calendar/calendars/${encodeURIComponent(calendar!.id)}`, 'DELETE');
      onClose(true);
    });
  return (
    <Modal title={calendar ? `Calendar: ${calendar.name}` : 'New calendar'} onClose={() => onClose(false)}>
      <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
        <div class="ui-modal__body">
          {error && <Notice tone="error">{error}</Notice>}
          <label class="field"><span>Name</span><input value={name} required maxLength={100} autoFocus onInput={(e) => setName(e.currentTarget.value)} /></label>
          <ColourPick colours={colours} value={colour} onValue={setColour} />
          {calendar?.can_share && <ShareWith url={`/calendar/calendars/${encodeURIComponent(calendar.id)}/sharing`} />}
          {asking && <Notice tone="warning">Delete {calendar?.name} and every event in it? This can't be undone.</Notice>}
        </div>
        <div class="ui-modal__foot">
          <Button variant="primary" type="submit" busy={busy}>Save</Button>
          {calendar?.can_delete && (asking
            ? <Button variant="danger" busy={busy} onClick={() => void remove()}>Yes, delete it</Button>
            : <Button variant="danger" onClick={() => setAsking(true)}>Delete…</Button>)}
        </div>
      </form>
    </Modal>
  );
}

/** Who else sees a calendar, or may change it too. Saved as you choose. */
/** Who else sees (or may change) a calendar or a folder; `url` is its sharing address. */
export function ShareWith({ url }: { url: string }) {
  const people = usePeople().filter((p) => !p.team);
  const [shared, reload] = useLoad(() => api<{ people: Record<string, 'see' | 'change'> }>(url), [url]);
  const [busy, error, run] = useAction();
  if (!people.length) return null;
  const now = shared.state === 'ready' ? shared.data.people : {};
  const set = (email: string, level: '' | 'see' | 'change') =>
    run(async () => {
      const next = { ...now };
      if (level) next[email] = level; else delete next[email];
      await api(url, 'PUT', { people: next });
      reload();
    });
  return (
    <fieldset class="share-with">
      <legend>Shared with</legend>
      {error && <Notice tone="error">{error}</Notice>}
      <ul>
        {people.map((p) => (
          <li key={p.email}>
            <span>{p.name}</span>
            <select value={now[p.email] ?? ''} disabled={busy || shared.state !== 'ready'} aria-label={`${p.name} can`}
                    onChange={(e) => void set(p.email, e.currentTarget.value as '' | 'see' | 'change')}>
              <option value="">Not shared</option>
              <option value="see">Can see it</option>
              <option value="change">Can change it</option>
            </select>
          </li>
        ))}
      </ul>
    </fieldset>
  );
}

function ColourPick({ colours, value, onValue }: { colours: string[]; value: string; onValue: (c: string) => void }): ComponentChildren {
  return (
    <fieldset class="field colour-pick">
      <legend>Colour</legend>
      <div class="colour-dots">
        {colours.map((c) => (
          <label key={c} class="colour-dot" style={{ background: c }} title={c}>
            <input type="radio" class="sr-only" name="colour" aria-label={c} checked={value.toLowerCase() === c.toLowerCase()} onChange={() => onValue(c)} />
          </label>
        ))}
      </div>
    </fieldset>
  );
}
