/**
 * Colours: the palette button's box in the top bar, as in AstrologyStudio, so the Studio Apps
 * work the same way on their own.
 *
 * A light background, a dark background and an accent colour (light or dark is the button beside
 * it). Each choice shows, and is kept for the person, straight away; small previews show light
 * and dark side by side. "Standard colours" goes back to Inbox's own. The rest of the choices
 * (text size, buttons) are in My settings > Appearance.
 */

import { Button, Modal } from '@studioapps/ui';
import type { ComponentChildren } from 'preact';
import { useRef, useState } from 'preact/hooks';
import { look, saveLook, useLook, type Look, type Mode } from '../look';
import { describe } from '../ui';

/** The palette: a drawing in the colour of the text around it. */
export function PaletteIcon() {
  return (
    <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"
         stroke-linejoin="round" aria-hidden="true">
      <path d="M12 3a9 9 0 1 0 0 18c1.2 0 1.8-.8 1.8-1.7 0-.5-.2-.9-.5-1.3-.3-.4-.5-.8-.5-1.3 0-1 .8-1.7 1.8-1.7H17a4 4 0 0 0 4-4C21 6.6 17 3 12 3z" />
      <circle cx="7.5" cy="11" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="10" cy="7.3" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="14.5" cy="7.3" r="1.2" fill="currentColor" stroke="none" />
      <circle cx="17.2" cy="11" r="1.2" fill="currentColor" stroke="none" />
    </svg>
  );
}

export function Colours({ onClose }: { onClose: () => void }) {
  const kit = look();
  const mine = useLook();
  const [error, setError] = useState<string | null>(null);
  const queue = useRef<Promise<unknown>>(Promise.resolve());
  if (!kit) return null;
  // Light or dark stays as it is: that's the button beside this one.
  const picked = document.documentElement.dataset.theme === 'dark' ? 'dark' : 'light';
  const now: Look = mine ?? { ...kit.STANDARD, mode: picked };
  const custom = now.accent !== 'app' && !kit.ACCENTS.some(([hex]) => hex === now.accent);
  const accentName = now.accent === 'app' ? "Inbox's own" : custom ? `#${now.accent}` : kit.ACCENTS.find(([hex]) => hex === now.accent)?.[1];

  const save = (next: Look | null) => {
    setError(null);
    // One at a time, in the order they were made, so the last choice is the one kept.
    queue.current = queue.current.then(() => saveLook(next)).catch((e: unknown) => setError(`That didn't save. ${describe(e)}`));
  };
  const choose = (patch: Partial<Look>) => {
    const next = { ...now, ...patch };
    kit.set(next);
    save(next);
  };
  const reset = () => { kit.set(null); save(null); };

  return (
    <Modal title="Colours" onClose={onClose}>
      <div class="ui-modal__body">
        <p class="muted small">The same palettes as the Studio Apps. Each choice shows straight away and is kept for your account.
          Text size and buttons are in My settings &gt; Appearance.</p>
        <div class="look__rows look__rows--box">
          {(['light', 'dark'] as Mode[]).map((mode) => (
            <Row key={mode} label={mode === 'light' ? 'Light background' : 'Dark background'}>
              {Object.entries(kit.BACKGROUNDS[mode]).map(([id, b]) => (
                <label key={id} class={`look__bg${mine && now[mode] === id ? ' is-chosen' : ''}`} style={{ background: b.bg, color: b.text }}>
                  <input type="radio" class="sr-only" name={`colours-${mode}`} checked={!!mine && now[mode] === id}
                         onChange={() => choose({ [mode]: id })} />
                  {b.name}
                </label>
              ))}
            </Row>
          ))}
          <Row label="Accent colour" hint={mine ? accentName : undefined}>
            <div class="look__dots">
              <label class={`look__dot look__dot--app${mine && now.accent === 'app' ? ' is-chosen' : ''}`} title="Inbox's own">
                <input type="radio" class="sr-only" name="colours-accent" aria-label="Inbox's own"
                       checked={!!mine && now.accent === 'app'} onChange={() => choose({ accent: 'app' })} />
              </label>
              {kit.ACCENTS.map(([hex, name]) => (
                <label key={hex} class={`look__dot${mine && now.accent === hex ? ' is-chosen' : ''}`} title={name} style={{ background: `#${hex}` }}>
                  <input type="radio" class="sr-only" name="colours-accent" aria-label={name}
                         checked={!!mine && now.accent === hex} onChange={() => choose({ accent: hex })} />
                </label>
              ))}
              <label class={`btn look__custom${mine && custom ? ' is-chosen' : ''}`}>
                <input type="color" value={`#${now.accent === 'app' ? '4768da' : now.accent}`}
                       onChange={(e) => choose({ accent: e.currentTarget.value.slice(1).toLowerCase() })} />
                Your own
              </label>
            </div>
          </Row>
        </div>
        <div class="look__previews">
          <Preview look={now} mode="light" />
          <Preview look={now} mode="dark" />
        </div>
        {error && <p class="field__error" role="alert">{error}</p>}
      </div>
      <div class="ui-modal__foot colours__foot">
        <span class="muted small colours__note">{mine ? 'Your colours' : 'Standard colours'}</span>
        <Button onClick={reset} disabled={!mine}>Standard colours</Button>
        <Button variant="primary" onClick={onClose}>Done</Button>
      </div>
    </Modal>
  );
}

function Row({ label, hint, children }: { label: string; hint?: string | undefined; children: ComponentChildren }) {
  return (
    <fieldset class="look__row">
      <legend class="sr-only">{label}</legend>
      <div aria-hidden="true">
        <strong>{label}</strong>
        {hint && <div class="muted small">{hint}</div>}
      </div>
      <div class="look__control">{children}</div>
    </fieldset>
  );
}

/** A small page in light or dark, so both can be seen at once. */
function Preview({ look: choice, mode }: { look: Look; mode: Mode }) {
  const kit = look()!;
  const t = kit.tokens(choice.accent === 'app' ? { ...choice, accent: '4768da' } : choice, mode);
  return (
    <div class="look__preview" aria-hidden="true" style={{ background: t.bg, borderColor: t.border, color: t.text }}>
      <div class="look__page" style={{ background: t.surface, borderColor: t.border }}>
        <strong>{mode === 'light' ? 'Light' : 'Dark'}</strong>
        <div>Some text and <span style={{ color: t.link, textDecoration: 'underline' }}>a link</span></div>
        <div class="look__note" style={{ background: t['accent-soft'], color: t['accent-text'], borderColor: t.accent }}>A highlight</div>
        <div><span class="look__button" style={{ background: t.accent, color: t['on-accent'] }}>Save</span></div>
      </div>
    </div>
  );
}
