# Inbox server

The Python package `studioapps.inbox`: the web app's API, StudioHub's calls, the background
worker, and the manager of the Stalwart mail server that runs beside it. See the project's
README for running and testing it.

| Module | What it does |
| --- | --- |
| `server.py`, `stalwart/` | Start, set up and talk to Stalwart (JMAP); its process |
| `mailboxes.py`, `addresses.py` | Mailboxes made, renamed, shared, switched off, forwarded, deleted |
| `mail.py`, `compose.py`, `sanitize.py` | Reading and sending, for the signed-in person |
| `removed.py` | Removed addresses, freed to use again |
| `rules.py`, `sieve.py`, `devices.py` | Rules, forwarding and out-of-office; phones' app passwords and set-up |
| `dns.py`, `notices.py`, `export.py`, `backup.py`, `worker.py` | DNS checks, notices, exports, backups, background work |
| `hub.py` | Behind StudioHub |
| `api/` | The HTTP API at /api/v1 |
