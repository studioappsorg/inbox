/**
 * Mail's windows, as in ProtonMail: reading and writing open in windows docked to the bottom right
 * of the mail area, each half its width. The first takes the right half, the next the left half,
 * and more open over the top of those, a little up and to the left. The list stays usable behind
 * them. Each can be made as big as the mail area and back again; clicking one brings it to the
 * front. On a narrow screen there's room for only one, so each fills the mail area; on a phone, the
 * whole screen, with a back arrow (and the phone's own Back) to close it.
 */

import type { ComponentChildren } from 'preact';
import { Ic } from './icons';
import { screenScale } from '@studioapps/ui';
import { useBackCloses, usePhone } from './phone';
import { createPortal } from 'preact/compat';
import { useEffect, useId, useLayoutEffect, useState } from 'preact/hooks';

/** Where a window sits: which half (0 right, 1 left), how many are under it there, and its order. */
export interface Place {
  slot: number;
  layer: number;
  z: number;
}

const GAP = 12;
const STEP = 32; // each window over others sits this much up and to the left
const NARROW = 760; // below this width of mail area, one window fills it

/** The next window's place, beside or over the open ones. */
export function nextPlace(open: Place[], z: number): Place {
  const count = [0, 1].map((slot) => open.filter((p) => p.slot === slot).length);
  const slot = count[1]! < count[0]! ? 1 : 0;
  const layer = Math.max(-1, ...open.filter((p) => p.slot === slot).map((p) => p.layer)) + 1;
  return { slot, layer, z };
}

interface Area { left: number; top: number; width: number; height: number }

function measure(): Area {
  // In the app's own pixels: the app may be scaled to fit the screen (Fit to screen, or Text size
  // in StudioHub), and a window's place is set in those, while the screen is measured in the
  // window's. Unconverted, a window lands short of its place when scaled down and past the mail
  // area (its Send and close buttons off screen) when scaled up.
  const scale = screenScale();
  const el = document.querySelector<HTMLElement>('.shell--app .content');
  const r = el?.getBoundingClientRect();
  if (!r || r.width === 0) return { left: 0, top: 0, width: window.innerWidth / scale, height: window.innerHeight / scale };
  // Only the part on the screen: on a phone the mail area runs on below it, and the window's
  // buttons must stay in view.
  const top = Math.max(r.top, 0);
  const left = Math.max(r.left, 0);
  const bottom = Math.min(r.bottom, window.innerHeight);
  const right = Math.min(r.right, window.innerWidth);
  return {
    left: left / scale,
    top: top / scale,
    width: Math.max(0, right - left) / scale,
    height: Math.max(0, bottom - top) / scale,
  };
}

/** The mail area's place on the screen, kept current: checked each frame, because the area is
 * replaced when the screen changes (coming from Contacts or Calendar) and moves when panels open,
 * close or scroll, and none of that is a resize of the element a window first found. */
function useArea(): Area {
  const [area, setArea] = useState<Area>(measure);
  useLayoutEffect(() => {
    let frameId = 0;
    const update = () => {
      setArea((was) => {
        const now = measure();
        return now.left === was.left && now.top === was.top && now.width === was.width && now.height === was.height ? was : now;
      });
      frameId = requestAnimationFrame(update);
    };
    update();
    return () => cancelAnimationFrame(frameId);
  }, []);
  return area;
}

function frame(area: Area, place: Place, big: boolean, wanted?: number): Record<string, string | number> {
  if (big || area.width < NARROW) {
    const inset = area.width < NARROW ? 0 : 6;
    return { left: area.left + inset, top: area.top + inset, width: area.width - 2 * inset, height: area.height - 2 * inset };
  }
  const half = Math.floor((area.width - 3 * GAP) / 2);
  const width = wanted ? Math.min(wanted, area.width - 2 * GAP) : half;
  const bottom = area.top + area.height - GAP - place.layer * STEP;
  const top = Math.max(area.top + GAP, bottom - Math.min(area.height - 2 * GAP, 900));
  const right = area.left + area.width - GAP - place.slot * (half + GAP) - place.layer * STEP;
  const left = Math.max(area.left + GAP, right - width);
  return { left, top, width: right - left, height: Math.max(200, bottom - top) };
}

export function MailWindow({ title, place, width, tools, onFront, onClose, children }: {
  title: string;
  /** A narrower window than the usual half of the mail area (Contacts), in pixels. */
  width?: number;
  /** Small buttons at the end of the title bar. */
  tools?: ComponentChildren;
  place: Place;
  onFront: () => void;
  onClose: () => void;
  children: ComponentChildren;
}) {
  const id = useId();
  const area = useArea();
  const [big, setBig] = useState(false);
  const narrow = area.width < NARROW;
  const phone = usePhone();
  // Contacts (the one with a width) stays above the bar of tools; mail covers it.
  const cover = phone && !width;
  useBackCloses(phone, onClose);
  // A window opened over others comes to the front with its first click; Esc closes it.
  useEffect(() => {
    const keys = (e: KeyboardEvent) => {
      if (e.key !== 'Escape' || e.defaultPrevented) return;
      const top = Math.max(...Array.from(document.querySelectorAll<HTMLElement>('.mail-window'), (w) => Number(w.style.zIndex) || 0));
      if (top !== 100 + place.z || document.querySelector('dialog[open]')) return;
      e.preventDefault();
      onClose();
    };
    window.addEventListener('keydown', keys);
    return () => window.removeEventListener('keydown', keys);
  }, [place.z, onClose]);
  // On the page itself, not inside the mail area: the area's layout would otherwise be where
  // "fixed" is measured from.
  return createPortal(
    <section class={`mail-window${big || narrow ? ' is-big' : ''}${phone ? ' is-phone' : ''}${cover ? ' is-cover' : ''}`} role="dialog" aria-labelledby={id}
             style={{ ...(cover ? {} : frame(area, place, big, width)), zIndex: 100 + place.z }}
             onPointerDownCapture={onFront} onFocusCapture={onFront}>
      <header class="mail-window__head">
        {phone && <button type="button" class="mail-window__button" aria-label="Back" onClick={onClose}><Ic name="chevron-left" /></button>}
        <h2 id={id} title={title}>{title}</h2>
        {tools}
        {!narrow && (
          <button type="button" class="mail-window__button" onClick={() => setBig(!big)}
                  aria-label={big ? 'Make smaller again' : 'Make it as big as the mail area'}
                  title={big ? 'Make smaller again' : 'Make it as big as the mail area'}>
            {big
              ? <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M6 1v5H1M10 15v-5h5M6 6 1 1M10 10l5 5" /></svg>
              : <svg viewBox="0 0 16 16" aria-hidden="true"><path d="M1 6V1h5M15 10v5h-5M1 1l5 5M15 15l-5-5" /></svg>}
          </button>
        )}
        {!phone && <button type="button" class="mail-window__button" aria-label="Close" title="Close" onClick={onClose}>×</button>}
      </header>
      {children}
    </section>,
    document.body,
  );
}
