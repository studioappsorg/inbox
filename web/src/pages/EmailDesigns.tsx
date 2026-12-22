/** Owner > Email designs, as in AstrologyStudio: who Inbox's emails are from, and each email's
 * wording. Clicking an email opens it in a window to change, with a preview in light, dark and
 * plain text, a test put in your own Inbox, and a way back to the original. */

import { Badge, Button, Card, Checkbox, Field, Modal, Notice, TextArea } from '@studioapps/ui';
import { useEffect, useState } from 'preact/hooks';
import { api, ApiError } from '../api';
import { navigate } from '../router';
import { describe, useAction, useLoad } from '../ui';

interface EmailLook {
  sender_name: string;
  reply_to: string;
  always_dark: boolean;
  business_name: string;
  logo: string;
  logo_dark: string;
  accent: string;
  footer: string[];
  from_hub: boolean;
  logos: { light: boolean | null; dark: boolean | null };
}

interface EmailTemplate {
  key: string;
  label: string;
  to: string;
  placeholders: string[];
  required: string[];
  subject: string;
  body: string;
  customised: boolean;
}

interface Preview { subject: string; text: string; html: string; html_dark: string; always_dark: boolean }

export function EmailDesigns({ base, onSaved }: { base: string; onSaved: () => void }) {
  return (
    <div class="owner-row">
      <EmailLookCard base={base} onSaved={onSaved} />
      <EmailList />
    </div>
  );
}

/** Who the emails are from, where replies go, and (from Business) the look they share. */
function EmailLookCard({ base, onSaved }: { base: string; onSaved: () => void }) {
  const [look] = useLoad(() => api<EmailLook>('/email/look'), []);
  const [value, setValue] = useState<EmailLook | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, error, run] = useAction();
  useEffect(() => { if (look.state === 'ready') setValue(look.data); }, [look.state]);
  if (look.state === 'error') return <Notice tone="error">{look.error}</Notice>;
  if (!value) return null;
  // The logo on the background the emails have.
  const logo = value.always_dark ? value.logo_dark || value.logo : value.logo || value.logo_dark;
  const onDark = logo === value.logo_dark && logo !== value.logo;
  const set = (change: Partial<EmailLook>) => { setValue({ ...value, ...change }); setSaved(false); };
  return (
    <form class="card form" onSubmit={(e) => {
      e.preventDefault();
      void run(async () => {
        setValue(await api<EmailLook>('/email/look', 'PUT', { sender_name: value.sender_name, reply_to: value.reply_to, always_dark: value.always_dark }));
        setSaved(true);
        onSaved();
      });
    }}>
      <h2 class="card__title">The look of every email</h2>
      {error && <Notice tone="error">{error}</Notice>}
      {saved && <Notice tone="success">Saved.</Notice>}
      <Field label="Sender name" value={value.sender_name} onValue={(v) => set({ sender_name: v })} id="email-sender"
             placeholder={value.business_name || 'Inbox'} hint="Shown as who it's from, and as {site} in the emails. Empty: the business's name." />
      <Field label="Reply-to address" type="email" value={value.reply_to} onValue={(v) => set({ reply_to: v })} id="email-reply-to"
             hint="Where replies go. Empty: replies go nowhere." />
      <Checkbox label="Always send emails in dark mode" checked={value.always_dark} onChecked={(always_dark) => set({ always_dark })}
                hint="Off: each email comes in light and dark, and follows the reader's mail app." />
      <div class={`email-look__brand${logo ? ` email-look__brand--${onDark ? 'dark' : 'light'}` : ''}`}>
        {logo
          ? <img src={logo} alt="" class="email-look__logo" />
          : <span class="email-look__name">{value.sender_name || value.business_name || 'Inbox'}</span>}
        <span class="email-look__swatch" style={{ background: value.accent }} aria-label={`Accent colour ${value.accent}`} />
      </div>
      <LogoCheck logos={value.logos} />
      <p class="muted small">
        {value.from_hub
          ? "The logo, accent colour and footer come from StudioHub's Business settings."
          : <>The logo, accent colour and footer come from <a href="#" onClick={(e) => { e.preventDefault(); navigate(`${base}/business`); }}>Business</a>.</>}
      </p>
      <div class="actions"><Button type="submit" variant="primary" busy={busy}>Save</Button></div>
    </form>
  );
}

/** Whether the logos go inside the emails: they're carried in the email itself, so they show
 * straight away, and a logo that can't be read gives way to the name. */
function LogoCheck({ logos }: { logos: EmailLook['logos'] }) {
  const line = (label: string, ok: boolean | null) =>
    ok === null ? `${label}: none uploaded` : ok ? `${label}: ✓ in every email` : `${label}: couldn't be read, so the name shows instead`;
  const bad = logos.light === false || logos.dark === false;
  return (
    <p class={`small ${bad ? 'email-look__bad' : 'muted'}`}>
      {line('Logo for light backgrounds', logos.light)}<br />{line('Logo for dark backgrounds', logos.dark)}
    </p>
  );
}

/** Each email; clicking one opens it to change, with a preview, in a window. */
function EmailList() {
  const [templates, reload] = useLoad(() => api<{ data: EmailTemplate[] }>('/email/templates'), []);
  const [open, setOpen] = useState<string | null>(null);
  const shown = templates.state === 'ready' ? templates.data.data.find((t) => t.key === open) ?? null : null;
  return (
    <Card title="Emails">
      <p class="muted">What each email says. Click one to change it, see it in light, dark and plain text, and put a test in your own Inbox.</p>
      {templates.state === 'error' && <Notice tone="error">{templates.error}</Notice>}
      {templates.state === 'ready' && (
        <ul class="email-list">
          {templates.data.data.map((t) => (
            <li key={t.key}>
              <button type="button" class="link-button" aria-haspopup="dialog" onClick={() => setOpen(t.key)}>{t.label}</button>
              {t.customised && <Badge tone="accent">Changed</Badge>}
              <span class="muted small email-list__to">{t.to}</span>
            </li>
          ))}
        </ul>
      )}
      {shown && (
        <Modal title={shown.label} intro={`Goes to ${shown.to.charAt(0).toLowerCase()}${shown.to.slice(1)}.`} onClose={() => setOpen(null)}>
          <TemplateEditor key={shown.key} template={shown} onSaved={reload} />
        </Modal>
      )}
    </Card>
  );
}

type View = 'light' | 'dark' | 'plain';

function TemplateEditor({ template, onSaved }: { template: EmailTemplate; onSaved: () => void }) {
  const [subject, setSubject] = useState(template.subject);
  const [body, setBody] = useState(template.body);
  const [preview, setPreview] = useState<Preview | null>(null);
  const [picked, setView] = useState<View>(document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light');
  const [problem, setProblem] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [busy, error, run] = useAction();

  // Emails that always go out dark have no light version to look at.
  const views: View[] = preview?.always_dark ? ['dark', 'plain'] : ['light', 'dark', 'plain'];
  const view = views.includes(picked) ? picked : 'dark';

  // The preview follows the typing, a moment after the last key.
  useEffect(() => {
    const timer = setTimeout(() => {
      api<Preview>(`/email/templates/${template.key}/preview`, 'POST', { subject, body })
        .then((p) => { setPreview(p); setProblem(null); })
        .catch((e: unknown) => setProblem(e instanceof ApiError && e.detail ? e.detail : describe(e)));
    }, 350);
    return () => clearTimeout(timer);
  }, [subject, body]);

  const save = () => run(async () => {
    setNote(null);
    await api(`/email/templates/${template.key}`, 'PUT', { subject, body });
    setNote('Saved. The next one goes out like this.');
    onSaved();
  });
  const test = () => run(async () => {
    setNote(null);
    const r = await api<{ to: string }>(`/email/templates/${template.key}/test`, 'POST', { subject, body });
    setNote(`A test is in your Inbox (${r.to}).`);
  });
  const reset = () => {
    if (!confirm('Put this email back to the original wording?')) return;
    void run(async () => {
      const t = await api<EmailTemplate>(`/email/templates/${template.key}`, 'DELETE');
      setSubject(t.subject);
      setBody(t.body);
      setNote('Back to the original.');
      onSaved();
    });
  };
  return (
    <form class="ui-modal__form" onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <div class="ui-modal__body email-editor">
      {error && <Notice tone="error">{error}</Notice>}
      {note && <Notice tone="success">{note}</Notice>}
      <div class="email-editor__grid">
        <div class="email-editor__words">
          <Field label="Subject" value={subject} onValue={setSubject} id={`subject-${template.key}`} required />
          <TextArea label="Body" value={body} onValue={setBody} id={`body-${template.key}`} rows={12} required
                    hint="A blank line starts a new paragraph. **bold**, *italic*, [text](https://…), and [[Button text|{link}]] on a line of its own." />
          <p class="muted small">
            You can use {template.placeholders.map((p) => <code key={p}>{`{${p}}`}</code>)}
            {template.required.length > 0 && <>. It must include {template.required.map((p) => <code key={p}>{`{${p}}`}</code>)}</>}.
          </p>
          {problem && <Notice tone="error">{problem}</Notice>}
        </div>
        <div class="email-editor__preview">
          <div class="segmented" role="group" aria-label="Preview">
            {views.map((v) => (
              <button key={v} type="button" class={view === v ? 'is-active' : ''} aria-pressed={view === v} onClick={() => setView(v)}>
                {v === 'light' ? 'Light' : v === 'dark' ? 'Dark' : 'Plain text'}
              </button>
            ))}
          </div>
          {preview && <p class="small email-editor__subject"><strong>{preview.subject}</strong></p>}
          {preview && (view === 'plain'
            ? <pre class="email-editor__text">{preview.text}</pre>
            : <iframe class="email-editor__frame" title={`Preview of ${template.label}`} sandbox=""
                      srcdoc={view === 'dark' ? preview.html_dark : preview.html} />)}
        </div>
      </div>
      </div>
      <div class="ui-modal__foot">
        <Button type="submit" variant="primary" busy={busy}>Save</Button>
        <Button onClick={() => void test()}>Send me a test</Button>
        <Button onClick={reset} disabled={!template.customised && subject === template.subject && body === template.body}>Reset to default</Button>
      </div>
    </form>
  );
}
