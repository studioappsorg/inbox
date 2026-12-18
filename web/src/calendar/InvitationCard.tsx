/**
 * An invitation in a message, as a card at the top of it: what, when and where, who's going,
 * and Yes / Maybe / No. It's already in the calendar for invitations from inside the business;
 * one from outside goes in when it's answered. Replies and cancellations just say so.
 */

import { Notice } from '@studioapps/ui';
import { useState } from 'preact/hooks';
import { api, TZ, type AttendeeStatus, type Invitation } from '../api';
import { useAction, useLoad } from '../ui';
import { showWhen } from './dates';
import { STATUS_WORD } from './People';

export function InvitationCard({ box, messageId }: { box: string; messageId: string }) {
  const [found, reload] = useLoad(
    () => api<{ invitation: Invitation | null }>(`/calendar/invitations/${box}/${messageId}?tz=${encodeURIComponent(TZ)}`),
    [box, messageId],
  );
  const [busy, error, run] = useAction();
  const [answered, setAnswered] = useState<AttendeeStatus | null>(null);
  if (found.state !== 'ready' || !found.data.invitation) return null;
  const inv = found.data.invitation;
  const e = inv.event;
  const status = answered ?? inv.my_status;
  const answer = (s: Exclude<AttendeeStatus, 'needs-action'>) =>
    run(async () => {
      await api(`/calendar/invitations/${box}/${messageId}`, 'POST', { status: s });
      setAnswered(s);
      reload();
    });
  const heading = inv.method === 'cancel' ? 'Cancelled' : inv.method === 'reply' ? 'An answer to your invitation' : 'Invitation';
  return (
    <div class={`invite invite--${inv.method}`}>
      <div class="invite__date" aria-hidden="true">
        <span>{new Date(e.start).toLocaleString(undefined, { month: 'short' })}</span>
        <b>{Number(e.start.slice(8, 10))}</b>
      </div>
      <div class="invite__body">
        <span class="invite__kind">{heading}</span>
        <strong class="invite__title">{e.title}</strong>
        <span>{showWhen(e.start, e.end, e.all_day)}</span>
        {e.location && <span class="muted">{e.location}</span>}
        {inv.method === 'reply' && e.attendees.filter((a) => !a.organiser).map((a) => (
          <span key={a.email}>{a.name || a.email}: {STATUS_WORD[a.status]}</span>
        ))}
        {error && <Notice tone="error">{error}</Notice>}
        {inv.method === 'request' && (status !== null || !inv.event_id) && (
          <div class="answer">
            <span>Going?</span>
            {(['accepted', 'tentative', 'declined'] as const).map((s) => (
              <button key={s} type="button" class={`chip${status === s ? ' is-on' : ''}`} aria-pressed={status === s} disabled={busy}
                      onClick={() => void answer(s)}>{({ accepted: 'Yes', tentative: 'Maybe', declined: 'No' } as const)[s]}</button>
            ))}
            {inv.event_id && <span class="muted small">In your calendar</span>}
          </div>
        )}
      </div>
    </div>
  );
}
