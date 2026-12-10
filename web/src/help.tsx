/**
 * The right-hand "How to" panel: for each screen, a few numbered steps with the exact words on
 * the buttons, and some good-to-knows.
 */

import type { PanelContent } from '@studioapps/ui';

interface Help { title?: string; steps?: string[]; good?: string[] }

const HELP: Array<[RegExp, Help]> = [
  [/^\/mail/, {
    title: 'Reading and writing',
    steps: [
      'Choose a folder on the left. New mail is in Inbox.',
      'Click a message to read it. It opens over the list, so you never lose your place.',
      'Press Reply, Reply all or Forward, write, then press Send.',
      'To write something new, press New message.',
    ],
    good: [
      'Tick messages to move, star, label or delete several at once.',
      'To put a folder inside another (Inbox, then Archive), press + New folder and choose it under Inside. Press ⋯ beside a folder to rename or move it.',
      'Labels go on messages wherever they\'re filed, as many as you like. Press + New label, then use Label… on ticked messages, or + Label in an open message.',
      'Click a label on the left to see all its mail, or choose it beside Search to look for words in it.',
      'Wrongly in Junk? Open it and press Not junk. The filter learns.',
      'Pictures from other websites are held back until you press Show pictures: they tell senders you opened it.',
      'Search looks in every folder unless you pick one.',
      'To put a picture in a message, press Picture, or paste or drop it in. Click it to change its size or link it.',
    ],
  }],
  [/^\/me\/signature/, {
    steps: ['Type your signature.', 'Add your logo with Picture, then click it to make it smaller or link it to your website.', 'Select words and press Link to link them.', 'Press Save.'],
    good: ['It goes under new messages and replies. You can change it in each message.', 'Pictures go inside each message, so they show even when the reader holds back pictures from the web.'],
  }],
  [/^\/me\/away/, {
    steps: ['Tick Send an automatic reply.', 'Write your message.', 'Choose the first and last day, or leave them empty.', 'Press Save.'],
    good: ['Each sender gets the reply once a day at most.', 'It stops by itself after the last day.'],
  }],
  [/^\/me\/rules/, {
    steps: ['Press Add a rule.', 'Choose what to look at (who it\'s from, who it\'s to, or the subject) and the words to look for.', 'Choose what happens: move it to a folder, label it, mark it read, star it or delete it.', 'Press Save.'],
    good: ['Rules work as mail arrives, on your phone too.', 'Any folder can be chosen, including ones inside others, such as Inbox › Archive.', 'Choose A new folder… to type a name: it\'s made when mail first goes there.'],
  }],
  [/^\/me\/phones/, {
    steps: ['Press Add a phone, and give it a name.', 'iPhone: scan the code with the camera, tap Add to iPhone, then install the profile in Settings.', 'Android and others: scan the code and copy the settings into your mail app.'],
    good: ['Each phone has its own password. Remove a lost phone here and only that one stops.', 'Your Inbox password never goes on a phone.'],
  }],
  [/^\/settings\/domain/, {
    title: 'Getting started',
    steps: ['Type your domain: what comes after the @, like yourbakery.com.au.', 'Press Save. Your mailbox is made straight away.', 'Then set up sending, and the DNS records.'],
    good: ['Choose carefully: once mailboxes use it, it can\'t change.'],
  }],
  [/^\/settings\/sending/, {
    steps: ['In your sending provider (Postmark, Mailgun, SMTP2GO, AuthSMTP…), find its SMTP settings.', 'Copy the server, port, username and password here.', 'Press Save.'],
    good: ['All mail leaves through your provider, so it arrives and isn\'t marked as spam.', 'Your provider also asks you to add its SPF and DKIM records to your DNS. Do those too.'],
  }],
  [/^\/settings\/mailboxes/, {
    steps: ['Click a mailbox to change its address, size or aliases.', 'Press Shared mailbox to make one like info@, then choose who reads it.'],
    good: ['A new address keeps the old one working, so nothing is lost.', 'Someone who leaves: their mail is forwarded for 90 days, then deleted. Press Export first to keep a copy.'],
  }],
  [/^\/settings\/people/, {
    steps: ['Press Add a person.', 'Check their address (first name @ your domain), and give them a starting password.', 'Press Add. Their mailbox is ready at once.'],
    good: ['When someone leaves, press Remove and choose who gets their mail.'],
  }],
  [/^\/settings\/server/, {
    steps: ['Open the mail ports in your server provider\'s firewall.', 'Once the DNS records have ticks, press Get certificate, so phones trust the mail server.'],
    good: ['If it says Not answering, restart Inbox on the server: inbox restart.'],
  }],
  [/^\/settings\/dns/, {
    steps: ['Add each record shown at your domain\'s DNS provider.', 'Press Check again until every row has a tick.', 'Then, on the Server tab, press Get certificate.'],
    good: ['With a Cloudflare token, Inbox adds the records for you.', 'Changes can take a few minutes to show.'],
  }],
  [/^\/settings\/activity/, { good: ['Mailboxes made, renamed, switched off and deleted, newest first.'] }],
];

export function helpFor(path: string): PanelContent {
  const found = HELP.find(([pattern]) => pattern.test(path))?.[1];
  return {
    title: 'How to',
    body: found ? (
      <div class="howto">
        {found.title && <h3 class="side-title">{found.title}</h3>}
        {found.steps && (
          <ol class="howto__steps">
            {found.steps.map((s, n) => <li key={n}><span class="howto__n" aria-hidden="true">{n + 1}</span><span>{s}</span></li>)}
          </ol>
        )}
        {found.good && (
          <>
            <h3 class="side-title">Good to know</h3>
            <ul class="howto__good">{found.good.map((g, n) => <li key={n}>{g}</li>)}</ul>
          </>
        )}
      </div>
    ) : <p class="muted">Nothing special here.</p>,
  };
}
