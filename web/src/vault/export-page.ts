/**
 * The one-off page for someone who has left (/p/vault/<token>): their passphrase opens their
 * passwords here, in their browser, and they're saved as a CSV file. Then the link stops working.
 */

import { CantOpen, unlock, type LockedKeys } from './core';
import { download, toCsv, type Opened, type Stored } from './items';

const main = document.getElementById('export')!;
const form = main.querySelector('form')!;
const field = form.querySelector('input')!;
const button = form.querySelector('button')!;
const said = main.querySelector('.error')!;
const here = location.pathname.replace(/\/$/, '');

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  said.textContent = '';
  button.disabled = true;
  button.textContent = 'Opening…';
  try {
    const answer = await fetch(`${here}/data`, { credentials: 'omit', cache: 'no-store' });
    if (!answer.ok) throw new Error('This link has been used, or has expired.');
    const { keys, items } = (await answer.json()) as { keys: LockedKeys; items: Stored[] };
    const vault = await unlock(field.value, keys);
    const opened: Opened[] = await Promise.all(
      items.map(async (item) => ({ ...item, plain: item.secrets ? await vault.openSecrets(item.id, item.secrets) : {} })),
    );
    download(`my-vault-${new Date().toISOString().slice(0, 10)}.csv`, toCsv(opened));
    await fetch(`${here}/done`, { method: 'POST', credentials: 'omit' });
    field.value = '';
    form.remove();
    main.querySelector('p')!.textContent =
      `Saved: ${opened.length} ${opened.length === 1 ? 'item' : 'items'}. Import the file into your new password manager, then delete it. This link no longer works.`;
  } catch (e) {
    said.textContent = e instanceof CantOpen ? "That isn't your My Vault passphrase." : e instanceof Error ? e.message : String(e);
    button.disabled = false;
    button.textContent = 'Open and download';
  }
});
