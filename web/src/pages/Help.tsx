/** The left panel in My settings: what the tab that's open is for, and why you'd use it, in plain
 * words. It changes with the tabs. */

import type { ComponentChildren } from 'preact';

interface Topic { title: string; body: ComponentChildren }

const TOPICS: Record<string, Topic> = {
  signature: {
    title: 'Signature',
    body: (
      <>
        <p>A signature is what appears at the end of every email you write: usually your name, your job, a phone number and perhaps a logo.</p>
        <h3>Why have one?</h3>
        <p>People can see who you are and how to reach you, without you typing it each time.</p>
        <h3>More than one address?</h3>
        <p>Your usual signature goes on everything. If you also send from another address, such as sales@, choose it in the list
          and give it a signature of its own, or none.</p>
        <p>When you write an email, changing the From address changes the signature too.</p>
      </>
    ),
  },
  addresses: {
    title: 'Addresses',
    body: (
      <>
        <p>These are all the email addresses that arrive in your mailbox. You read them all in one place, and can send from any of them.</p>
        <h3>Why add another?</h3>
        <p>To give out a different address for a different purpose, like orders@ on your website, without having a second mailbox to check.</p>
        <h3>Your own domain</h3>
        <p>A domain is the part after the @. If you add one, it needs a few DNS records before mail can reach it. Inbox shows
          you exactly what to add, and where you bought the domain can help you add them.</p>
      </>
    ),
  },
  names: {
    title: 'Names',
    body: (
      <>
        <p>When your email lands in someone's inbox, they see a name beside your address. This is where you choose that name.</p>
        <h3>Why change it?</h3>
        <p>“Jane from Acme Bakery” is easier to recognise and trust than an address on its own.</p>
        <p>Each address can have a different name. For sales@ you might use the business's name rather than your own.</p>
      </>
    ),
  },
  away: {
    title: 'Out of office',
    body: (
      <>
        <p>An automatic reply to people who email you while you're away.</p>
        <h3>Why use it?</h3>
        <p>People know not to expect an answer yet, and who to ask if it can't wait.</p>
        <h3>What to write</h3>
        <p>When you'll be back, and someone else's address for anything urgent.</p>
        <p>Set the first and last day and it starts and stops by itself. Your mail still arrives as usual, ready for when you're back.</p>
      </>
    ),
  },
  rules: {
    title: 'Rules & forwarding',
    body: (
      <>
        <p>Rules sort your mail for you as it arrives.</p>
        <h3>An example</h3>
        <p>When the subject has <em>invoice</em>, move it to the folder <em>Accounts</em>. From then on, every invoice goes there by itself.</p>
        <h3>Why use them?</h3>
        <p>Your Inbox keeps only what needs you. Rules work on the server, so your phone is sorted too, even when Inbox is closed.</p>
        <h3>Good to know</h3>
        <p>Rules run from the top down. “Stop here” means the rules below it are skipped for that email. They apply to new mail,
          not to mail you already have.</p>
        <h3>Forwarding</h3>
        <p>Forwarding sends a copy of your mail to another address, like your Gmail or your bookkeeper's. Forward everything
          at the top, or add a rule that forwards only what you choose.</p>
        <p>A forwarded email shows who wrote it, and pressing Reply answers them. It comes from your address here, because other mail
          providers turn away mail that claims to be from someone else. Junk isn't forwarded.</p>
        <p>If you've encrypted your email, the copies you forward aren't encrypted.</p>
      </>
    ),
  },
  calendar: {
    title: 'Calendar',
    body: (
      <>
        <p>How your calendar looks, and when it reminds you.</p>
        <h3>Working day</h3>
        <p>The hours you choose fill the screen, so you see your whole day at once. Other hours are still there, shaded.</p>
        <h3>Reminders</h3>
        <p>Every new event starts with this reminder. You can change it on any event. Reminders come by email, so you get them on your phone as well.</p>
      </>
    ),
  },
  notifications: {
    title: 'Notifications',
    body: (
      <>
        <p>A short message on your phone or computer when an email arrives or something in your calendar is about to start, even when Inbox is closed.</p>
        <h3>Why turn them on?</h3>
        <p>So you don't have to keep checking. Tap one and that email opens.</p>
        <h3>One device at a time</h3>
        <p>Each phone and computer is turned on by itself, so you could have them on your phone but not at work.</p>
        <h3>What tells you, and what doesn't</h3>
        <p>New email in your Inbox does. Junk doesn't, and nor does mail your rules put in another folder.</p>
        <h3>Worried who's looking?</h3>
        <p>Choose <em>Only that there's something new</em>, and your screen won't show who wrote or what about.</p>
        <h3>Hearing twice?</h3>
        <p>If your phone's own mail or calendar app is set up too, it has its own notifications. Turn one of them off.</p>
      </>
    ),
  },
  phones: {
    title: 'Phones & apps',
    body: (
      <>
        <p>Read your mail on your phone, or in an app like Apple Mail, Outlook or Thunderbird.</p>
        <h3>The easy way</h3>
        <p>Press <strong>Add a phone</strong> and point your phone's camera at the code. An iPhone sets itself up.</p>
        <h3>Why does each one have its own password?</h3>
        <p>So your real password never leaves Inbox. If you lose a phone, remove it here: it stops getting your mail straight
          away, and everything else carries on.</p>
        <h3>Or no mail app at all</h3>
        <p>You can put Inbox itself on your phone, like any other app. Nothing to set up: you just sign in.</p>
      </>
    ),
  },
  privacy: {
    title: 'Encrypting your email',
    body: (
      <>
        <h3>What is it?</h3>
        <p>Think of a normal email as a postcard: whoever handles it could read it. Encryption puts your mail in a safe, and only you know the combination.</p>
        <h3>Isn't my mail safe already?</h3>
        <p>Yes, from outsiders: you need your password to get in. But people who look after the server could, if they had to,
          open what's stored on it. With this on, they can't.</p>
        <h3>Should I turn it on?</h3>
        <p>It's worth it if you get things that must stay private: health, legal, money or staff matters. If you don't,
          it's fine to leave it off.</p>
        <h3>What do I need to do?</h3>
        <p>Choose a passphrase: a few words together that you'll remember. Then save the recovery file somewhere safe,
          like a USB stick or with your important papers.</p>
        <h3>The one risk</h3>
        <p><strong>Lose both the passphrase and the recovery file, and your encrypted mail is gone for good.</strong> Nobody can
          reset it, not even the owner. That's what makes it private.</p>
        <h3>What it doesn't do</h3>
        <p>It protects mail stored here. The person who sent an email still has their own copy, and emails you send
          arrive as normal emails.</p>
      </>
    ),
  },
  account: {
    title: 'Account',
    body: (
      <>
        <p>How you sign in to Inbox, and how you get back in if something goes wrong.</p>
        <h3>Two-step sign-in</h3>
        <p>After your password, you also confirm with your phone. If someone guesses or steals your password, they still can't get in. It's the best single thing you can do to protect your mail.</p>
        <h3>What's a passkey?</h3>
        <p>Signing in with your fingerprint, face or the device's PIN. There's no code to type.</p>
        <h3>Recovery codes</h3>
        <p>For when you've lost your phone. Print them or write them down, and keep them away from your computer.</p>
        <h3>Recovery address</h3>
        <p>An email address somewhere else, where Inbox can send a link if you forget your password. Without one, only an owner can help.</p>
      </>
    ),
  },
};

export function SettingsHelp({ path }: { path: string }) {
  const topic = TOPICS[path.split('/')[2] ?? ''] ?? TOPICS.signature!;
  return <div class="help" aria-live="polite"><h2>{topic.title}</h2>{topic.body}</div>;
}
