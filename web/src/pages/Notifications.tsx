/** My settings › Notifications: new mail and calendar reminders on this device, and the others that
 * have them on. */

import { Button, Card, Checkbox, Notice, Select, formatDate } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api } from '../api';
import { USUAL, can, mine, turnOff, turnOn, type Choices, type PushDevice, type PushStatus } from '../push';
import { useSession } from '../session';
import { useAction, useLoad } from '../ui';

export function Notifications() {
  const [loaded] = useLoad(async () => {
    const status = await api<PushStatus>('/me/push');
    return { status, here: await mine(status).catch(() => null) };
  }, []);
  if (loaded.state === 'loading') return <p class="muted">Loading…</p>;
  if (loaded.state === 'error') return <Notice tone="error">{loaded.error}</Notice>;
  return <Settings start={loaded.data.status} startHere={loaded.data.here} />;
}

function Settings({ start, startHere }: { start: PushStatus; startHere: PushDevice | null }) {
  const { session } = useSession();
  const [status, setStatus] = useState(start);
  const [here, setHere] = useState(startHere);
  const [possible, setPossible] = useState(can());
  const [tested, setTested] = useState(false);
  const [busy, error, run, setError] = useAction();

  const show = async (next: PushStatus) => { setStatus(next); setHere(await mine(next)); };
  const on = (choices: Choices) => run(async () => {
    setTested(false);
    const next = await turnOn(session.user.id, status, choices);
    setPossible(can());
    if (next) await show(next);
    else if (can() !== 'refused') setError('Your browser closed the question without an answer. Try again, and choose Allow.');
  });
  const change = (part: Partial<Choices>) => { if (here) void on({ mail: here.mail, calendar: here.calendar, private: here.private, shared: here.shared, ...part }); };
  // Coming back from the phone's or browser's own settings.
  useEffect(() => {
    const look = () => setPossible(can());
    window.addEventListener('focus', look);
    return () => window.removeEventListener('focus', look);
  }, []);

  const others = status.devices.filter((d) => d.id !== here?.id);
  return (
    <div class="owner-row push-row">
      <Card title="This device">
        {here ? (
          <div class="form">
            <Checkbox label="New email" checked={here.mail} disabled={busy} onChecked={(v) => change({ mail: v })} />
            {here.mail && status.shared.map((s) => (
              <Checkbox key={s.id} label={`New email to ${s.address}`} checked={here.shared.includes(s.id)} disabled={busy}
                        onChecked={(v) => change({ shared: v ? [...here.shared, s.id] : here.shared.filter((x) => x !== s.id) })} />
            ))}
            <Checkbox label="Calendar reminders" checked={here.calendar} disabled={busy} onChecked={(v) => change({ calendar: v })} />
            <Select label="Show" value={here.private ? 'private' : 'all'} onValue={(v) => change({ private: v === 'private' })}
                    options={[['all', 'Who it’s from and what about'], ['private', 'Only that there’s something new']]}
                    hint={status.encrypted ? 'Your mail is encrypted, so new email never says who it’s from.' : 'What people near you could read on the screen.'} />
            <div class="actions">
              <Button busy={busy} onClick={() => void run(async () => { setTested(false); await api(`/me/push/${here.id}/test`, 'POST'); setTested(true); })}>Send a test</Button>{' '}
              <Button busy={busy} onClick={() => void run(async () => { setTested(false); await show(await turnOff(here)); })}>Turn off</Button>
            </div>
            {tested && <p class="muted">Sent. If nothing shows, check this device’s own settings: notifications allowed for Inbox or your browser, and Focus or Do Not Disturb off.</p>}
          </div>
        ) : possible === 'yes' ? (
          <>
            <p>Hear about new email and calendar reminders, even when Inbox is closed.</p>
            <div class="actions"><Button variant="primary" busy={busy} onClick={() => void on(USUAL)}>Turn on notifications</Button></div>
          </>
        ) : possible === 'home-screen' ? (
          <>
            <p>On an iPhone or iPad, notifications work once Inbox is on your Home Screen:</p>
            <ol class="howto__steps">
              <li><span class="howto__n">1</span><span>In Safari, tap <strong>Share</strong>, then <strong>Add to Home Screen</strong>.</span></li>
              <li><span class="howto__n">2</span><span>Open Inbox from its new icon, and sign in.</span></li>
              <li><span class="howto__n">3</span><span>Come back here and turn them on.</span></li>
            </ol>
          </>
        ) : possible === 'refused' ? (
          <Notice tone="warning">This device was told not to show notifications from Inbox, and Inbox can’t ask again. Allow them in the
            browser’s settings for this site, or in your phone’s Settings under Notifications, then come back.</Notice>
        ) : (
          <p class="muted">This browser can’t show notifications. Try Chrome, Edge, Firefox or Safari, kept up to date.</p>
        )}
        {error && <Notice tone="error">{error}</Notice>}
      </Card>
      <Card title={here ? 'Your other devices' : 'Your devices'}>
        {others.length === 0 ? <p class="muted">{here ? 'None yet. Open these settings on another device to turn them on there.' : 'None have notifications on.'}</p> : (
          <table class="table">
            <thead><tr><th>Device</th><th>Since</th><th /></tr></thead>
            <tbody>
              {others.map((d) => (
                <tr key={d.id}>
                  <td>{d.label}</td><td>{formatDate(d.created_at)}</td>
                  <td class="table__actions"><Button busy={busy} onClick={() => void run(async () => show(await api<PushStatus>(`/me/push/${d.id}`, 'DELETE')))}>Turn off</Button></td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <p class="muted small">Signing out on a device, or changing your password, stops its notifications too.</p>
      </Card>
    </div>
  );
}
