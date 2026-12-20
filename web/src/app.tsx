/**
 * Top level: asks the server whether this install needs setting up and who is signed in, then
 * shows the first-run screen, the sign-in screen, or the app.
 */

import { Ic } from './icons';
import { Button, Field, Notice } from '@studioapps/ui';
import { useCallback, useEffect, useState } from 'preact/hooks';
import { api, onSessionEnded, setCsrfToken, type AuthStatus, type Session } from './api';
import { Shell } from './pages/Shell';
import { BASE, HUB, navigate } from './router';
import { SessionContext } from './session';
import { describe, useAction } from './ui';

type State =
  | { kind: 'loading' }
  | { kind: 'error'; message: string }
  | { kind: 'setup' }
  | { kind: 'login' }
  | { kind: 'app'; session: Session };

export function App() {
  const [state, setState] = useState<State>({ kind: 'loading' });
  const signedIn = useCallback((session: Session) => {
    // Signing in to Passwords' vault asked for Inbox's sign-in first: back to it (only there).
    const then = new URLSearchParams(location.search).get('then') ?? '';
    if (then.startsWith(`${BASE}/api/v1/passwords/sso/authorize?`)) {
      location.replace(then);
      return;
    }
    setCsrfToken(session.csrf_token);
    setState({ kind: 'app', session });
  }, []);
  const signedOut = useCallback(() => {
    setCsrfToken(null);
    setState({ kind: 'login' });
  }, []);

  useEffect(() => {
    onSessionEnded(signedOut);
    api<AuthStatus>('/auth/status')
      .then((status) => {
        if (status.hub && !status.user) setState({ kind: 'error', message: 'Open Inbox from StudioHub.' });
        else if (status.setup_required) setState({ kind: 'setup' });
        else if (status.user) signedIn(status.user);
        else setState({ kind: 'login' });
      })
      .catch((error: unknown) => setState({ kind: 'error', message: describe(error) }));
  }, [signedIn, signedOut]);

  switch (state.kind) {
    case 'loading':
      return null;
    case 'error':
      return <main class="auth"><Notice tone="error">{state.message}</Notice></main>;
    case 'setup':
      return <FirstRun onDone={(s) => { navigate('/settings/domain', { replace: true }); signedIn(s); }} />;
    case 'login':
      return <SignIn onDone={signedIn} />;
    case 'app': {
      const signOut = async () => {
        if (HUB) {
          location.href = '/';
          return;
        }
        await api('/auth/logout', 'POST').catch(() => undefined);
        signedOut();
      };
      const refresh = async () => signedIn(await api<Session>('/auth/me'));
      return (
        <SessionContext.Provider value={{ session: state.session, signOut, updateUser: signedIn, refresh }}>
          <Shell />
        </SessionContext.Provider>
      );
    }
  }
}

function SignIn({ onDone }: { onDone: (s: Session) => void }) {
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, error, run] = useAction();
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => onDone(await api<Session>('/auth/login', 'POST', { email, password })));
      }}>
        <h1><Ic name="mail" /> <span class="brand__accent">Inbox</span></h1>
        <Field label="Email" type="email" value={email} onValue={setEmail} autoComplete="username" required />
        <Field label="Password" type="password" value={password} onValue={setPassword} autoComplete="current-password" required />
        {error && <Notice tone="error">{error}</Notice>}
        <Button variant="primary" type="submit" busy={busy}>Sign in</Button>
        <p class="hint">Forgotten your password? Ask an owner of Inbox to set a new one.</p>
      </form>
    </main>
  );
}

function FirstRun({ onDone }: { onDone: (s: Session) => void }) {
  const [name, setName] = useState('');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, error, run] = useAction();
  return (
    <main class="auth">
      <form class="card auth__card" onSubmit={(e) => {
        e.preventDefault();
        void run(async () => onDone(await api<Session>('/auth/setup', 'POST', { name, email, password })));
      }}>
        <h1>Welcome to <span class="brand__accent">Inbox</span></h1>
        <p class="muted">Email for everyone in your business, on your own server. First, you: you'll be the owner.</p>
        <Field label="Your name" value={name} onValue={setName} autoComplete="name" required />
        <Field label="Your email" type="email" value={email} onValue={setEmail} autoComplete="email" required
               hint="To sign in with. Any address you have now; your new one comes next." />
        <Field label="Choose a password" type="password" value={password} onValue={setPassword} autoComplete="new-password" required
               hint="At least 10 characters." />
        {error && <Notice tone="error">{error}</Notice>}
        <Button variant="primary" type="submit" busy={busy}>Create my account</Button>
      </form>
    </main>
  );
}
