"""Decide which emails online are safe in the mail home, and which must stay."""

from __future__ import annotations

from collections.abc import Collection
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import replace
from pathlib import Path

from maildepot._common.matching import matches_any
from maildepot._exceptions import ConfigError
from maildepot._exceptions import MaildepotError
from maildepot._free_space.copies import HomeCopy
from maildepot._free_space.copies import read_copies
from maildepot._free_space.report import FreeSpaceReport
from maildepot._free_space.report import HomeFile
from maildepot._free_space.report import KeptEmail
from maildepot._free_space.report import OnlineCopy
from maildepot._merge.places import home_state
from maildepot._messages.duplicates import has_more_text
from maildepot._reading.settings import ReadingSettings
from maildepot._search.filters import Matcher
from maildepot._search.filters import MessageFilter
from maildepot._search.message import fill_content
from maildepot._server.reading import OnlineEmail
from maildepot._server.reading import ServerReader
from maildepot._update.logins import Passwords
from maildepot._update.logins import connect
from maildepot._update.online_state import HELD
from maildepot._update.online_state import MOVING
from maildepot._update.online_state import TRASHED
from maildepot._update.online_state import KnownEmail
from maildepot._update.online_state import KnownFolder
from maildepot._update.online_state import Login
from maildepot._update.online_state import OnlineState

__all__ = ["FreeSpaceOptions", "plan_free_space"]

STARRED = "it is starred"
DRAFT = "it is a draft"
NOT_HERE = "the mail home does not have it"
LESS_TEXT = "the copy in the mail home has less text"
NOT_IN_SECOND = "the second copy of the mail home does not have it"


@dataclass(frozen=True)
class FreeSpaceOptions:
    """Which emails to look at.

    `only` are the numbers (`OnlineCopy.id`) of the emails that a person left on a
    list. `second_copy` is another copy of the mail home, which must hold them too.
    """

    message_filter: MessageFilter
    passwords: Passwords
    settings: ReadingSettings
    include_starred: bool = False
    second_copy: Path | None = None
    only: frozenset[int] | None = None


@dataclass(frozen=True)
class _Candidate:
    """An email that is online now and was downloaded before."""

    login: Login
    folder: KnownFolder
    known: KnownEmail
    online: OnlineEmail


@dataclass(frozen=True)
class _Match:
    """What one copy in the mail home says of an email online."""

    file: HomeFile
    is_wanted: bool
    has_all_text: bool
    email: OnlineCopy


def plan_free_space(home: Path, options: FreeSpaceOptions) -> FreeSpaceReport:
    """Return which emails online can be deleted. Nothing is changed.

    An email can go when `update` downloaded all of it, a mail file of the mail home
    that was read just now holds it with as much text, and that file is complete.
    Raises `DestinationError` if there is no mail home, and `ConfigError` if it has no
    online account.
    """
    with home_state(home):
        pass
    if options.second_copy is not None:
        _check_second_copy(home, options.second_copy)
    report = FreeSpaceReport(include_starred=options.include_starred)
    candidates: list[_Candidate] = []
    with OnlineState(home) as state:
        logins = state.logins()
        if not logins:
            raise ConfigError(
                "the mail home has no online account; add one with: maildepot update"
                " MAIL_HOME --add-login ADDRESS"
            )
        for login in logins:
            try:
                candidates.extend(_online_now(login, state, options, report))
            except (MaildepotError, OSError) as exc:
                report.failures[login.user] = str(exc)
    _compare(home, candidates, options, report)
    return report


def _check_second_copy(home: Path, second: Path) -> None:
    if home in second.resolve().parents or (second.exists() and second.samefile(home)):
        raise ConfigError("the second copy is the mail home itself; name another copy")
    with home_state(second):
        pass


def _online_now(
    login: Login, state: OnlineState, options: FreeSpaceOptions, report: FreeSpaceReport
) -> list[_Candidate]:
    """Return the downloaded emails of an account that are online now."""
    found: list[_Candidate] = []
    with connect(login, options.passwords) as session:
        reader = ServerReader(session)
        known_folders = {folder.name: folder for folder in state.folders(login)}
        for online_folder in reader.folders():
            validity = reader.open(online_folder)
            uids = set(reader.uids())
            folder = known_folders.get(online_folder.name)
            if folder is None or folder.validity != validity:
                report.not_downloaded += len(uids)
                continue
            report.not_downloaded += len([uid for uid in uids if uid > folder.last_uid])
            _settle_moves(state, folder, uids)
            known: dict[int, KnownEmail] = {}
            for email in state.emails(folder, HELD):
                is_listed = options.only is None or email.id in options.only
                if email.uid in uids and is_listed:
                    known[email.uid] = email
            for online in reader.describe(sorted(known)):
                candidate = _Candidate(login, folder, known[online.uid], online)
                if _may_match(candidate, options.message_filter):
                    found.append(candidate)
    return found


def _may_match(candidate: _Candidate, wanted: MessageFilter) -> bool:
    """Compare what is known without the email, so that fewer have to be read."""
    size = candidate.online.size
    if wanted.min_size is not None and size < wanted.min_size:
        return False
    if wanted.max_size is not None and size > wanted.max_size:
        return False
    if wanted.unread is not None and candidate.online.is_unread != wanted.unread:
        return False
    if not matches_any(candidate.login.account, wanted.accounts):
        return False
    return matches_any("/".join(candidate.known.folder), wanted.folders)


def _settle_moves(state: OnlineState, folder: KnownFolder, uids: set[int]) -> None:
    """Find out what became of emails when a deletion was interrupted."""
    moving = [email.uid for email in state.emails(folder, MOVING)]
    if not moving:
        return
    state.set_status(folder, [uid for uid in moving if uid in uids], HELD)
    state.set_status(folder, [uid for uid in moving if uid not in uids], TRASHED)
    state.commit()


def _compare(
    home: Path,
    candidates: list[_Candidate],
    options: FreeSpaceOptions,
    report: FreeSpaceReport,
) -> None:
    """Sort the candidates into those that can go and those that stay."""
    by_digest: dict[bytes, list[_Candidate]] = {}
    for candidate in candidates:
        by_digest.setdefault(candidate.known.digest or b"", []).append(candidate)
    matcher = Matcher(options.message_filter, options.settings.fallback_charset)
    matches: dict[int, list[_Match]] = {}

    def use(copy: HomeCopy) -> None:
        for candidate in by_digest[copy.digest]:
            match = _match(candidate, copy, matcher)
            matches.setdefault(candidate.known.id, []).append(match)
        copy.message.data = b""

    if not by_digest:
        return
    message_ids = {candidate.known.message_id for candidate in candidates}
    problems = read_copies(
        home, by_digest, options.settings, use, message_ids=message_ids
    )
    for path, reason in problems.items():
        report.failures[path.as_posix()] = reason
    second: dict[bytes, tuple[int, HomeFile]] = {}
    if options.second_copy is not None:
        second = _second_copies(options, by_digest, message_ids, report)
    for candidate in candidates:
        found = matches.get(candidate.known.id, [])
        good = [match for match in found if match.file.path not in problems]
        _decide(candidate, good, second, options, report)


def _match(candidate: _Candidate, copy: HomeCopy, matcher: Matcher) -> _Match:
    """Return what a copy says of an email online, and whether it is wanted.

    The filters look at the email as it is online: in its email folder there, read or
    not, and with its size there.
    """
    known, online, login = candidate.known, candidate.online, candidate.login
    message = replace(
        copy.message,
        account=login.account,
        folder=known.folder,
        size=online.size,
        unread=online.is_unread,
        attachments=list(copy.message.attachments),
    )
    is_wanted = matcher.matches(message)
    if is_wanted:
        fill_content(message, matcher.fallback)
    email = OnlineCopy(
        id=known.id,
        account=login.account,
        user=login.user,
        host=login.host,
        folder=known.folder,
        date=message.date,
        sender=message.sender,
        subject=message.subject,
        size=online.size,
        attachments=tuple(message.attachments),
        uid=known.uid,
        online_folder=candidate.folder.name,
        digest=copy.digest,
        message_id=known.message_id,
        files=(copy.file,),
    )
    has_all_text = not has_more_text(known.text_length, copy.text_length)
    return _Match(copy.file, is_wanted, has_all_text, email)


def _second_copies(
    options: FreeSpaceOptions,
    digests: Collection[bytes],
    message_ids: Collection[str],
    report: FreeSpaceReport,
) -> dict[bytes, tuple[int, HomeFile]]:
    """Return the emails that the second copy holds, with the length of their text."""
    assert options.second_copy is not None
    found: dict[bytes, list[tuple[int, HomeFile]]] = {}

    def use(copy: HomeCopy) -> None:
        found.setdefault(copy.digest, []).append((copy.text_length, copy.file))

    problems = read_copies(
        options.second_copy.resolve(),
        digests,
        options.settings,
        use,
        message_ids=message_ids,
        label="Reading the second copy",
    )
    for path, reason in problems.items():
        report.failures[path.as_posix()] = reason
    best: dict[bytes, tuple[int, HomeFile]] = {}
    for digest, copies in found.items():
        for length, file in copies:
            if file.path in problems:
                continue
            if digest not in best or length > best[digest][0]:
                best[digest] = (length, file)
    return best


def _decide(
    candidate: _Candidate,
    matches: list[_Match],
    second: Mapping[bytes, tuple[int, HomeFile]],
    options: FreeSpaceOptions,
    report: FreeSpaceReport,
) -> None:
    """Add one email to `emails` or `kept`, or to neither when it is not wanted."""
    if not matches:
        # Without a copy to look at, nobody can say whether the filters match.
        report.kept.append(KeptEmail(_unknown(candidate), NOT_HERE))
        return
    whole = [match for match in matches if match.has_all_text]
    match = (whole or matches)[0]
    if not match.is_wanted:
        return
    email = match.email
    reason = _reason_to_stay(candidate.online, options)
    if reason is None and not whole:
        reason = LESS_TEXT
    if reason is None and options.second_copy is not None:
        length, file = second.get(email.digest, (-1, email.files[0]))
        if length < 0 or has_more_text(candidate.known.text_length, length):
            reason = NOT_IN_SECOND
        else:
            email = replace(email, files=(*email.files, file))
    if reason is None:
        report.emails.append(email)
    else:
        report.kept.append(KeptEmail(email, reason))


def _reason_to_stay(online: OnlineEmail, options: FreeSpaceOptions) -> str | None:
    if online.is_draft:
        return DRAFT
    if online.is_starred and not options.include_starred:
        return STARRED
    return None


def _unknown(candidate: _Candidate) -> OnlineCopy:
    login, known = candidate.login, candidate.known
    return OnlineCopy(
        id=known.id,
        account=login.account,
        user=login.user,
        host=login.host,
        folder=known.folder,
        date=None,
        sender="",
        subject="",
        size=candidate.online.size,
        uid=known.uid,
        online_folder=candidate.folder.name,
        message_id=known.message_id,
    )
