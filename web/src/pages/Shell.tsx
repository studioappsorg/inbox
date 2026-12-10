/** The signed-in layout: the app bar across the top, then the current screen, with what to do
 * next (or your folders) on the left and how to do it on the right. */

import { Brand, PanelButtons, Toolbar, Workspace, settingsItem, useTheme, type PanelContent, type ToolbarItem } from '@studioapps/ui';
import type { ComponentChildren } from 'preact';
import { useEffect, useRef } from 'preact/hooks';
import { helpFor } from '../help';
import { HUB, Link, match, navigate, usePath } from '../router';
import { useSession } from '../session';
import { MailScreen } from './Mail';
import { MySettings } from './MySettings';
import { SettingsScreen } from './Settings';

export function Shell() {
  const raw = usePath();
  const { session } = useSession();
  useEffect(() => {
    if (raw === '/') navigate(session.mailbox ? '/mail' : session.user.role === 'owner' ? '/settings/domain' : '/mail', { replace: true });
  }, [raw]);
  const path = raw === '/' ? '/mail' : raw;
  const query = location.search;

  if (path === '/mail' || match('/mail/:box', path)) {
    return <MailScreen box={match('/mail/:box', path)?.box ?? null} />;
  }
  if (path.startsWith('/settings')) {
    return <SettingsScreen path={path} address={path + query} />;
  }
  if (path.startsWith('/me')) {
    return <Screen path={path}><MySettings address={path + query} /></Screen>;
  }
  return <Screen path={path}><div class="empty"><h2>Not found</h2><p><Link href="/mail">Go to your mail</Link></p></div></Screen>;
}

export function AppBar() {
  const path = usePath();
  const { session, signOut } = useSession();
  const [theme, setTheme] = useTheme();
  const owner = session.user.role === 'owner';
  const items: ToolbarItem[] = [
    { href: '/mail', label: 'Mail' },
    { href: '/me/signature', label: 'My settings', also: ['/me'] },
    settingsItem('/settings/domain', owner, null, 'Settings'),
  ];
  return (
    <Toolbar
      brand={<Brand name="Inbox" accent="✉" href="/mail" />}
      items={items}
      path={path}
      end={
        <>
          <PanelButtons />
          {!HUB && <span class="app-bar__who">{session.user.name || session.user.email}</span>}
          <button type="button" class="app-bar__link app-bar__button" onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
                  aria-label={theme === 'dark' ? 'Switch to light mode' : 'Switch to dark mode'}>
            {theme === 'dark' ? '☀' : '☾'}
          </button>
          {!HUB && <button type="button" class="app-bar__link app-bar__button" onClick={() => void signOut()}>Sign out</button>}
        </>
      }
    />
  );
}

/** One screen. `left` replaces the usual "what to do next". */
export function Screen({ path, left, children }: { path: string; left?: PanelContent; children: ComponentChildren }) {
  const main = useRef<HTMLElement>(null);
  useEffect(() => main.current?.scrollTo(0, 0), [path]);
  return (
    <div class="shell shell--app">
      <AppBar />
      <Workspace left={left ?? { title: 'What to do next', body: <NextSteps /> }} right={helpFor(path)}>
        <main class="content" ref={main}><div class="content__page">{children}</div></main>
      </Workspace>
    </div>
  );
}

function NextSteps() {
  const { session } = useSession();
  const owner = session.user.role === 'owner';
  return (
    <ul class="next-list">
      {!session.mailbox && owner && (
        <li class="next next--now"><Link href="/settings/domain" class="next__link"><strong>Choose your email domain</strong><span>Then your mailbox is made</span></Link></li>
      )}
      {session.mailbox && <li class="next"><Link href="/mail" class="next__link"><strong>Read your mail</strong><span>{session.mailbox.address}</span></Link></li>}
      {session.mailbox && <li class="next"><Link href="/me/phones" class="next__link"><strong>Add your phone</strong><span>Mail on your phone too</span></Link></li>}
      {owner && <li class="next"><Link href="/settings/mailboxes" class="next__link"><strong>Mailboxes</strong><span>Everyone's, and shared ones</span></Link></li>}
    </ul>
  );
}
