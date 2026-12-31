/**
 * Getting an answer from the Inbox server, when the connection comes and goes: a laptop waking up,
 * Wi-Fi changing, the server restarting for an update. Only a request that really got no answer is
 * `Unreachable`; a mistake in the app's own code (also a TypeError, as a failed fetch is) isn't.
 */

export class Unreachable extends Error {
  constructor() {
    super("Couldn't reach Inbox. Check your connection and try again.");
  }
}

/** How long to wait before each further try at reading something. */
const WAITS = [400, 1500];

let answering = true;
const listeners = new Set<() => void>();

/** Whether the last request got an answer. */
export function reachable(): boolean {
  return answering;
}

export function onReachable(listener: () => void): () => void {
  listeners.add(listener);
  return () => { listeners.delete(listener); };
}

export function answered(yes: boolean): void {
  if (answering === yes) return;
  answering = yes;
  listeners.forEach((l) => l());
}

/** The server is there but Inbox isn't (yet): the proxy in front answers for it. */
function fromProxy(response: Response): boolean {
  if (response.status !== 502 && response.status !== 504) return false;
  // Inbox's own 502s are problem details, and are for showing.
  return !(response.headers.get('content-type') ?? '').includes('json');
}

/** `fetch`, trying again for a moment when there's no answer. Only reading is tried again: a change
 * (sending an email, say) may have been made even though its answer was lost. */
export async function reach(url: string, init: RequestInit = {}, waits: number[] = WAITS): Promise<Response> {
  const tries = (init.method ?? 'GET') === 'GET' ? waits : [];
  for (let n = 0; ; n++) {
    try {
      const response = await fetch(url, init);
      if (!fromProxy(response)) {
        answered(true);
        return response;
      }
    } catch (error) {
      if (!(error instanceof TypeError)) throw error; // stopped on purpose
    }
    const wait = tries[n];
    if (wait === undefined) {
      answered(false);
      throw new Unreachable();
    }
    await new Promise((done) => setTimeout(done, wait));
  }
}
