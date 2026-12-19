/**
 * The editor for a message's text and for a signature: bold, italic, underline, lists, links and
 * pictures. A picture is added from a file, pasted or dropped in; it's scaled down here and kept in
 * the text (as data:) until the message is saved or sent, when Inbox makes it part of the message.
 * Click a picture to make it smaller or larger, link it, or remove it.
 */

import { Ic } from './icons';
import type { ComponentChildren, RefObject } from 'preact';
import { useEffect, useRef, useState } from 'preact/hooks';

const TYPES = ['image/png', 'image/jpeg', 'image/gif', 'image/webp'];

/** A picture file as a data: address, scaled down to `maxWidth` pixels wide (GIFs, which may move,
 * and pictures already small enough, are kept as they are). */
export async function pictureData(file: File, maxWidth: number): Promise<string> {
  if (!TYPES.includes(file.type)) throw new Error(`${file.name || 'That file'} isn't a picture Inbox can add (PNG, JPEG, GIF or WebP)`);
  const original = await new Promise<string>((done, fail) => {
    const reader = new FileReader();
    reader.onload = () => done(String(reader.result));
    reader.onerror = () => fail(new Error(`Couldn't read ${file.name || 'the picture'}`));
    reader.readAsDataURL(file);
  });
  if (file.type === 'image/gif') return original;
  const image = await new Promise<HTMLImageElement>((done, fail) => {
    const img = new Image();
    img.onload = () => done(img);
    img.onerror = () => fail(new Error(`Couldn't open ${file.name || 'the picture'}`));
    img.src = original;
  });
  if (image.naturalWidth <= maxWidth && file.size < 1024 * 1024) return original;
  const scale = Math.min(1, maxWidth / image.naturalWidth);
  const canvas = document.createElement('canvas');
  canvas.width = Math.round(image.naturalWidth * scale);
  canvas.height = Math.round(image.naturalHeight * scale);
  canvas.getContext('2d')!.drawImage(image, 0, 0, canvas.width, canvas.height);
  // Photos as JPEG; anything that may be see-through (a logo) stays PNG.
  return file.type === 'image/jpeg' ? canvas.toDataURL('image/jpeg', 0.85) : canvas.toDataURL('image/png');
}

const SIZES: Array<[string, string]> = [['Small', '120px'], ['Medium', '240px'], ['Large', '480px'], ['Full width', '100%']];

export function RichEditor({
  editor, label, initial, maxPictureWidth = 1600, onChange, onError, extra, class: className = '',
}: {
  editor: RefObject<HTMLDivElement | null>;
  label: string;
  /** The starting HTML, put in once. Set editor.current.innerHTML yourself to change it later. */
  initial?: string;
  maxPictureWidth?: number;
  onChange: () => void;
  onError: (message: string | null) => void;
  /** More buttons for the toolbar (Compose's Attach). */
  extra?: ComponentChildren;
  class?: string;
}) {
  const picker = useRef<HTMLInputElement>(null);
  const [chosen, setChosen] = useState<HTMLImageElement | null>(null);

  useEffect(() => {
    if (initial !== undefined && editor.current) editor.current.innerHTML = initial;
  }, []);

  const format = (command: string, value?: string) => {
    editor.current?.focus();
    document.execCommand(command, false, value);
    onChange();
  };

  const link = () => {
    // Asked before focus moves, so a chosen picture or words stay chosen.
    const url = prompt('Link to (https://…, or mailto:name@example.com)');
    if (!url) return;
    if (!/^(https?:|mailto:|tel:)/i.test(url.trim())) return onError('A link starts with https://, mailto: or tel:');
    if (chosen) {
      const range = document.createRange();
      range.selectNode(chosen.parentElement?.tagName === 'A' ? chosen.parentElement : chosen);
      const selection = window.getSelection();
      selection?.removeAllRanges();
      selection?.addRange(range);
    }
    format('createLink', url.trim());
  };

  const insert = async (files: File[]) => {
    onError(null);
    try {
      for (const file of files) {
        const src = await pictureData(file, maxPictureWidth);
        editor.current?.focus();
        document.execCommand('insertHTML', false, `<img src="${src}" alt="" style="max-width:100%">`);
      }
      onChange();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  };

  const pictures = (list: FileList | DataTransferItemList | null): File[] => {
    const found: File[] = [];
    const items: Array<File | DataTransferItem> = list ? Array.from(list as ArrayLike<File | DataTransferItem>) : [];
    for (const item of items) {
      const file = item instanceof File ? item : item.kind === 'file' ? item.getAsFile() : null;
      if (file && file.type.startsWith('image/')) found.push(file);
    }
    return found;
  };

  const resize = (width: string) => {
    if (!chosen) return;
    chosen.style.width = width;
    chosen.style.maxWidth = '100%';
    chosen.style.height = 'auto';
    chosen.removeAttribute('width');
    chosen.removeAttribute('height');
    onChange();
  };

  return (
    <>
      <div class="compose__tools" role="toolbar" aria-label="Formatting">
        <button type="button" class="btn" onClick={() => format('bold')} aria-label="Bold"><b>B</b></button>
        <button type="button" class="btn" onClick={() => format('italic')} aria-label="Italic"><i>I</i></button>
        <button type="button" class="btn" onClick={() => format('underline')} aria-label="Underline"><u>U</u></button>
        <button type="button" class="btn" onClick={() => format('insertUnorderedList')} aria-label="Bulleted list">• List</button>
        <button type="button" class="btn" onClick={() => format('insertOrderedList')} aria-label="Numbered list">1. List</button>
        <button type="button" class="btn" onMouseDown={(e) => e.preventDefault()} onClick={link} aria-label="Link"><Ic name="link" /> Link</button>
        <button type="button" class="btn" onClick={() => picker.current?.click()} aria-label="Picture"><Ic name="picture" /> Picture</button>
        <input ref={picker} type="file" accept={TYPES.join(',')} multiple hidden
               onChange={(e) => { void insert(pictures(e.currentTarget.files)); e.currentTarget.value = ''; }} />
        {extra}
      </div>
      {chosen && editor.current?.contains(chosen) && (
        <div class="compose__picture" role="toolbar" aria-label="Picture">
          <span class="muted">Picture:</span>
          {SIZES.map(([name, width]) => (
            <button key={name} type="button" class="link-button" onClick={() => resize(width)}>{name}</button>
          ))}
          <button type="button" class="link-button" onMouseDown={(e) => e.preventDefault()} onClick={link}>Link it</button>
          <button type="button" class="link-button" onClick={() => {
            (chosen.parentElement?.tagName === 'A' && chosen.parentElement.childNodes.length === 1 ? chosen.parentElement : chosen).remove();
            setChosen(null);
            onChange();
          }}>Remove</button>
        </div>
      )}
      <div class={`compose__editor ${className}`} ref={editor} contentEditable role="textbox" aria-multiline="true" aria-label={label}
           onInput={onChange}
           onKeyDown={() => setChosen(null)}
           onClick={(e) => {
             const target = e.target as HTMLElement;
             if (target.tagName === 'IMG') {
               e.preventDefault();
               setChosen(target as HTMLImageElement);
               const range = document.createRange();
               range.selectNode(target);
               window.getSelection()?.removeAllRanges();
               window.getSelection()?.addRange(range);
             } else {
               setChosen(null);
             }
           }}
           onPaste={(e) => {
             const files = pictures(e.clipboardData?.items ?? null);
             if (files.length) {
               e.preventDefault();
               void insert(files);
             }
           }}
           onDragOver={(e) => { if (e.dataTransfer?.types.includes('Files')) e.preventDefault(); }}
           onDrop={(e) => {
             const files = pictures(e.dataTransfer?.files ?? null);
             if (files.length) {
               e.preventDefault();
               void insert(files);
             }
           }} />
    </>
  );
}
