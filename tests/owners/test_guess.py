from __future__ import annotations

from pathlib import Path

from helpers import PR_SENDER_EMAIL_ADDRESS
from helpers import PR_SMTP_ADDRESS
from helpers import PR_TRANSPORT_MESSAGE_HEADERS
from helpers import bag
from helpers import guess_one
from helpers import mail_to
from helpers import make_email
from helpers import received_for
from helpers import text_value
from helpers import write_mbox
from maildepot import Mailbox
from maildepot._outlook.email import MapiMessage
from maildepot._outlook.properties import PR_ADDRTYPE
from maildepot._outlook.properties import PR_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_RECEIVED_BY_ADDRTYPE
from maildepot._outlook.properties import PR_RECEIVED_BY_EMAIL_ADDRESS
from maildepot._outlook.properties import PR_RECEIVED_BY_SMTP_ADDRESS
from maildepot._outlook.properties import PR_SENDER_ADDRTYPE
from maildepot._owners.addresses import recipient_addresses
from maildepot._owners.addresses import sender_address
from maildepot._owners.decision import BASIS_RECEIVED
from maildepot._owners.decision import BASIS_SENT
from maildepot._owners.decision import BASIS_STORE
from maildepot._owners.decision import AddressGuess
from maildepot._owners.evidence import AddressTally
from maildepot._owners.guess import guess_addresses
from maildepot._owners.naming import merge_alias_accounts
from maildepot._owners.naming import name_accounts_by_address
from maildepot._owners.naming import write_account_map
from maildepot._scan.find import find_sources
from maildepot._scan.mailbox import AccountMap
from maildepot._scan.mailbox import MailboxKind


def test_guess_addresses_uses_the_sent_folder(tmp_path: Path) -> None:
    sent = [
        make_email("s1", extra="X-Note: 1").replace(
            b"From: Ali Veli <ali@acme.com>", b"From: Ali <Ali@Acme.com>"
        ),
        make_email("s2"),
        make_email("s3").replace(b"ali@acme.com", b"other@acme.com"),
    ]
    write_mbox(tmp_path / "laptop" / "Sent Items", sent)
    write_mbox(tmp_path / "laptop" / "Inbox", [make_email("i1")])
    write_mbox(tmp_path / "desktop" / "Inbox", [make_email("i2")])
    sources = find_sources([tmp_path])

    guesses = guess_addresses(sources)

    by_name = {}
    for location, guess in guesses.items():
        by_name[location[len(tmp_path.as_posix()) + 1 :]] = guess
    # desktop has no sent mail, so its inbox recipient is used.
    assert by_name == {
        "laptop/Sent Items": AddressGuess("ali@acme.com", BASIS_SENT),
        "laptop/Inbox": AddressGuess("ali@acme.com", BASIS_SENT),
        "desktop/Inbox": AddressGuess("ayse@acme.com", BASIS_RECEIVED),
    }


def test_guess_addresses_falls_back_to_received_mail(tmp_path: Path) -> None:
    received = [
        make_email("i1", extra="Delivered-To: Mehmet@Acme.com"),
        make_email("i2", extra="Delivered-To: mehmet@acme.com"),
        make_email("i3").replace(b"To: Ayse <ayse@acme.com>", b"To: list@acme.com"),
    ]
    write_mbox(tmp_path / "old" / "Inbox", received)

    guesses = guess_addresses(find_sources([tmp_path]))

    assert list(guesses.values()) == [AddressGuess("mehmet@acme.com", BASIS_RECEIVED)]


def test_guess_addresses_ignores_deleted_items_and_junk(tmp_path: Path) -> None:
    # Many messages from others, in folders that say nothing about the owner.
    noise = []
    for number in range(20):
        noise.append(mail_to(number, sender="stranger@spam.example", to="x@y.org"))
    write_mbox(tmp_path / "box" / "Удаленные", noise)
    write_mbox(tmp_path / "box" / "Gelöschte Elemente", noise)
    write_mbox(tmp_path / "box" / "Junk E-mail", noise)
    write_mbox(
        tmp_path / "box" / "Posteingang",
        [mail_to(100, headers=("Delivered-To: me@example.net",))],
    )

    assert guess_one(tmp_path) == AddressGuess("me@example.net", BASIS_RECEIVED)


def test_guess_addresses_uses_received_for_and_ignores_lists(tmp_path: Path) -> None:
    messages = []
    for number in range(10):
        # Mailing list mail names the list in To; only the envelope counts.
        messages.append(
            mail_to(
                number,
                headers=("List-Id: <news.lists.example.org>",),
            )
        )
    for number in range(10, 13):
        messages.append(
            mail_to(number, headers=(received_for("Owner+tag@Example.NET"),))
        )
    write_mbox(tmp_path / "box" / "Gelen Kutusu", messages)

    assert guess_one(tmp_path) == AddressGuess("owner@example.net", BASIS_RECEIVED)


def test_guess_addresses_keeps_other_addresses_as_aliases(tmp_path: Path) -> None:
    inbox = []
    for number in range(5):
        inbox.append(mail_to(number, headers=("Delivered-To: me@corp.example",)))
    for number in range(5, 13):
        # Collected from Gmail: delivered there, forwarded from an old address.
        inbox.append(
            mail_to(
                number,
                headers=(
                    "Delivered-To: me@gmail.com",
                    "Delivered-To: me@old.example",
                ),
            )
        )
    sent = []
    for number in range(20, 23):
        sent.append(mail_to(number, sender="Me <me@corp.example>", to="a@b.org"))
    write_mbox(tmp_path / "box" / "Inbox", inbox)
    write_mbox(tmp_path / "box" / "Sent", sent)

    guess = guess_one(tmp_path)

    assert guess.address == "me@corp.example"
    assert guess.basis == BASIS_SENT
    assert guess.aliases == ("me@gmail.com", "me@old.example")


def test_guess_addresses_reads_unknown_folder_names(tmp_path: Path) -> None:
    # A folder name in no known language: undelivered mail there was written
    # by the owner, delivered mail was received.
    written = []
    for number in range(3):
        written.append(mail_to(number, sender="owner@example.pl", to="a@b.org"))
    write_mbox(tmp_path / "box" / "Elementy wysłane", written)
    write_mbox(
        tmp_path / "box" / "Skrzynka odbiorcza",
        [mail_to(9, to="owner@example.pl", headers=(received_for("x@lists.org"),))],
    )

    guess = guess_one(tmp_path)

    assert guess.address == "owner@example.pl"
    assert guess.basis == BASIS_SENT


def test_guess_addresses_follows_gmail_labels(tmp_path: Path) -> None:
    messages = [
        mail_to(1, sender="me@gmail.com", headers=("X-Gmail-Labels: Sent",)),
        mail_to(
            2,
            sender="spammer@x.org",
            to="you@x.org",
            headers=("X-Gmail-Labels: Spam,Category Promotions",),
        ),
        mail_to(
            3,
            headers=(
                "X-Gmail-Labels: Inbox,Important",
                "Delivered-To: me@gmail.com",
            ),
        ),
    ]
    write_mbox(
        tmp_path / "Takeout" / "All mail Including Spam and Trash.mbox", messages
    )

    guess = guess_one(tmp_path)

    assert guess.address == "me@gmail.com"
    assert guess.basis == BASIS_SENT


def test_address_tally_skips_robots_and_large_recipient_lists() -> None:
    tally = AddressTally()
    tally.add("a", mail_to(1, to="noreply@shop.example"), folder=("Inbox",))
    tally.add(
        "a", mail_to(2, to="x@a.org, y@a.org, z@a.org, w@a.org"), folder=("Inbox",)
    )

    assert tally.guesses() == {}
    assert sender_address(b"From: MAILER-DAEMON@mx.example.org\n\nx") is None


def test_address_tally_caps_each_folder() -> None:
    tally = AddressTally(sample=10, folder_sample=3)
    counted = 0
    for number in range(5):
        if tally.add("a", mail_to(number), folder=("Archive 2019",)):
            counted += 1
    for number in range(20):
        tally.add("a", mail_to(number), folder=(f"Folder {number}",))

    assert counted == 3
    assert tally.count("a") == 10
    assert not tally.wants("a", ("Other",))


def test_address_tally_reads_outlook_delivery_properties() -> None:
    exchange = "/O=CORP/OU=EXCHANGE ADMINISTRATIVE GROUP/CN=RECIPIENTS/CN=ME"
    tally = AddressTally()
    # Received over Exchange: no internet headers, but Outlook's received-by.
    for number in range(3):
        received = MapiMessage(
            properties=bag(
                {
                    PR_RECEIVED_BY_ADDRTYPE: text_value("EX"),
                    PR_RECEIVED_BY_EMAIL_ADDRESS: text_value(exchange),
                }
            )
        )
        tally.add("pst", mail_to(number, to="team@corp.example"), message=received)
    # Sent mail names the Exchange address and its internet address.
    sent = MapiMessage(
        properties=bag(
            {
                PR_SENDER_ADDRTYPE: text_value("EX"),
                PR_SENDER_EMAIL_ADDRESS: text_value(exchange),
                PR_TRANSPORT_MESSAGE_HEADERS: text_value(""),
            }
        ),
        recipients=[
            bag(
                {
                    PR_ADDRTYPE: text_value("EX"),
                    PR_EMAIL_ADDRESS: text_value(exchange),
                    PR_SMTP_ADDRESS: text_value("Me@Corp.example"),
                }
            )
        ],
    )
    tally.add("pst", b"Subject: note to self\n", message=sent)
    gmail = MapiMessage(
        properties=bag({PR_RECEIVED_BY_SMTP_ADDRESS: text_value("me@gmail.com")})
    )
    for number in range(10, 12):
        tally.add("pst", mail_to(number), message=gmail)

    guess = tally.guesses()["pst"]

    assert guess == AddressGuess("me@corp.example", BASIS_RECEIVED, ("me@gmail.com",))


def test_address_tally_trusts_the_data_file_name() -> None:
    tally = AddressTally()
    tally.add_store_name("pst", "Outlook Data File")
    assert tally.guesses() == {}

    tally.add_store_name("pst", "Boss@Corp.example")
    for number in range(20):
        tally.add("pst", mail_to(number, headers=("Delivered-To: me@gmail.com",)))
    tally.add("pst", mail_to(30, headers=("Delivered-To: boss@corp.example",)))

    guess = tally.guesses()["pst"]

    assert guess.address == "boss@corp.example"
    assert guess.basis == BASIS_STORE
    assert guess.aliases == ("me@gmail.com",)


def test_recipient_addresses_prefer_delivery_headers() -> None:
    plain = make_email("1").replace(
        b"To: Ayse <ayse@acme.com>", b"To: a@x.com, b@x.com"
    )
    delivered = make_email("2", extra="X-Original-To: me@x.com")

    assert recipient_addresses(plain) == ["a@x.com", "b@x.com"]
    assert recipient_addresses(delivered) == ["me@x.com"]
    assert recipient_addresses(b"Subject: none\n\nbody\n") == []


def test_name_accounts_by_address_joins_differently_named_mailboxes(
    tmp_path: Path,
) -> None:
    write_mbox(tmp_path / "old laptop" / "Sent", [make_email("s1")])
    write_mbox(tmp_path / "backup" / "Sent", [make_email("s2")])
    write_mbox(tmp_path / "work" / "Sent", [make_email("s3")])
    write_mbox(tmp_path / "nothing" / "Drafts", [make_email("d1")])
    mapping = AccountMap({"*/work/*": "Work"})
    sources = find_sources([tmp_path], account_map=mapping)

    named = name_accounts_by_address(sources, guess_addresses(sources))

    accounts = {}
    for source in named:
        accounts[Path(source.path).parent.name] = (source.account, source.named)
    assert accounts == {
        "old laptop": ("ali@acme.com", True),
        "backup": ("ali@acme.com", True),
        "work": ("Work", True),  # named by the account map
        "nothing": ("nothing", False),  # no sent or received mail
    }


def test_written_account_map_keeps_accounts(tmp_path: Path) -> None:
    write_mbox(tmp_path / "src" / "laptop" / "Sent", [make_email("s1")])
    write_mbox(tmp_path / "src" / "laptop" / "Inbox", [make_email("i1")])
    sources = find_sources([tmp_path / "src"])
    named = name_accounts_by_address(sources, guess_addresses(sources))
    map_path = tmp_path / "accounts.json"

    count = write_account_map(map_path, named)
    reloaded = find_sources(
        [tmp_path / "src"], account_map=AccountMap.from_file(map_path)
    )

    assert count == 2
    for source in reloaded:
        assert source.account == "ali@acme.com"
        assert source.named


def _source(location: str, account: str) -> Mailbox:
    return Mailbox(MailboxKind.MBOX, location, None, 1, account, named=True)


def test_merge_alias_accounts_joins_chains_of_aliases() -> None:
    sources = [
        _source("/a", "ali@acme.com"),
        _source("/b", "ali@acme.com"),
        _source("/c", "ali@home.org"),
        _source("/d", "ali@old.net"),
        _source("/e", "ayse@acme.com"),
    ]
    guesses = {
        "/a": AddressGuess("ali@acme.com", BASIS_SENT, ("ali@home.org",)),
        "/c": AddressGuess("ali@home.org", BASIS_SENT, ("ali@old.net",)),
    }

    merged = merge_alias_accounts(sources, guesses)

    accounts = [source.account for source in merged]
    assert accounts == ["ali@acme.com"] * 4 + ["ayse@acme.com"]


_NO_EVIDENCE = mail_to(9, headers=("List-Id: <news.example.org>",))


def _guessed(root: Path) -> dict[str, str]:
    """Return the address guessed for each file, by its path below `root`."""
    found: dict[str, str] = {}
    for location, guess in guess_addresses(find_sources([root])).items():
        found[Path(location).relative_to(root.resolve()).as_posix()] = guess.address
    return found


def _received(address: str, *headers: str) -> list[bytes]:
    return [mail_to(1, to=address, headers=(f"Delivered-To: {address}", *headers))]


def test_two_people_with_equal_directory_names_stay_apart(tmp_path: Path) -> None:
    write_mbox(tmp_path / "1" / "Mail" / "Inbox.mbox", _received("emma@example.com"))
    write_mbox(tmp_path / "2" / "Mail" / "Inbox.mbox", _received("tom@example.com"))
    # Nobody knows whose this is, as the two do not agree.
    write_mbox(tmp_path / "3" / "Mail" / "Inbox.mbox", [_NO_EVIDENCE])

    assert _guessed(tmp_path) == {
        "1/Mail/Inbox.mbox": "emma@example.com",
        "2/Mail/Inbox.mbox": "tom@example.com",
    }


def test_gmail_files_in_one_directory_stay_apart(tmp_path: Path) -> None:
    label = "X-Gmail-Labels: Inbox"
    write_mbox(tmp_path / "Mail" / "a.mbox", _received("emma@example.com", label))
    write_mbox(tmp_path / "Mail" / "b.mbox", _received("tom@example.com", label))

    assert _guessed(tmp_path) == {
        "Mail/a.mbox": "emma@example.com",
        "Mail/b.mbox": "tom@example.com",
    }


def test_a_file_without_evidence_follows_its_account(tmp_path: Path) -> None:
    write_mbox(tmp_path / "2019" / "emma" / "Inbox", _received("emma@example.com"))
    write_mbox(tmp_path / "2020" / "emma" / "Drafts", [_NO_EVIDENCE])

    assert set(_guessed(tmp_path)) == {"2019/emma/Inbox", "2020/emma/Drafts"}


def test_a_gmail_file_beside_a_large_account_stays_apart(tmp_path: Path) -> None:
    write_mbox(tmp_path / "Mail" / "a.mbox", _received("emma@example.com") * 3)
    label = "X-Gmail-Labels: Inbox"
    write_mbox(tmp_path / "Mail" / "b.mbox", _received("tom@example.com", label))

    guesses = guess_addresses(find_sources([tmp_path]), sample=2)

    addresses = [guess.address for guess in guesses.values()]
    assert sorted(addresses) == ["emma@example.com", "tom@example.com"]
