/**
 * Parts of the app fetched only when they're needed (the OpenPGP code). A download that fails, as when
 * the connection drops for a moment, is tried again, and is never what later uses get: otherwise one
 * blip would keep encrypted mail shut until the page was reloaded.
 */

import { Unreachable } from './reach';

/** It couldn't be loaded although Inbox answers: most likely this page is from before an update. */
export class NeedsReload extends Error {
  constructor() {
    super("Part of Inbox couldn't be loaded. Reload the page, then try again.");
  }
}

/** `answers`: whether the server can be reached, asked only once every try has failed. */
export function lazy<T>(get: () => Promise<T>, answers: () => Promise<boolean>, waits: number[] = [500, 2000]): () => Promise<T> {
  let loading: Promise<T> | null = null;
  const load = async (): Promise<T> => {
    for (let n = 0; ; n++) {
      try {
        return await get();
      } catch (error) {
        console.error(error);
        const wait = waits[n];
        if (wait === undefined) throw (await answers()) ? new NeedsReload() : new Unreachable();
        await new Promise((done) => setTimeout(done, wait));
      }
    }
  };
  return () => {
    if (!loading) {
      const mine = (loading = load());
      mine.catch(() => { if (loading === mine) loading = null; });
    }
    return loading;
  };
}
