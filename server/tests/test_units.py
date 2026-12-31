"""The parts that need no mail server: addresses, rules as Sieve, cleaning HTML, DNS records,
phone profiles and settings."""

from __future__ import annotations

import plistlib
import sqlite3
from datetime import date
from pathlib import Path

import pytest

from studioapps.inbox import addresses, devices, dns, sanitize, sieve
from studioapps.inbox.config import Settings, account
from studioapps.inbox.db import connect, migrate, transaction
from studioapps.inbox.hub import relay_from_hub


@pytest.fixture
def conn(tmp_path: Path) -> sqlite3.Connection:
    settings = Settings(data_dir=tmp_path)
    migrate(settings)
    return connect(settings.database_path)


def _mailbox(conn: sqlite3.Connection, local: str, kind: str = "person") -> None:
    with transaction(conn):
        conn.execute(
            "INSERT INTO mailboxes (id, kind, local_part, created_at, updated_at) VALUES (?, ?, ?, 'x', 'x')",
            (f"mbx_{local}", kind, local),
        )


def test_addresses_follow_the_rule(conn: sqlite3.Connection) -> None:
    assert addresses.suggest(conn, "Zoë O'Brien").local == "zoe"
    assert addresses.suggest(conn, "  Mary-Jane   Watson ").local == "maryjane"
    _mailbox(conn, "sam")
    found = addresses.suggest(conn, "Sam Jones")
    assert (found.local, found.clash) == ("sam.j", "sam@ is someone else's address")
    _mailbox(conn, "sam.j")
    assert addresses.suggest(conn, "Sam Jones").local == "sam.jones"
    _mailbox(conn, "sam.jones")
    assert addresses.suggest(conn, "Sam Jones").local == "sam.jones2"
    _mailbox(conn, "info", "shared")
    assert addresses.suggest(conn, "Info Desk").clash == "info@ is a shared mailbox"
    assert addresses.suggest(conn, "", "pat@old.example").local == "pat"
    assert addresses.taken(conn, "postmaster", "") == "reserved for the mail server"
    assert addresses.problem("bad..dots") and addresses.problem("-x") and not addresses.problem("a.b-c")


def test_rules_become_one_sieve_script() -> None:
    rules = [
        sieve.Rule(field="from", contains="boss@", action="star", stop=False),
        sieve.Rule(field="subject", contains='Say "hi"', action="move", folder="Greetings"),
    ]
    away = sieve.OutOfOffice(
        enabled=True,
        subject="Away",
        message="Back soon.\n.\nBye",
        start=date(2026, 12, 20),
        end=date(2027, 1, 5),
    )
    text = sieve.script(rules, away)
    assert text.index("vacation") < text.index("if address")  # the reply first, so rules can't stop it
    assert 'require ["date", "fileinto", "imap4flags", "mailbox", "relational", "vacation"];' in text
    assert 'header :contains "Subject" "Say \\"hi\\""' in text and 'fileinto :create "Greetings";' in text
    assert "\n..\n" in text  # a line with just "." survives the text: block
    assert 'currentdate :value "ge" "date" "2026-12-20"' in text
    assert sieve.script([], sieve.OutOfOffice()) == ""
    # A folder inside another goes by its path; a label by its keyword (none for a label that's gone).
    inside = sieve.Rule(field="from", contains="bank", action="move", folder=" Inbox / Archive ")
    labelled = sieve.Rule(field="subject", contains="order", action="label", label="lbl_A", stop=False)
    gone = sieve.Rule(field="subject", contains="x", action="label", label="lbl_B")
    text = sieve.script([inside, labelled, gone], sieve.OutOfOffice(), {"lbl_A": "lbl_a"})
    assert 'fileinto :create "Inbox/Archive";' in text and 'addflag "lbl_a";' in text
    assert "lbl_B" not in text and text.count("if ") == 2
    with pytest.raises(ValueError):
        sieve.Rule(contains="two\nlines")


def test_html_is_cleaned() -> None:
    body, held = sanitize.clean(
        '<p style="color:red">Hi<img src="https://t.example/p.gif"><img src="cid:logo">'
        '<a href="javascript:evil()">x</a><iframe src="https://x"></iframe><form><input></form></p>',
        show_remote=False,
        inline=lambda cid: f"/att/{cid}",
    )
    assert held and "t.example" not in body and 'src="/att/logo"' in body
    assert "javascript" not in body and "iframe" not in body and "<form" not in body and "<input" not in body
    assert 'style="color:red"' in body
    assert (
        sanitize.text_to_html("a <b> https://x.example/?a=1&b=2").count(
            'href="https://x.example/?a=1&amp;b=2"'
        )
        == 1
    )
    assert sanitize.html_to_text("<p>One</p><p>Two<br>Three</p>") == "One\nTwo\nThree"


def test_dns_records_wanted(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, mail_host="mail.acme.com.au")
    found = {(r.kind, r.name): r for r in dns.wanted(settings, "acme.com.au", "203.0.113.5")}
    assert found[("MX", "acme.com.au")].value == "mail.acme.com.au"
    assert found[("A", "mail.acme.com.au")].value == "203.0.113.5"
    assert found[("SRV", "_imaps._tcp.acme.com.au")].port == 993
    hosted = Settings(data_dir=tmp_path, mail_host="mail.getstudioapps.com")
    assert ("A", "mail.getstudioapps.com") not in {
        (r.kind, r.name) for r in dns.wanted(hosted, "acme.com.au", "")
    }


def test_mail_hostname(tmp_path: Path) -> None:
    assert Settings(data_dir=tmp_path, base_url="https://inbox.acme.com").mail_hostname == "mail.acme.com"
    assert Settings(data_dir=tmp_path, base_url="https://acme.com").mail_hostname == "mail.acme.com"
    assert Settings(data_dir=tmp_path, mail_host="mx.acme.com").mail_hostname == "mx.acme.com"
    hub = Settings(
        data_dir=tmp_path, hub=True, base_url="https://{account}.getstudioapps.com/inbox", base_path="/inbox"
    )
    with account("acme"):
        assert hub.database_path == tmp_path / "acme" / "inbox" / "inbox.db"
        assert hub.public_url == "https://acme.getstudioapps.com/inbox"
        assert hub.stalwart_dir == tmp_path / "_apps" / "inbox" / "stalwart"  # one for every account


def test_iphone_profile(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, mail_host="mail.acme.com")
    profile = plistlib.loads(devices.mobileconfig(settings, "ann@acme.com", "Ann", "app_secret", "Acme"))
    mail = profile["PayloadContent"][0]
    assert (
        mail["PayloadType"] == "com.apple.mail.managed"
        and mail["IncomingMailServerHostName"] == "mail.acme.com"
    )
    assert (mail["IncomingMailServerPortNumber"], mail["OutgoingMailServerPortNumber"]) == (993, 587)
    assert mail["IncomingPassword"] == "app_secret" and mail["EmailAddress"] == "ann@acme.com"
    xml = devices.thunderbird_autoconfig(settings, "acme.com")
    assert "<hostname>mail.acme.com</hostname><port>993</port>" in xml
    assert "<Server>mail.acme.com</Server><Port>587</Port>" in devices.outlook_autodiscover(
        settings, "ann@acme.com"
    )


def test_relay_from_the_hubs_sending() -> None:
    assert relay_from_hub({"method": "provider", "provider": {"name": "postmark"}}) is None
    assert relay_from_hub({"method": "smtp", "smtp": {"host": "smtp.x.com", "password": ""}}) is None
    relay = relay_from_hub(
        {
            "method": "smtp",
            "smtp": {"host": "smtp.x.com", "port": 2525, "security": "tls", "username": "u", "password": "p"},
        }
    )
    assert relay is not None and (relay.host, relay.port, relay.security, relay.from_hub) == (
        "smtp.x.com",
        2525,
        "tls",
        True,
    )


def test_a_picture_with_nothing_to_show_is_its_description() -> None:
    """Held back, or not in the message: words, never the browser's broken-link icon."""
    body, held = sanitize.clean(
        '<img alt="Acme &lt;b&gt; > Co" src="https://t.example/logo.png"><img src="cid:gone" alt="">'
        '<img src="cid:here" alt="Here"><img src="https://mine.example/p/logo/a.png" alt="Mine">',
        show_remote=False,
        inline=lambda cid: "/att/here" if cid == "here" else None,
        own=lambda url: url if url.startswith("https://mine.example/") else None,
    )
    shown = sanitize.name_missing(body)
    assert held and "t.example" not in shown and shown.count("<img") == 2
    assert '<span class="ib-no-picture">Acme &lt;b&gt; &gt; Co</span>' in shown
    assert 'src="/att/here"' in shown and 'src="https://mine.example/p/logo/a.png"' in shown


def test_link_colours_can_be_read_on_dark() -> None:
    from studioapps.inbox import emaillook

    assert emaillook.on_dark("#c8f31d", "#1c1f26") == "#c8f31d"  # light enough as it is
    assert emaillook.on_dark("#1f3a5f", "#1c1f26") != "#1f3a5f"
    assert emaillook.on_dark("#000000", "#1c1f26") >= "#7f7f7f"


def test_notices_are_in_the_business_look(conn: sqlite3.Connection) -> None:
    from studioapps.settings import SettingsStore

    from studioapps.inbox import email_design, emaillook
    from studioapps.inbox.config import Settings
    from studioapps.inbox.repositories import settings as stored

    def drawn(words: str) -> str:
        b = email_design.brand(conn, Settings(data_dir=Path("unused")))
        return email_design.render_parts("Hi", words, {}, b).html

    with transaction(conn):
        stored.put_group(conn, "business", stored.Business(name="Northbeam"))
    plain = drawn("Your mailbox is 80% full.")
    assert f"border-top:4px solid {emaillook.DEFAULT_ACCENT}" in plain and ">Northbeam</span>" in plain

    store = SettingsStore(conn)
    store.create()
    with transaction(conn):
        store.apply_from_hub(
            {
                "branding": {"accent": "#c2410c", "logo_light": "https://hub.example.com/b/logo.png",
                             "email_footer": "Thanks."},
                "profile": {"business_name": "Northbeam Studio", "address": {"line1": "12 Hay St", "city": "Perth"}},
            },
            version=3,
        )  # fmt: skip
    page = drawn("Your mailbox is 80% full.\n\nEmpty <Deleted>.")
    assert "border-top:4px solid #c2410c" in page
    assert 'src="https://hub.example.com/b/logo.png"' in page
    assert "Thanks.<br>Northbeam Studio<br>12 Hay St<br>Perth" in page
    assert "Empty &lt;Deleted&gt;." in page


def test_the_web_app_page_runs_only_its_own_scripts(tmp_path: Path) -> None:
    """The page's Content Security Policy: scripts only from Inbox's address and the page's own
    inline ones (by hash), so a script slipped in anywhere wouldn't run (My Vault, unlocked, lives in
    the page's memory). Pictures from anywhere over HTTPS (emails'), WebAssembly for My Vault."""
    import base64
    import hashlib
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from studioapps.inbox import web

    site = tmp_path / "dist"
    site.mkdir()
    (site / "index.html").write_text(
        "<!doctype html><html><head><script>var t=1</script>"
        '<script type="module" src="app.js"></script></head><body></body></html>'
    )
    for hub, ancestors in ((False, "'none'"), (True, "'self'")):
        settings = replace(Settings(data_dir=tmp_path / "data"), web_dir=site, hub=hub)
        from fastapi import FastAPI

        app = FastAPI()
        app.state.settings = settings
        app.include_router(web.router)
        page = TestClient(app).get("/mail")
        # A script from before an update isn't answered with the page, which would be kept as a script.
        assert TestClient(app).get("/chunks/pgp-OLD.js").status_code == 404
        policy = dict(p.split(" ", 1) for p in page.headers["content-security-policy"].split("; "))
        from studioapps.inbox import __version__

        assert f'src="app.js?v={__version__}"' in page.text

        inline = ["var t=1", f'window.__BASE__="";window.__VERSION__="{__version__}"'] + (
            ["window.__HUB__=true"] if hub else []
        )
        for script in inline:
            digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
            assert f"'sha256-{digest}'" in policy["script-src"], script
        assert policy["script-src"].startswith("'self' 'wasm-unsafe-eval'")
        assert "'unsafe-inline'" not in policy["script-src"] and "'unsafe-eval'" not in policy["script-src"]
        assert policy["default-src"] == "'self'" and policy["object-src"] == "'none'"
        assert policy["connect-src"] == "'self' blob:" and "https:" in policy["img-src"]
        assert policy["frame-ancestors"] == ancestors
        # Each person's look: Inbox's own copy on its own, the hub's (in its bar) behind StudioHub.
        assert ('<script src="look.js"></script>' in page.text) is not hub
