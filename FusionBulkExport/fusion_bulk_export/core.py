"""Portable traversal, naming and resumable export orchestration."""
from collections import Counter, deque
from contextlib import nullcontext
import errno
import gc
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
from stat import S_ISREG
import sys
import time
import traceback
import unicodedata
import uuid
from datetime import datetime, timezone

from . import checks, hand, memory
from .gaps import FOLDER, ITEMS, PROJECT, UPLOADS, EarlierGaps, place_keys
from .journal import Journal, replay
from .lock import FolderBusy, FolderLock  # noqa: F401 (FolderBusy: raised by run)
from .names import (LINKED_SUFFIX, NAME_LIMIT, OLDER_FOLDER, TAG_ROOM, WINDOWS_LIMIT, WINDOWS_MOVE_ROOM,
                    WINDOWS_NAME_LIMIT, Names, absolute_path, clean, compact, design_suffixes, fold, long_path,
                    older_path, output_root_problem, too_long, windows_length)
from .power import inside_fusion, keep_awake
from .staging import Staging
from .stalls import StallMeter, call, watch_output
from .words import minutes_left, plural, time_left

SCHEMA = 2  # manifest schema; schema-1 folders are read and saved as 2

LOW_SPACE_BYTES = 1 << 30   # warn before a run below this much free space
FULL_BYTES = 100 << 20      # after a failed write, below this the disk counts as full
# This many designs failing one after another (offline, signed out) pauses the run. What counts
# (see Exporter.run): an attempted design that fails, unless it had failed already in an earlier
# run (a broken design, not a sign of trouble now). What resets the count: an item for which
# Fusion answered from the cloud: a design exported or opened (even if it holds no design), an
# other file downloaded. An item already up to date, or skipped without asking Fusion, neither
# counts nor resets: it says nothing about whether Fusion can reach the account. Neither does a
# design blocked by its own open document (unsaved changes, another version open): DesignProblem.
FAILURES_IN_A_ROW = 5
# An item that takes longer than SLOW_SECONDS (Fusion can block for minutes opening a design, as
# for one "locked in another team") gets slow_seconds on its entry and is listed in the report. A
# design whose failed attempt took longer than NO_RETRY_SECONDS is not tried a second time in the
# run: that would block Fusion as long again (the next run tries it again).
SLOW_SECONDS = 60
DRAWING_TIMEOUT_LIMIT = 3     # drawings in a row that time out: Fusion is stuck, so no more drawings this run
DRAWINGS_STUCK = 'Fusion stayed stuck on drawings, so the rest were skipped; save your work, quit Fusion, open it and run again.'
ELECTRONICS_TIMEOUT_LIMIT = 3  # electronics files in a row that time out: Fusion is stuck, so no more this run
ELECTRONICS_STUCK = ('Fusion stayed stuck on electronics files, so the rest were skipped; save your work, quit '
                     'Fusion, open it and run again.')
NO_RETRY_SECONDS = 120
SAVE_EVERY_ITEMS = 50       # rewrite manifest.json after this many finished items...
SAVE_EVERY_SECONDS = 30     # ...or this long, whichever comes first (the journal has each one)
# After each item Fusion worked on (not one found up to date), Python's cycle collector runs once
# (Exporter.collect): a Fusion API object (document, design, body) caught in a reference cycle is
# then released at once instead of whenever Python next gets round to it. Each item gets a young
# collection (what that item made); every FULL_COLLECT_EVERY items a full one, whose cost grows
# with the manifest held in memory (tens of milliseconds at thousands of items, against seconds
# per design). False switches it off (to measure the difference).
COLLECT_AFTER_ITEM = True
FULL_COLLECT_EVERY = 50

# The memory guard. Fusion's memory can grow over a long run (by gigabytes over thousands of
# designs, in Fusion itself), and a Fusion that runs out of memory dies with whatever it had open.
# Between items the run then stops cleanly, as if canceled, with stopped_code 'memory', and the
# next run (after restarting Fusion) carries on where it stopped. A guard that stops a healthy run
# is worse than none, so it stops only when restarting Fusion would actually help, and only when
# that is so for a while, never on one sample:
#   'fusion': Fusion itself holds more than MEMORY_FUSION_SHARE of the computer's physical memory; or
#   'growth': Fusion has grown by more than MEMORY_GROWTH since the run started AND the computer is
#             under real memory pressure (system_pressure: the operating system's own signal, not
#             how little memory is free, which other programs decide as much as Fusion);
# and never while Fusion holds less than MEMORY_FUSION_MIN, never before MEMORY_MIN_ITEMS items of
# the run, and only once the rule has held on MEMORY_SUSTAIN_CHECKS checks in a row (one check
# after each item Fusion worked on) spanning at least MEMORY_SUSTAIN_SECONDS.
# When the computer is critically short of memory for as long (critical_pressure) but Fusion is not
# the cause, the run goes on and the report says so (LOW_MEMORY_NOTE): closing other programs
# helps, restarting Fusion would not.
# A rule whose figures cannot be read is not applied; with no figures at all the guard is off. It
# can be switched off (MEMORY_GUARD_ENV, or "memory_guard": false in settings.json or the job).
#
# The numbers, against what real runs measured:
#   8 GB Mac: Fusion 0.7-1.1 GB, "available" (free + inactive pages) 1.4-2.1 GB, dipping for ~2 s
#     while a design opens. Normal, nothing wrong: must not stop (Fusion is under MEMORY_FUSION_MIN
#     and far under 70% of 8 GB; a dip is one sample, not a sustained condition). The earlier rule
#     (available under 1.5 GB) stopped every launch after 1-11 designs.
#   32 GB Windows, Fusion 1.4 GB, other programs holding most of the memory (available 1.35 GB):
#     must not stop, since restarting Fusion would not help (Fusion under MEMORY_FUSION_MIN); the
#     report gets LOW_MEMORY_NOTE when the pressure lasts.
#   32 GB Windows, Fusion grown from 1.5 GB to 10.9 GB with 1.5 GB available: legitimate; it may
#     stop once the growth rule holds over MEMORY_SUSTAIN_CHECKS checks and MEMORY_SUSTAIN_SECONDS
#     with Windows short of commit (10.9 GB is 34% of 32 GB, so the 'fusion' rule alone does not).
MEMORY_FUSION_SHARE = 0.70          # Fusion alone over 70% of physical memory: it is the problem
MEMORY_GROWTH = 4 << 30             # 4 GB grown in one run (a slow leak's 1.4 MB/design is ~3000 designs)
MEMORY_FUSION_MIN = 2 << 30         # under 2 GB, restarting Fusion cannot give back enough to matter
MEMORY_MIN_ITEMS = 25               # items Fusion worked on in this run before the guard may stop it
MEMORY_SUSTAIN_CHECKS = 5           # the rule must hold on this many checks in a row...
MEMORY_SUSTAIN_SECONDS = 30         # ...spanning at least this long (a design's dip lasts ~2 s)
# Under pressure: on macOS the kernel's pressure level at warning (2) or critical (4). On Windows,
# what is left of the commit limit (physical memory plus page file: when it runs out, programs
# fail to get memory and can die) is under MEMORY_COMMIT_FLOOR or MEMORY_COMMIT_SHARE of the limit,
# while available physical memory is under MEMORY_PHYSICAL_FLOOR or MEMORY_PHYSICAL_SHARE of it.
MEMORY_PRESSURE_LEVEL = 2
# The low-memory note ("closing other programs may speed it up") needs more: macOS's critical
# level (4), not warning (2), which an 8 GB Mac with Fusion open reports about 96% of the time;
# on Windows the same commit and physical rule. Like the stop rules, only when it lasts
# (MEMORY_SUSTAIN_CHECKS checks over MEMORY_SUSTAIN_SECONDS).
MEMORY_CRITICAL_LEVEL = 4
MEMORY_COMMIT_FLOOR = 1 << 30       # 1 GB
MEMORY_COMMIT_SHARE = 0.05
MEMORY_PHYSICAL_FLOOR = 1 << 30     # 1 GB
MEMORY_PHYSICAL_SHARE = 0.10
MEMORY_REASON = 'Fusion is using a lot of memory'
LOW_MEMORY_NOTE = 'This computer was low on memory during the export; closing other programs may speed it up.'
# The kill switch: "off" (or 0, false, no) in Fusion's environment switches the guard off. The
# command-line launcher passes it on in the job, so it works from the launcher's environment too.
MEMORY_GUARD_ENV = 'FUSION_BULK_EXPORT_MEMORY_GUARD'
# For testing on a real Fusion only, off by default and not offered to users: with this set in
# Fusion's environment, an assembly of linked designs also gets a second archive with its links
# removed in memory ("<name> vN (with linked parts, experimental).f3d", FusionAdapter.linked_copy).
# Such copies crashed Fusion when opened in tests on real Fusion, so the recipe that removes the
# links is still being tested: the value picks it (LINK_RECIPES). The command-line launcher passes
# it on in the job ("experiment_linked_copies"), as it does MEMORY_GUARD_ENV.
LINKED_COPIES_ENV = 'FUSION_BULK_EXPORT_EXPERIMENT_LINKED_COPIES'
# innermost: deepest linked occurrence first, adsk.doEvents after each breakLink.
# compute: outermost first (doEvents after each pass), then design.computeAll() and SETTLE_EVENTS
#   doEvents before the copy is exported.
# both (the value 1): innermost first with doEvents after each breakLink, then computeAll and
#   SETTLE_EVENTS doEvents.
RECIPE_INNERMOST, RECIPE_COMPUTE, RECIPE_BOTH = 'innermost', 'compute', 'both'
LINK_RECIPES = {'1': RECIPE_BOTH, RECIPE_BOTH: RECIPE_BOTH, RECIPE_INNERMOST: RECIPE_INNERMOST,
                RECIPE_COMPUTE: RECIPE_COMPUTE}
# For testing on a real Fusion only: with this set (a number of MB) in Fusion's environment, the
# guard also stops at once (no minimum, no waiting) once Fusion holds more than that.
MEMORY_TEST_ENV = 'FUSION_BULK_EXPORT_TEST_MEMORY_MB'


def system_pressure(sample):
    """Whether the computer is under real memory pressure now (True or False), from the operating
    system's own figures; None when this sample does not say (no rule applies then)."""
    sample = sample or {}
    level = sample.get('pressure_level')
    if level is not None:
        return level >= MEMORY_PRESSURE_LEVEL
    limit, left = sample.get('commit_total'), sample.get('commit_available')
    total, available = sample.get('total'), sample.get('available')
    if limit is not None and left is not None and available is not None:
        short_of_commit = left < max(MEMORY_COMMIT_FLOOR, MEMORY_COMMIT_SHARE * limit)
        physical_floor = MEMORY_PHYSICAL_FLOOR if total is None else max(MEMORY_PHYSICAL_FLOOR,
                                                                          MEMORY_PHYSICAL_SHARE * total)
        return short_of_commit and available < physical_floor
    return None


def critical_pressure(sample):
    """Whether the computer is critically short of memory now (for the low-memory note): macOS's
    pressure level at critical; on Windows, as system_pressure. None when the sample does not say."""
    level = (sample or {}).get('pressure_level')
    if level is not None:
        return level >= MEMORY_CRITICAL_LEVEL
    return system_pressure(sample)


def memory_condition(start, last):
    """The guard rule that holds for this one sample ('fusion' or 'growth'), or None. start and
    last: memory samples (memory.sample()'s keys, any value None when unknown). Whether to stop
    also needs the rule to last: MemoryGuard."""
    if not last:
        return None
    rss, total = last.get('rss'), last.get('total')
    if rss is None or rss < MEMORY_FUSION_MIN:
        return None
    if total is not None and rss > MEMORY_FUSION_SHARE * total:
        return 'fusion'
    begun = (start or {}).get('rss')
    if begun is not None and rss - begun > MEMORY_GROWTH and system_pressure(last):
        return 'growth'
    return None


class Streak:
    """Checks in a row on which something held: how many, and since when."""
    def __init__(self):
        self.what, self.count, self.since = None, 0, None
        self.previous = None

    def add(self, what, now):
        """Count this check (what: the thing that held, None for nothing)."""
        if what is None or what != self.what or (self.previous is not None and now < self.previous):
            self.what, self.count, self.since = what, 0, now
        self.previous = now
        if what is not None:
            self.count += 1

    def lasting(self, now):
        return (self.what is not None and self.count >= MEMORY_SUSTAIN_CHECKS
                and now - self.since >= MEMORY_SUSTAIN_SECONDS)


class MemoryGuard:
    """Decides, check by check (one after each item Fusion worked on), whether the run stops for
    memory; also whether the computer was under lasting pressure Fusion did not cause (low_memory).
    clock: seconds (time.monotonic; tests pass a fake)."""
    def __init__(self, enabled=True, clock=time.monotonic, test_limit=None):
        self.enabled, self.clock, self.test_limit = enabled, clock, test_limit
        self.items = 0
        self.rule = Streak()        # a stop rule holding check after check
        self.pressure = Streak()    # critical system pressure check after check (the note)
        self.low_memory = False

    def check(self, start, sample):
        """The rule that stops the run now ('fusion', 'growth', or 'test'), or None."""
        now = self.clock()
        self.items += 1
        sample = sample or {}
        rss = sample.get('rss')
        if self.enabled and self.test_limit is not None and rss is not None and rss > self.test_limit:
            return 'test'
        rule = memory_condition(start, sample)
        self.rule.add(None if rule is None else 'stop', now)  # either rule, one after the other, counts
        self.pressure.add(True if critical_pressure(sample) else None, now)
        if rule is None and self.pressure.lasting(now):
            self.low_memory = True  # pressure that restarting Fusion would not cure
        if not self.enabled or self.items < MEMORY_MIN_ITEMS:
            return None
        return rule if self.rule.lasting(now) else None


def memory_guard_enabled(environ=None, settings=None):
    """False when the guard is switched off: MEMORY_GUARD_ENV is off/0/false/no, or settings.json
    has "memory_guard": false."""
    value = (os.environ if environ is None else environ).get(MEMORY_GUARD_ENV)
    if value is not None and value.strip().lower() in ('off', '0', 'false', 'no'):
        return False
    if settings is None:
        from . import settings as stored
        settings = stored.load()
    return settings.get('memory_guard') is not False


def link_recipe(value):
    """The recipe a LINKED_COPIES_ENV value (or a job's "experiment_linked_copies") asks for, or
    None (off): 1 is RECIPE_BOTH; innermost and compute name theirs; anything else is off. A bool
    from a caller is accepted too (True: RECIPE_BOTH)."""
    if value is True:
        return RECIPE_BOTH
    if not isinstance(value, str):
        return None
    return LINK_RECIPES.get(value.strip().lower())


def linked_copies_experiment(environ=None):
    """The recipe LINKED_COPIES_ENV in this process's environment asks for, or None (off, the
    default)."""
    return link_recipe((os.environ if environ is None else environ).get(LINKED_COPIES_ENV))


def memory_test_limit(environ=None):
    """MEMORY_TEST_ENV in bytes, or None (unset or not a positive number)."""
    value = (os.environ if environ is None else environ).get(MEMORY_TEST_ENV)
    try:
        megabytes = float(value)
    except (TypeError, ValueError):
        return None
    return int(megabytes * (1 << 20)) if megabytes > 0 else None


# Run counts, by what happened to each item this run (linked_copies: designs exported this run that
# also got their experimental copy with linked parts, LINKED_COPIES_ENV; also counted in exported).
COUNT_KEYS = ('exported', 'up_to_date', 'files', 'files_up_to_date', 'skipped', 'unsupported', 'failed',
              'linked_copies')
COUNT_OF_STATUS = {'done': 'exported', 'verified': 'up_to_date', 'skipped': 'skipped', 'failed': 'failed',
                   'unsupported': 'unsupported'}
FILES_SAVED = 'files'  # the count of other files (not designs) saved this run
FILES_UP_TO_DATE = 'files_up_to_date'  # other files saved before and still unchanged


def count_key(entry, status):
    """The run count an item adds to: other files count apart from designs."""
    if entry is not None and entry.get('kind') == 'file':
        if status == 'done':
            return FILES_SAVED
        if status == 'verified':
            return FILES_UP_TO_DATE
    if entry is not None and entry.get('kind') == 'drawing' and status in ('done', 'verified'):
        return 'drawings' if status == 'done' else 'drawings_up_to_date'
    if entry is not None and entry.get('kind') == 'electronics' and status in ('done', 'verified'):
        return 'electronics' if status == 'done' else 'electronics_up_to_date'
    if entry is not None and entry.get('kind') == VERSION and status in ('done', 'verified'):
        return 'versions' if status == 'done' else 'versions_up_to_date'
    return COUNT_OF_STATUS.get(status, 'skipped')


def new_counts():
    """exported: designs written this run; up_to_date: designs already exported and checked;
    files: other files (PDFs, uploads) saved this run; files_up_to_date: other files
    saved before and checked; skipped: not saved, with a reason (other files when only designs are
    wanted, a design without a design product, a download Fusion refused); unsupported: a file
    type an add-in cannot export (electronics while the Electronics option is off, or on a Fusion
    without the electronics API; see UNSUPPORTED), neither a failure nor the user's choice; failed: will be tried again on the next run; linked_copies:
    designs exported this run that also got their experimental copy with linked parts (also in
    exported; always 0 unless LINKED_COPIES_ENV is on). drawings and electronics (and their
    "_up_to_date" counts) appear only once one was exported; so do versions and
    versions_up_to_date, the earlier versions read from the account (CLOUD_ALL)."""
    return dict((key, 0) for key in COUNT_KEYS)


class Phases(dict):
    """Seconds one design spent in each step (reading its links, opening, writing each format,
    closing...), for its "timing" line in export.log; never in the manifest. lap(name) adds the
    time since the previous lap (or start()) to name."""
    def __init__(self, clock=time.perf_counter):
        super().__init__()
        self.clock = clock
        self.last = clock()

    def start(self):
        self.clear()
        self.last = self.clock()

    def lap(self, name):
        moment = self.clock()
        self[name] = self.get(name, 0.0) + moment - self.last
        self.last = moment

    def line(self):
        return ' '.join('%s=%.1f' % (name, seconds) for name, seconds in self.items())


def now():
    return datetime.now(timezone.utc).isoformat()


def was_canceled(record):
    """Whether a manifest run or an autorun-result.json says it was canceled: `canceled`, or
    `cancelled`, the only name written up to 0.4.2 (still written beside it)."""
    record = record or {}
    return bool(record.get('canceled', record.get('cancelled')))


def collection(values):
    for index in range(values.count):
        yield values.item(index)


LISTING_REPORT_SECONDS = 3  # between progress reports inside one folder while everything is listed first
LISTING_PAUSES = (0.5, 1, 2, 4)  # seconds before each new try of a listing Fusion failed to read


def read_list(read):
    """list(read()), read again from the start when Fusion answers InternalValidationError.

    Real Fusion raises it now and then while a folder's listing is still changing, for example
    just after a design was saved there. Without another try the whole folder would be left out.
    read must ask for the collection itself, so each try gets a new one. Other errors (no access,
    offline) are not tried again: they would only take longer."""
    for pause in LISTING_PAUSES:
        try:
            return list(read())
        except Exception as error:
            if 'InternalValidationError' not in str(error):
                raise
        let_fusion_work()
        time.sleep(pause)
    return list(read())


def is_unfinished_upload(identity):
    """Whether a cloud file's id is not its lasting one yet: while Fusion is still uploading a file
    that was just saved, DataFile.id is the path of a file in Fusion's local cache (it holds the
    person's user name). Such an id must never be recorded, and is another one after the upload."""
    text = str(identity)
    return ('/' in text or '\\' in text) and not text.startswith('urn:')


UPLOAD_CHECK_SECONDS = 5   # between two listings of a folder that holds an unfinished upload
UPLOAD_WAIT_SECONDS = 60   # waited in one run in total, over all folders
UPLOAD_SLICE_SECONDS = 0.25  # how often Stop is looked at meanwhile


class UploadWait:
    """What a run does about files Fusion is still uploading (is_unfinished_upload): their folder
    is listed again until they have their lasting id or the run's waiting time is used up; those
    still unfinished are left out and counted, never named.

    waiting(count) is told how many are waited for (0: no longer). settled(hub, project, path,
    files) gets the FileFacts of each folder's files with a lasting id before anything is done
    with them.
    over() is true once the run wants no more folders (its limit is reached): uncounted then says
    whether the folder just listed holds unfinished uploads. noted(where, record) is told of each
    folder's record in gaps, the run's upload_gaps."""
    def __init__(self, cancelled, waiting, settled, over, noted=lambda where, record: None):
        self.cancelled, self.waiting, self.settled, self.over = cancelled, waiting, settled, over
        self.noted = noted
        self.left = UPLOAD_WAIT_SECONDS
        self.left_out = 0
        self.gaps, self.places = [], {}
        self.canceled = False

    def leave(self, where, count=1):
        """Count designs left out of the folder at where (a FolderPath from the hub on)."""
        self.left_out += count
        key = place_keys(where, where.ids)[0]
        record = self.places.get(key)
        if record is None:
            record = self.places[key] = {'path': list(where), 'ids': list(where.ids), UPLOADS: 0}
            self.gaps.append(record)
        record[UPLOADS] += count
        self.noted(where, record)

    def pause(self):
        """Wait until the next listing; False when the person stopped the run."""
        began = time.monotonic()
        length = min(UPLOAD_CHECK_SECONDS, self.left)
        for _ in range(math.ceil(length / UPLOAD_SLICE_SECONDS)):
            let_fusion_work()
            if self.cancelled():
                self.canceled = True
                return False
            time.sleep(UPLOAD_SLICE_SECONDS)
        self.left -= max(length, time.monotonic() - began)
        return True

    def files(self, hub, project, path, files, read):
        """files, the (file, FileFacts) pairs of a folder, without those still being uploaded, after
        waiting for them; read() lists the folder again and gives its pairs. Only the facts are
        looked at: they are of the same listing as the file."""
        def count():
            return sum(is_unfinished_upload(facts.id) for _, facts in files)
        unfinished = count()
        over = bool(unfinished) and self.over()
        if unfinished and not over and self.left > 0 and not self.canceled:
            while unfinished and self.left > 0:
                self.waiting(unfinished)
                if not self.pause():
                    break
                began = time.monotonic()
                try:
                    files = call('listing', read)
                except Exception:
                    pass  # Fusion can fail to list a folder during an upload: asked again after the next pause
                self.left -= time.monotonic() - began
                unfinished = count()
            self.waiting(0)
        if unfinished:
            files = [pair for pair in files if not is_unfinished_upload(pair[1].id)]
            if not over:
                self.leave(place_path(hub, project, path), unfinished)
        self.settled(hub, project, path, [facts for _, facts in files])
        return files


def let_fusion_work():
    try:
        import adsk
        adsk.doEvents()
    except Exception:
        pass


class FolderPath(list):
    """Folder names below a project root (a plain list to its users), with .ids: the cloud id
    of each folder, or None where the API object has none."""
    def __init__(self, names=(), ids=None):
        super().__init__(names)
        self.ids = list(ids) if ids is not None else [None] * len(self)

    def child(self, folder):
        identity = getattr(folder, 'id', None)
        return FolderPath(list(self) + [folder.name], self.ids + [None if identity is None else str(identity)])


def place_path(hub=None, project=None, path=()):
    """The hub, project, and folder names of a place as one FolderPath, with all their ids."""
    places = [place for place in (hub, project) if place is not None]
    ids = [getattr(place, 'id', None) for place in places] + list(getattr(path, 'ids', None) or [None] * len(path))
    return FolderPath([place.name for place in places] + list(path),
                      [None if identity is None else str(identity) for identity in ids])


class ChosenFolderGone(LookupError):
    """A chosen folder is not in the account any more: reported by the run that looked for it only."""


class ItemsUnreadable(RuntimeError):
    """Fusion could not read an item itself (a file, or a folder, project, or hub in a listing it did
    hand out): only that item is left out. items: how many, for several of one folder. It holds the
    first error's text, never the exception, whose frames would keep the items alive."""
    def __init__(self, text, items=1):
        super().__init__(text)
        self.items = items


def read_item(item, read):
    """read(item); ItemsUnreadable when Fusion raises. read must only read the item's properties, so
    that no problem of the run itself (a full disk, out of memory) can be taken for a bad item."""
    try:
        return read(item)
    except MemoryError:
        raise
    except Exception as error:
        if isinstance(error, OSError) and disk_full(error):
            raise
        text = str(error) or type(error).__name__
    raise ItemsUnreadable(text)


def readable(items, read, on_error=None):
    """[(item, read(item)), ...] for the items Fusion can read. The others are left out and reported
    once, together: on_error(ItemsUnreadable). Without on_error the first one is raised."""
    found, first, left_out = [], None, 0
    for item in items:
        try:
            found.append((item, read_item(item, read)))
        except ItemsUnreadable as error:
            if on_error is None:
                raise
            first = first or str(error)
            left_out += 1
    if left_out:
        on_error(ItemsUnreadable(first, left_out))
    return found


def list_each(listed):
    """(files, how many could not be handed out) of a file collection that could not be listed as a
    whole: one by one. Nothing, soon, when Fusion hands out none (no access, offline)."""
    found, left_out = [], 0
    try:
        count = listed.count
        for index in range(count):
            try:
                found.append(listed.item(index))
            except Exception:
                left_out += 1
                if not found and left_out >= FAILURES_IN_A_ROW:
                    return [], 0
    except Exception:
        return [], 0
    return found, left_out


def note_unreadable(problems, where, error, records):
    """Add what could not be read at where (hub, project, and folder names) to problems, the run's
    discovery_errors or the inventory's unreadable. Items left out of one folder share one record,
    which counts them ("items"); records, a dict the caller keeps with problems, finds it. Folders
    of the same name stay apart when where knows their ids. Returns whether a record was added."""
    key = (tuple(where), tuple(getattr(where, 'ids', ())))
    items = getattr(error, 'items', None) if isinstance(error, ItemsUnreadable) else None
    if items:
        known = records.get(key)
        if known is not None:
            known['items'] += items
            return False
    record = dict(path=list(where), error=str(error))
    if items:
        record['items'] = items
        records[key] = record
    problems.append(record)
    return True


def unreadable_items(problems):
    """How many single items were left out, over all of a run's discovery_errors."""
    return sum(problem.get('items') or 0 for problem in problems or [])


class Place:
    """A hub, project, or folder with its id and name read once, so that using them later can
    neither fail nor ask Fusion again. source is Fusion's own object."""
    def __init__(self, source):
        self.id, self.name, self.source = getattr(source, 'id', None), source.name, source

    @classmethod
    def of(cls, source):
        return source if isinstance(source, cls) else cls(source)


class FileFacts:
    """What names a cloud file, read once: name, id, versionNumber, and fileExtension."""
    def __init__(self, file):
        self.fileExtension, self.id, self.name = file.fileExtension, file.id, file.name
        self.versionNumber = file.versionNumber
        int(self.versionNumber)  # every record needs it: a file without one cannot be read


def walk(data, on_error=None, selection=None, visiting=None, prepare=None, name_limit=NAME_LIMIT, cancelled=None,
         uploads=None, gaps=None, listed_facts=None):
    """Yield (hub, project, path, file) for files in every hub, project, and folder (including
    project roots). hub and project are Places; path is a FolderPath: a list of folder names that
    also carries their ids.

    With on_error enabled, any project or folder that cannot be read is reported as
    on_error(where, error) and skipped instead of stopping the walk. Items that cannot be read
    themselves are reported once per folder, with an ItemsUnreadable. prepare(hub, project, path,
    facts) gets each file's FileFacts before the folder's first file is yielded; without prepare
    and uploads, files are yielded unread.

    uploads (an UploadWait) keeps files Fusion is still uploading out; without it they are
    yielded like any other, with a local path as id.

    gaps (an EarlierGaps) is told which folders were looked at, and what is in them.

    listed_facts(pairs) gets the (file, FileFacts) pairs of a folder before its first file is yielded.
    """
    def ordered(items):
        # Reserve colliding cleaned names consistently, leaving unrelated names in place.
        items = list(items)
        groups = {}
        for index, item in enumerate(items):
            groups.setdefault(clean(item.name, name_limit).casefold(), []).append(index)
        for indices in groups.values():
            values = sorted((items[index] for index in indices),
                            key=lambda item: (str(item.name), '' if item.id is None else str(item.id)))
            for index, item in zip(indices, values):
                items[index] = item
        return items

    def guarded(where, produce):
        """The listing, or None when it could not be read (reported)."""
        if on_error is None:
            return call('listing', lambda: read_list(produce))
        try:
            return call('listing', lambda: read_list(produce))
        except Exception as error:
            on_error(where, error)
            return None

    def list_files(where, folder):
        """A folder's files; when Fusion cannot hand out some of them, the others."""
        try:
            return call('listing', lambda: read_list(lambda: collection(folder.dataFiles)))
        except Exception as error:
            if on_error is None:
                raise
            try:
                files, left_out = call('listing', lambda: list_each(folder.dataFiles))
            except Exception:
                files, left_out = [], 0
            if not files:
                on_error(where, error)
            elif left_out:
                on_error(where, ItemsUnreadable(str(error), left_out))
            return files

    def read(where, items, facts):
        return readable(items or [], facts, None if on_error is None else lambda error: on_error(where, error))

    def file_facts(where, folder, files, hub, project, path):
        """[(file, FileFacts), ...] of a folder's files, without those Fusion cannot read (reported)
        and, with uploads, those it is still uploading. The folder may be listed again for these:
        only what the last listing left out is reported."""
        left_out = []

        def facts_of(items):
            problems = []
            found = readable(items, FileFacts, None if on_error is None else problems.append)
            left_out[:] = problems
            return found
        pairs = facts_of(files)
        if uploads is not None:
            pairs = uploads.files(hub, project, path, pairs,
                                  lambda: facts_of(list(collection(folder.dataFiles))))
        for error in left_out:
            on_error(where, error)
        if listed_facts is not None:
            listed_facts(pairs)
        return pairs

    def report_missing(where, project, path, children):
        """Report the chosen folders that should be among these children (Places) and are not."""
        missing = set()
        for target in selection.projects.get(str(project.id)) or []:
            target = target[:-1] if target and target[-1] == '' else target
            if len(target) <= len(path) or not path_matches(target[:len(path)], path):
                continue
            segment = target[len(path)]
            if not any(segment_matches(segment, child.name, child.id) for child in children):
                key = json.dumps(segment, sort_keys=True)
                if key not in missing:
                    missing.add(key)
                    on_error(where, ChosenFolderGone('A chosen folder is no longer there; continuing with the rest.'))

    def folders(hub, project, folder, path):
        # Keep the traversal on the heap: account folder depth is not bounded by
        # Python's recursion limit. Iterators retain the original depth-first order.
        pending = [iter([(folder, path)])]
        while pending:
            try:
                folder, path = next(pending[-1])
            except StopIteration:
                pending.pop()
                continue
            if cancelled and cancelled():
                return
            where = place_path(hub, project, path)
            if visiting:
                visiting(hub, project, path, folder)
            kept = selection is None or selection.keeps(hub, project, path)
            if kept:
                files = list_files(where, folder)
                if prepare or uploads is not None:
                    pairs = file_facts(where, folder, files, hub, project, path)
                    if prepare:
                        for facts in ordered(facts for _, facts in pairs):
                            prepare(hub, project, path, facts)
                    files = [file for file, _ in pairs]
                for file in files or []:
                    if cancelled and cancelled():
                        return
                    yield path, file
            listed = guarded(where, lambda: collection(folder.dataFolders))
            children = read(where, listed, Place)
            complete = listed is not None and len(children) == len(listed)
            # A chosen folder may be one that could not be read: that is reported already.
            if (complete and on_error is not None
                    and selection is not None and not selection.everything):
                report_missing(where, project, path, [place for _, place in children])
            if prepare:
                for place in ordered(place for _, place in children):
                    prepare(hub, project, path.child(place), None)
            below = [(child, path.child(place)) for child, place in children]
            chosen = [(child, inside) for child, inside in below
                      if selection is None or selection.may_contain(project, inside)]
            if gaps is not None and kept and len(chosen) == len(below):
                gaps.walked(where, where.ids)
            pending.append(iter(chosen))
    if on_error is not None:
        for where, error in getattr(data, 'left_out', None) or []:
            on_error(where, error)  # items the view itself had to leave out (autorun.design_list)
    hubs = [hub for _, hub in read([], call('listing', lambda: read_list(lambda: collection(data.dataHubs))), Place.of)]
    if prepare:
        for hub in ordered(hubs):
            prepare(hub, None, None, None)
    if gaps is not None and hubs and selection is None and not getattr(data, 'chosen_hubs', False):
        gaps.walked([], [])
    for hub in hubs:
        if gaps is not None and selection is None:
            gaps.walked([hub.name], place_path(hub).ids)
        listed = guarded(place_path(hub), lambda: collection(hub.source.dataProjects))
        projects = [project for _, project in read(place_path(hub), listed, Place.of)]
        if prepare:
            for project in ordered(projects):
                prepare(hub, project, FolderPath(), None)
        for project in projects:
            if cancelled and cancelled():
                return
            if gaps is not None and (selection is None or selection.projects.get(str(project.id), []) is None):
                gaps.walked([hub.name, project.name], place_path(hub, project).ids)
            root = guarded(place_path(hub, project), lambda: [project.source.rootFolder]) or []
            for folder in root:
                for path, file in folders(hub, project, folder, FolderPath()):
                    yield hub, project, path, file


class Listing:
    """A fixed list with the count/item(index) shape of Fusion API collections."""
    def __init__(self, values):
        self.values = list(values)
        self.count = len(self.values)

    def item(self, index):
        return self.values[index]


class _View:
    pass


def select_projects(data, keep, on_error=lambda where, error: None):
    """Data view holding only the projects for which keep(hub, project) is true. One that cannot be
    read cannot be matched: it is left out, and reported as on_error(where, ItemsUnreadable)."""
    hubs = []

    def left_out(hub, error):
        try:
            where = place_path(Place(hub))
        except Exception:
            where = []
        on_error(where, error)
    for hub in read_list(lambda: collection(data.dataHubs)):
        listed = read_list(lambda: collection(hub.dataProjects))
        projects = [project for project, kept in readable(listed, lambda project: keep(hub, project),
                                                          lambda error: left_out(hub, error)) if kept]
        for _, place in readable([hub] if projects else [], Place, lambda error: on_error([], error)):
            view = _View()
            view.id, view.name, view.dataProjects = place.id, place.name, Listing(projects)
            hubs.append(view)
    view = _View()
    view.dataHubs, view.left_out = Listing(hubs), list(getattr(data, 'left_out', None) or [])
    view.chosen_hubs = getattr(data, 'chosen_hubs', False)
    return view


def segment_matches(segment, name, identity):
    """Whether one segment of a chosen folder path names this folder: {"id": ...} matches the
    folder with that cloud id (so same-named siblings stay apart), a string matches by name."""
    if isinstance(segment, dict):
        return identity is not None and segment.get('id') is not None and str(segment['id']) == str(identity)
    return segment == name


def path_matches(segments, path):
    """Whether segments match the first len(segments) folders of path (a FolderPath, or a list of
    names when no ids are known)."""
    ids = getattr(path, 'ids', None) or [None] * len(path)
    if len(segments) > len(path):
        return False
    return all(segment_matches(segment, path[index], ids[index]) for index, segment in enumerate(segments))


def designs_to_export(root, manifest, projects, selection):
    """How many designs of projects (keys (hub id, project id)) this run still has to export, for
    the time-left estimate: the inventory's count less those an earlier run saved. None when that
    is not known. Reads what is on disk once: never lists folders or checks exported files."""
    if not selection.everything and any(paths is not None for paths in selection.projects.values()):
        return None  # single folders: the inventory has no cheap count for them
    try:
        inventory = json.loads((root / 'inventory.json').read_text(encoding='utf-8'))
        if inventory.get('stopped') or inventory.get('unreadable'):
            return None
        listed = {(str(h), str(p)): project['files'] for h, hub in inventory['hubs'].items()
                  for p, project in hub['projects'].items()}
        total = sum(str(f.get('extension', '')).lower() == 'f3d' for key in projects for f in listed[key])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None
    saved = set()
    for entry in manifest.get('entries', []):
        if entry.get('kind') == 'design' and entry.get('status') == 'done':
            try:
                hub, project, identity = json.loads(entry['key'])[:3]
            except (ValueError, KeyError, TypeError):
                continue
            if (str(hub), str(project)) in projects:
                saved.add((hub, project, identity))
    return max(total - len(saved), 0)


class Selection:
    """What to export: everything, or chosen projects (whole or by folder).

    projects maps a project id to None (the whole project) or to a list of folder
    paths, each a list of segments below the project root: a folder name, or {"id": folder id}
    (optionally with "name", which is then only informative), which picks exactly that folder
    even when a sibling has the same name. A chosen folder includes its subfolders. A path
    ending in '' means only the files directly in that folder ([''] is the files at the
    project's root).
    """
    def __init__(self, projects=None):
        self.projects = None if projects is None else {
            str(key): None if paths is None else [list(path) for path in paths]
            for key, paths in projects.items()}

    @property
    def everything(self):
        return self.projects is None

    def keeps_project(self, hub, project):
        return self.everything or str(project.id) in self.projects

    def keeps(self, hub, project, path):
        if self.everything:
            return True
        paths = self.projects.get(str(project.id), [])
        if paths is None:
            return True
        for folder in paths:
            if folder and folder[-1] == '':
                if len(path) == len(folder) - 1 and path_matches(folder[:-1], path):
                    return True  # files directly in this folder only
            elif path_matches(folder, path):
                return True
        return False

    def may_contain(self, project, path):
        """Whether the folder at path is chosen, inside a chosen folder, or above one."""
        if self.everything:
            return True
        paths = self.projects.get(str(project.id), [])
        if paths is None:
            return True
        for folder in paths:
            target = folder[:-1] if folder and folder[-1] == '' else folder
            if len(path) <= len(target):
                if path_matches(target[:len(path)], path):
                    return True
            elif not (folder and folder[-1] == '') and path_matches(folder, path):
                return True
        return False

    def describe(self):
        if self.everything:
            return 'everything'
        folders = sum(len(paths) for paths in self.projects.values() if paths is not None)
        whole = sum(1 for paths in self.projects.values() if paths is None)
        return '%s, %s' % (plural(whole, 'whole project'), plural(folders, 'folder'))

    @classmethod
    def from_config(cls, projects=None, folders=None):
        """From autorun settings: project ids, and {project id: ["A/B", ...]}."""
        if projects is None and not folders:
            return cls()
        chosen = {str(project): None for project in projects or []}
        for project, paths in (folders or {}).items():
            if chosen.get(str(project), []) is None:
                continue  # whole project already chosen
            chosen.setdefault(str(project), [])
            for path in paths:
                parts = [part for part in str(path).split('/') if part]
                if not parts:
                    raise ValueError('folder paths must name at least one folder')
                chosen[str(project)].append(parts)
        return cls(chosen)


def sanitize(value, limit=42):
    """ASCII-only short name, for the shortened fallback layout and schema-1 folders."""
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', str(value)).strip(' .') or '_'
    if value.split('.')[0].upper() in {'CON', 'PRN', 'AUX', 'NUL', *('COM%d' % i for i in range(1, 10)), *('LPT%d' % i for i in range(1, 10))}:
        value = '_' + value
    # ASCII output also avoids platform Unicode normalization collisions.
    value = value.encode('ascii', 'replace').decode().replace('?', '_')
    return value[:limit].rstrip(' .') or '_'


DRAWING = 'f2d'
# Drawings use their export manager, rather than DataFile.download.
DRAWING_REASON = 'Drawings must be exported as DXF, DWG, or PDF.'


def is_drawing(file):
    return str(getattr(file, 'fileExtension', '') or '').lower().strip('.') == DRAWING


def is_electronics(file):
    return str(getattr(file, 'fileExtension', '') or '').lower().strip('.') in ELECTRONICS


# Fusion's own types other than designs: DataFile.download refuses them ("file type not available
# for download", seen on real Fusion for .f2d, .fsch, .fbrd and .flbr) and the API has no export
# for them, so they are recorded as unsupported (status "unsupported") without asking Fusion.
UNSUPPORTED = { 'f2t', 'fsch', 'fbrd', 'flbr', 'fprj', 'cam360'}
# Fusion's electronics types; the other types in UNSUPPORTED get the general reason. They are
# exported only when the Electronics option is on (Exporter.electronics), through Fusion's
# preview electronics API (adsk.electron), which needs Fusion from May 2026 or later.
ELECTRONICS = {'fsch', 'fbrd', 'flbr', 'fprj'}
ELECTRONICS_REASON = 'Electronics file (.%s) not exported: turn on the Electronics option to export it.'
ELECTRONICS_OLD_FUSION = 'Electronics files need Fusion from May 2026 or later.'
# What each electronics type is written as: the first is the file that decides success (EAGLE XML);
# the others are extras whose failure is recorded and does not fail the file. A project (.fprj)
# only holds its schematic and board, which are separate files exported on their own.
ELECTRONICS_FORMATS = {'fbrd': ('brd', 'pdf', 'step'), 'fsch': ('sch', 'pdf'), 'flbr': ('lbr',), 'fprj': ()}
ELECTRONICS_PRIMARY = ('brd', 'sch', 'lbr')
# A saved electronics design always has a board and a schematic with one name, so their PDFs get
# their own endings: "<name> v1 board.pdf" and "<name> v1 schematic.pdf" (role "pdf" for both).
ELECTRONICS_PDF = {'fbrd': ' board.pdf', 'fsch': ' schematic.pdf'}


def electronics_ending(extension, fmt):
    """What follows an electronics item's stem (its name and " v<N>") for one format."""
    return ELECTRONICS_PDF[extension] if fmt == 'pdf' else '.' + fmt
ELECTRONICS_COVERED = 'Nothing to write: its schematic and board are exported as their own files.'
NATIVE_REASON = 'File (.%s) not exported: Fusion offers no export for this file type to add-ins.'
# What versions up to 0.3.1 wrote for these (their manifests are still read).
LEGACY_NATIVE_REASON = 'Fusion cannot export this file type through its API'


def native_reason(extension):
    """Why a file of one of Fusion's own types (UNSUPPORTED) is not exported, in plain words."""
    extension = str(extension or '').lower().strip('.')
    if extension in ('f2d', 'f2t'):
        return DRAWING_REASON
    return (ELECTRONICS_REASON if extension in ELECTRONICS else NATIVE_REASON) % extension


def extension_of(file):
    return str(getattr(file, 'fileExtension', '') or '').lower().strip('.')


def unsupported_reason(file):
    """Why Fusion's API cannot export this file, or None when it can (or may)."""
    extension = extension_of(file)
    if extension in UNSUPPORTED:
        return native_reason(extension)
    return None


EXTENSION = re.compile(r'(?=.*[A-Za-z])[A-Za-z0-9]{1,8}')


def file_name_parts(file):
    """(name, extension) of another file on disk. Fusion's DataFile.name of an uploaded file
    already ends in its real extension (and fileExtension can disagree with it), so the name is
    trusted: "Manual.PDF" stays "Manual.PDF", "notes.scr" stays so even when Fusion calls it htm.
    A name without an extension gets fileExtension."""
    name = str(file.name)
    declared = str(getattr(file, 'fileExtension', '') or '').strip().strip('.')
    stem, dot, suffix = name.rpartition('.')
    if dot and stem.strip() and (suffix.lower() == declared.lower() or EXTENSION.fullmatch(suffix)):
        return stem, clean(suffix, 16)
    return name, (clean(declared, 16) if declared else '')


def digest(value):
    return hashlib.sha256(value.encode('utf-8')).hexdigest()


def unavailable_file(facts):
    # Windows offline, recall-on-open and recall-on-data-access attributes.
    return bool(getattr(facts, 'st_file_attributes', 0) & (0x1000 | 0x40000 | 0x400000))


def file_info(path, root):
    """A file's manifest record: relative path, SHA-256, size, and modified time (mtime_ns, the
    fast check on resume). Taken after the file is complete, its time included."""
    before = os.stat(long_path(path))
    if unavailable_file(before):
        raise OSError('Exported file is an online-only placeholder')
    sha256 = checks.file_sha256(path)
    stat = os.stat(long_path(path))
    if unavailable_file(stat) or any(getattr(before, key) != getattr(stat, key) for key in
                                   ('st_size', 'st_mtime_ns', 'st_ctime_ns', 'st_ino', 'st_dev')):
        raise OSError('Exported file changed while it was being recorded')
    return {'path': path.relative_to(root).as_posix(), 'sha256': sha256, 'bytes': stat.st_size,
            'mtime_ns': stat.st_mtime_ns, 'ctime_ns': stat.st_ctime_ns,
            'inode': stat.st_ino, 'device': stat.st_dev}


# What each recorded file of an entry is: files[i]['role']. Entries written before roles existed
# have none; checks.file_role() tells them apart by extension.
ROLE_ARCHIVE, ROLE_STEP, ROLE_LINKED, ROLE_THUMBNAIL, ROLE_FILE = (
    'archive', 'step', 'archive_with_linked_parts', 'thumbnail', 'file')


def design_role(path):
    """The role of a file a design export wrote, from its path."""
    text = str(path).lower()
    if text.endswith(LINKED_SUFFIX.lower()):
        return ROLE_LINKED
    for suffix, role in DETAILS_SUFFIX_ROLE.items():
        if text.endswith(suffix):
            return role
    if text.endswith('.png'):
        return ROLE_THUMBNAIL
    return EXTRA_SUFFIX_ROLE.get(Path(text).suffix, ROLE_STEP if checks.is_step(text) else ROLE_ARCHIVE)


# The optional design formats (the dialog's "Also save designs as", --formats, the job's
# "design_formats"): file suffix -> role. Each is its own file beside the .f3d and STEP.
EXTRA_SUFFIX_ROLE = {'.igs': 'iges', '.sat': 'sat', '.smt': 'smt', '.stl': 'stl', '.3mf': '3mf',
                     '.obj': 'obj', '.usdz': 'usd', '.mtl': 'obj_material'}
# The readable details of a design (readable.py), asked for with details.
DETAILS_SUFFIX_ROLE = {'.details.json': 'details_json', '.details.html': 'details_html'}
DETAILS_ROLES = frozenset(DETAILS_SUFFIX_ROLE.values())
EXTRA_ROLES = frozenset(EXTRA_SUFFIX_ROLE.values()) | DETAILS_ROLES


def cloud_state(file):
    """(versionNumber, latestVersionNumber, dateModified) of a cloud file, read from the DataFile
    in hand (properties, nothing is listed or opened); None when they cannot be read."""
    try:
        return (file.versionNumber, getattr(file, 'latestVersionNumber', None), file.dateModified)
    except Exception:
        return None


ACCOUNT_CHANGED = ("A design's version or date in your Fusion account changed while it was exported "
                   "with its linked parts; the export stopped to be safe.")


# A design (or an earlier version) that Fusion closed on: "failed", with closed_fusion, how many times
# in a row. Once may be the person or a power cut, so it is only taken after everything else; from
# CLOSED_LEFT_OUT times on it is left out (Exporter.left_out).
CLOSED_LEFT_OUT = 2
CLOSED_ONCE = ('Fusion closed (or the computer stopped) while this %s was exported. The next export tries it '
               'again, after everything else.')
CLOSED_AGAIN = ('Fusion closed again while this %s was exported, so it is left out. Export it in Fusion with '
                'File > Export, or run again with --retry-drawings.')
LOST_KEPT = 500  # how many ids a run's lost_items holds at most


def drop_older_files(manifest):
    """Remove entries of another file's older versions saved where a newer version has been
    saved since (it replaced them on disk). Normally done as the newer one is saved; this
    covers a run that stopped before its manifest was saved."""
    newest = {}
    for entry in manifest['entries']:
        if entry.get('kind') == 'file' and entry.get('status') == 'done':
            for info in entry.get('files') or []:
                key = (entry.get('id'), info.get('path'))
                if key not in newest or entry.get('version', 0) > newest[key].get('version', 0):
                    newest[key] = entry
    keep = set(id(entry) for entry in newest.values())
    manifest['entries'] = [e for e in manifest['entries'] if not (
        e.get('kind') == 'file' and e.get('status') == 'done' and id(e) not in keep
        and any((e.get('id'), info.get('path')) in newest for info in e.get('files') or []))]


# A design entry's "step": absent when its STEP was written; STEP_OFF when the run did not ask for
# one; STEP_FAILED when Fusion would not write it (the .f3d stands; step_error says why).
STEP_OFF, STEP_FAILED = 'off', 'failed'
STEP_NOT_REQUESTED = 'STEP not requested'
STEP_FAILED_WARNING = 'Saved, but Fusion could not write its STEP file'
STEP_OFF_NOTE = 'STEP files were not requested for this export.'

# A design entry's "archive": absent when its .f3d was written; ARCHIVE_OFF when the run asked for
# the STEP only (a protocol job's formats ["step"], autorun.json's "archive": false): its files then
# hold the STEP and no archive. A design exported earlier with its .f3d keeps it (written again
# when exported again), and a STEP-only design is exported again by a run that wants the .f3d.
ARCHIVE_OFF = 'off'
ARCHIVE_NOT_REQUESTED = '.f3d not requested'
ARCHIVE_OFF_NOTE = 'Only STEP files were requested for this export: no .f3d files were written.'


# What happens to a design's older versions once its newest is in the folder and has been checked
# (the dialog's "Older versions of a design", the job's "older_versions"; Exporter.tidy_older_versions):
# OLDER_MOVE (the default) moves the files this export wrote for them into the "Older versions"
# folder (names.OLDER_FOLDER) at the top of the export folder, under the same relative path; their
# entries stay in the manifest with status MOVED, the date (moved) and where each file went
# (moved_files). OLDER_DELETE deletes those files; the entries get status REMOVED, the date
# (removed) and what was removed (removed_files). OLDER_KEEP leaves them beside the newest.
OLDER_MOVE, OLDER_KEEP, OLDER_DELETE = 'move', 'keep', 'delete'
OLDER_VERSIONS = (OLDER_MOVE, OLDER_KEEP, OLDER_DELETE)
REMOVED = 'removed'
MOVED = 'moved'
KEPT_CHANGED = 'kept: changed since it was exported'
KEPT_SHARED = 'kept: another item records the same file'
KEPT_OUTSIDE = 'kept: not inside the export folder'
KEPT_NOT_FILE = 'kept: not a plain file'


def older_versions_choice(value):
    """OLDER_MOVE, OLDER_KEEP, or OLDER_DELETE; anything else (a setting from a test build, a
    typo) is OLDER_MOVE, the default."""
    return value if isinstance(value, str) and value in OLDER_VERSIONS else OLDER_MOVE


# Earlier versions still in the account (the dialog's "Earlier versions in your account", the job's
# "cloud_versions"; Exporter.export_cloud_versions): CLOUD_OFF (the default), how many of the newest
# before the current one, or CLOUD_ALL. Each is an entry of its own kind, VERSION, with its files in
# the "Older versions" folder. Everything that handles a design's current version, or moves or
# deletes the older versions of an earlier export, looks at kind "design" only, so never at these.
CLOUD_OFF, CLOUD_ALL = 0, 'all'
VERSION = 'version'
DESIGN_KINDS = ('design', VERSION)  # what is written as an .f3d and a STEP


def is_cloud_versions(value):
    """Whether value is a valid number of earlier versions: CLOUD_ALL, or a whole number from 0."""
    return value == CLOUD_ALL or (isinstance(value, int) and not isinstance(value, bool) and value >= 0)


def cloud_versions_choice(value):
    """value when it is valid (is_cloud_versions); anything else is CLOUD_OFF, the default."""
    return value if is_cloud_versions(value) else CLOUD_OFF


def numbered(path, number):
    """path with " (number)" before its extension: "Part v3 (2).step"."""
    stem, extension = os.path.splitext(path.name)
    return path.with_name('%s (%d)%s' % (stem, number, extension))


def recorded_files(entry):
    """Every file a manifest entry records: its files, its thumbnail, and the .f3z built beside an
    assembly (f3z.py)."""
    infos = list(entry.get('files') or [])
    if (entry.get('thumbnail') or {}).get('path'):
        infos.append(entry['thumbnail'])
    if checks.bundle_info(entry) is not None:
        infos.append(entry['f3z'])
    return infos


def has_step(entry):
    """Whether a design entry is meant to record a STEP file (see STEP_OFF, STEP_FAILED)."""
    return entry.get('step') not in (STEP_OFF, STEP_FAILED)


def has_archive(entry):
    """Whether a design entry is meant to record its .f3d (see ARCHIVE_OFF)."""
    return entry.get('archive') != ARCHIVE_OFF


def complete(entry):
    """Whether a finished entry records the files its kind needs: another file one file; a
    design its archive (none when only its STEP was requested) and its STEP (none when it was not
    requested or Fusion would not write it; always one without the archive), plus at most a copy
    with linked parts, and any optional formats (EXTRA_ROLES). By role, and for entries written
    before roles existed by extension (checks.file_role), in any order."""
    files = entry.get('files') or []
    if entry.get('kind') == 'drawing':
        return any(f.get('role') in ('dxf', 'dwg', 'pdf') for f in files)
    if entry.get('kind') == 'electronics':
        return bool(entry.get('covered')) or any(f.get('role') in ELECTRONICS_PRIMARY for f in files)
    if entry.get('kind') == 'file':
        return len(files) == 1
    # Optional formats do not decide completeness: valid() checks the wanted ones separately.
    roles = [role for role in (checks.file_role(info) for info in files) if role not in EXTRA_ROLES]
    archives = 1 if has_archive(entry) else 0
    steps = 1 if has_step(entry) else 0
    if not archives and not steps:
        return False
    return (roles.count(ROLE_ARCHIVE) == archives and roles.count(ROLE_STEP) == steps
            and roles.count(ROLE_LINKED) <= archives and len(roles) == archives + steps + roles.count(ROLE_LINKED))


def link_paths(manifest):
    """The link map: on every design's references, path is the relative path of that linked
    design's exported archive in this folder (its newest exported version), or None when it is not
    exported here. Run at the end of every run, since a linked design is often exported after the
    assembly that uses it."""
    archives = checks.archive_paths(manifest)
    for entry in manifest.get('entries') or []:
        for reference in entry.get('references') or []:
            if isinstance(reference, dict):
                reference['path'] = archives.get(str(reference.get('id')))


def free_bytes(path):
    """Free space on the disk holding path (or its nearest existing parent), or None."""
    path = Path(path)
    for candidate in [path] + list(path.parents):
        # The long-path form first; a network share (\\\\server\\share) can refuse it, so then the
        # plain one.
        for form in dict.fromkeys((long_path(candidate), str(candidate))):
            try:
                return shutil.disk_usage(form).free
            except OSError:
                continue
    return None


DISK_FULL_TEXT = re.compile(r'no space left|disk (is )?full|not enough (disk )?space|insufficient (disk )?space',
                            re.IGNORECASE)


def disk_full(error):
    if isinstance(error, OSError) and (error.errno in (errno.ENOSPC, getattr(errno, 'EDQUOT', -1))
                                       or getattr(error, 'winerror', None) in (39, 112)):
        return True
    return bool(DISK_FULL_TEXT.search(str(error)))


EARLIEST_DATE = 946684800  # 2000-01-01: older "modified" dates are not real ones


def design_time(value, now=None):
    """Fusion's dateModified (a Unix timestamp in seconds) as a file time, or None when it is
    missing or implausible. A value in milliseconds is accepted too."""
    if isinstance(value, bool):
        return None
    try:
        seconds = float(value)
    except (TypeError, ValueError):
        return None
    if seconds != seconds:  # NaN
        return None
    if seconds > 1e11:
        seconds /= 1000.0
    latest = (time.time() if now is None else now) + 86400
    return seconds if EARLIEST_DATE <= seconds <= latest else None


def date_modified(file):
    """A cloud file's dateModified as Fusion gives it, or None when it cannot be read: a date alone
    never stops a run."""
    try:
        return call('listing', getattr, file, 'dateModified', None)
    except Exception:
        return None


def web_url(file):
    """Fusion's own link to a cloud file in the browser (DataFile.fusionWebURL), or None."""
    try:
        return hand.web_url(call('listing', getattr, file, 'fusionWebURL', None))
    except Exception:
        return None


LINKS_UNREADABLE = 'Links to other designs could not be read; the design itself was exported.'


def reference_facts(file, problems=None):
    """has_references and references_out_of_date of a cloud file: DataFile properties
    (hasChildReferences, hasOutofDateChildReferences), read where they are, without listing
    anything. A property this Fusion lacks, or one that cannot be read, is None (unknown).
    Reading them can raise on real Fusion ("2 : InternalValidationError : status.isOk() &&
    relationships"); the error text is added to problems (a list) when given, never raised."""
    facts = {}
    for key, member in (('has_references', 'hasChildReferences'),
                        ('references_out_of_date', 'hasOutofDateChildReferences')):
        try:
            value = call('references', getattr, file, member, None)
            facts[key] = None if value is None else bool(value)
        except Exception as error:
            facts[key] = None
            if problems is not None:
                problems.append(str(error) or type(error).__name__)
    return facts


def link_reason(count):
    """The plain failure reason of a design with links that could not be opened or exported."""
    if count:
        return 'A linked design is missing or cannot be opened (%d link%s).' % (count, '' if count == 1 else 's')
    return 'A linked design is missing or cannot be opened.'


class Trouble(Exception):
    """A problem that stops the whole run (not just one design). error is the text of the error
    that caused it (or None): never the exception object, whose traceback would keep the frames
    it passed through alive, with the Fusion documents and designs in their variables."""
    def __init__(self, code, reason, error=None):
        super().__init__(reason)
        self.code, self.reason = code, reason
        self.error = None if error is None else (str(error) or type(error).__name__)


def forget_frames(error):
    """Drop the variables of the finished frames an exception passed through (the Fusion document,
    design, and export manager of a failed export among them), so that nothing that still holds the
    exception for a moment keeps them alive. The frame running now is left as it is."""
    try:
        traceback.clear_frames(error.__traceback__)
    except Exception:
        pass


def atomic_write(path, value):
    temporary = Path(str(path) + '.tmp')
    try:
        with open(long_path(temporary), 'w', encoding='utf-8') as stream:
            # One write: json.dump would call write() for every small piece of a large manifest.
            stream.write(json.dumps(value, ensure_ascii=False, indent=2) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        replace_manifest(temporary, path)
    except BaseException:
        try:
            os.unlink(long_path(temporary))
        except OSError:
            pass
        raise


def replace_manifest(temporary, path):
    for attempt in range(6):
        try:
            os.replace(long_path(temporary), long_path(path))
            break
        except PermissionError:
            if attempt == 5:
                raise
            time.sleep(0.05 * (attempt + 1))


class Exporter:
    def __init__(self, output, adapter, error_callback=None):
        # Absolute, never resolved: a mapped drive (X:) keeps its letter in the manifest, the
        # report's paths and the summary (resolve() turned it into its \\\\server\\share path).
        self.root = Path(absolute_path(output))
        watch_output(self.root)
        problem = output_root_problem(self.root, sys.platform)
        if problem:
            raise ValueError(problem)
        try:
            os.makedirs(long_path(self.root), exist_ok=True)
        except OSError as error:
            raise ValueError('The output folder cannot be created: %s (%s)' % (self.root, error.strerror or error))
        if not os.path.isdir(long_path(self.root)):
            raise ValueError('The output folder is not a folder: %s' % self.root)
        self.adapter = adapter
        # Fusion writes to short paths here; the files are then moved to their final names.
        self.staging = Staging(self.root)
        try:
            adapter.staging = self.staging
        except AttributeError:
            pass
        self.error_callback = error_callback
        self.last_error = None
        self.platform = sys.platform
        self.manifest_path = self.root / 'manifest.json'
        self.manifest = {'schema': SCHEMA, 'runs': [], 'entries': []}
        self.upgraded = False  # this run opened a folder written by version 0.2 (schema 1)
        try:
            manifest_stream = open(long_path(self.manifest_path), encoding='utf-8')
        except FileNotFoundError:
            manifest_stream = None
        # An inaccessible manifest is not a new export: keep its recorded ownership intact.
        if manifest_stream is not None:
            try:
                with manifest_stream as stream:
                    loaded = json.loads(stream.read())
                if (not isinstance(loaded, dict) or
                        not isinstance(loaded.get('entries'), list) or
                        not isinstance(loaded.get('runs'), list) or
                        any(not isinstance(e, dict) or not isinstance(e.get('key'), str)
                            for e in loaded['entries']) or
                        any(not isinstance(r, dict) for r in loaded['runs'])):
                    raise ValueError('Invalid manifest shape')
            except (ValueError, UnicodeError):
                # Preserve the exact damaged bytes before a later save replaces the file.
                backup = str(self.manifest_path) + '.damaged-' + uuid.uuid4().hex
                shutil.copyfile(long_path(self.manifest_path), long_path(backup))
                loaded = self.manifest
                recovered_ok = False
                try:
                    with open(long_path(str(self.manifest_path) + '.recovery'), encoding='utf-8') as stream:
                        recovered = json.load(stream)
                    if (isinstance(recovered, dict) and isinstance(recovered.get('entries'), list)
                            and isinstance(recovered.get('runs'), list)
                            and all(isinstance(e, dict) and isinstance(e.get('key'), str)
                                    for e in recovered['entries'])):
                        loaded = recovered
                        recovered_ok = True
                except (OSError, ValueError):
                    pass
                if not recovered_ok and not Journal(self.root / 'manifest.journal').read():
                    raise
            loaded = checks.newer_recovery(self.root, loaded)
            if loaded.get('schema') not in (1, SCHEMA):
                raise ValueError('Unsupported manifest schema')
            checks.check_schema(loaded)
            self.manifest = loaded
            # Schema 1 entries keep their (shortened, hashed) files; new exports use real names,
            # so such a folder holds both layouts (the report says so: older_layout).
            if self.manifest.get('schema') == 1:
                self.manifest['older_layout'] = True
                self.upgraded = True
            self.manifest['schema'] = SCHEMA
        # Items finished after the last full save (the previous run stopped without one).
        self.journal = Journal(self.root / 'manifest.journal')
        self.replayed = replay(self.manifest, self.journal.read(log=self.log))
        if self.journal.opened is not None:
            replay(self.manifest, [self.journal.opened])
            self.log('Fusion closed, or the computer stopped, while exporting ' + self.journal.opened['key'])
        self.closed = {}  # (cloud id, version) -> the entry of a design that Fusion closed on
        self.lost_items = {}  # ids of items that could be read when listed, but not at their turn
        drop_older_files(self.manifest)
        self.names = Names()
        # Who may write where: relative path -> ids of the cloud files that hold it (recorded in
        # the manifest, or claimed by an item in this run). A file on disk that no item holds
        # (the user's own, or left by a run that stopped before recording it) is never written over.
        self.holders = {}
        self.disk_names = {}  # portable aliases present before allocating in each directory
        for entry in self.manifest['entries']:
            self.names.remember(entry)
            self.hold(entry)
            # Files an interrupted move or rename already put at their new path are this entry's too.
            self.hold(entry, [item['target'] for item in (entry.get('move_plan') or {}).get('files', [])]
                      + list((entry.get('rename_pending') or {}).get('moves', {}).values()))
        self.saves = 0          # full manifest.json writes, for checking the cost
        self.unsaved = 0        # finished items only in the journal so far
        self.saved_at = time.monotonic()
        self.clock = time.monotonic
        self.shown_step = None  # what progress.json holds; None before this run wrote it
        self.on_locked = None   # called once the folder is this run's (resume.py)
        self.designs_expected = None  # how many designs the selection holds, when the inventory says
        self.phases = Phases()  # where each design's time went (export.log "timing" lines)
        self.refreshed = False  # set by valid(): an entry's file times were just recorded
        self.drawings = False
        self.design_formats = []
        self.readable_details = False
        self.drawing_formats = ['dxf', 'dwg', 'pdf']
        self.retry_drawings = False
        self.electronics = False
        self.retry_electronics = False
        # List everything first, then export the designs changed most recently first (newest_first).
        self.recent_first = False
        self.other_files = True
        # Also write each design's STEP (the dialog's box, the job's "step"); set by run().
        self.step = True
        # Write each design's .f3d (False: the STEP only, a job's formats ["step"]); set by run().
        self.archive = True
        # Testing only, off (None) by default: the recipe (LINK_RECIPES) for the experimental
        # second archive of an assembly with its linked parts included (FusionAdapter.linked_copy).
        # Set by run() from LINKED_COPIES_ENV or the job's "experiment_linked_copies".
        self.linked_copies = None
        # What happens to each design's older versions once its newest is in the folder
        # (OLDER_VERSIONS; the dialog's choice, the job's "older_versions"); set by run().
        self.older_versions = OLDER_MOVE
        # How many earlier versions of each design to export from the account, after every current
        # one (CLOUD_OFF, a number, or CLOUD_ALL; the job's "cloud_versions"); set by run().
        self.cloud_versions = CLOUD_OFF
        self._older_index = None
        self._versions_by_id = None
        self._older_resolved = {}
        # Set when the account guard (export_checked) saw a design change in the account.
        self.alarm = None
        # Fusion's CAM API (adsk.cam) for the tool libraries; None imports it when they are
        # exported (toollibs.load_cam). Tests set a fake.
        self.cam = None
        # Fusion's memory, sampled between items (memory.sample inside Fusion; tests set a fake).
        self.memory_sampler = memory.sample if inside_fusion() else None
        # False switches the memory guard off for this exporter (a job's "memory_guard": false);
        # MEMORY_GUARD_ENV and settings.json can switch it off too (memory_guard_enabled).
        self.memory_guard = True
        self.memory_clock = time.monotonic
        self.gaps = EarlierGaps(self.manifest)  # what earlier runs missed, until this one looks there
        self.run_info = {'started': now(), 'finished': None, 'cancelled': False, 'canceled': False}
        if self.upgraded:
            self.run_info['upgraded_schema'] = 1
        self.manifest['runs'].append(self.run_info)

    def save(self):
        """Rewrite manifest.json in full (with schema_id and exporter: checks.stamped), then empty
        the journal it now contains."""
        self.manifest['checkpoint'] = self.manifest.get('checkpoint', 0) + 1
        self.manifest['earlier_gaps'] = list(self.gaps.records.values())
        if not self.manifest['earlier_gaps']:
            del self.manifest['earlier_gaps']
        self.run_info['lost_items'] = list(self.lost_items)[-LOST_KEPT:]
        if not self.run_info['lost_items']:
            del self.run_info['lost_items']
        atomic_write(self.manifest_path, checks.stamped(self.manifest))
        recovery = str(self.manifest_path) + '.recovery'
        temporary = recovery + '.tmp'
        shutil.copyfile(long_path(self.manifest_path), long_path(temporary))
        with open(long_path(temporary), 'r+b') as stream:  # Windows: fsync needs write access
            os.fsync(stream.fileno())
        replace_manifest(temporary, recovery)
        self.journal.clear()
        self.saves += 1
        self.unsaved = 0
        self.saved_at = self.clock()

    def record(self, entry):
        """A finished item: one journal line now, a full save only every so often."""
        if self._older_index is not None:
            self.index_older_entry(entry)
        if self._versions_by_id is not None:
            self.index_version(entry)
        self.journal.append(entry)
        self.unsaved += 1
        if self.unsaved >= SAVE_EVERY_ITEMS or self.clock() - self.saved_at >= SAVE_EVERY_SECONDS:
            self.save()

    def log(self, message):
        try:
            with open(long_path(self.root / 'export.log'), 'a', encoding='utf-8') as stream:
                stream.write(now() + ' ' + message.replace('\n', ' ') + '\n')
        except OSError:
            pass  # the log is a convenience; a missing or full disk is caught where it matters

    def trouble(self, error):
        """A Trouble when error (or the state of the output folder) means no design can be
        written now: disk full, output folder gone, or read-only. None for a single bad design."""
        if disk_full(error):
            return Trouble('disk_full', 'The disk is full.', error)
        if not os.path.isdir(long_path(self.root)):
            return Trouble('output_missing', 'The output folder is gone (disconnected drive?): '
                           + str(self.root), error)
        if isinstance(error, OSError) and (error.errno in
                {getattr(errno, code) for code in ('EIO', 'ENETDOWN', 'ENETUNREACH', 'ESTALE', 'ENOTCONN')
                 if hasattr(errno, code)}
                or getattr(error, 'winerror', None) in (53, 64, 67, 121, 1231)):
            return Trouble('output_unwritable', 'The output connection failed; reconnect and resume.', error)
        probe = self.root / '.write-check'
        try:
            with open(long_path(probe), 'wb') as stream:
                stream.write(b'x')
            os.unlink(long_path(probe))
        except OSError as problem:
            if disk_full(problem):
                return Trouble('disk_full', 'The disk is full.', error)
            return Trouble('output_unwritable', 'The output folder cannot be written: ' + str(problem), error)
        free = free_bytes(self.root)
        if free is not None and free < FULL_BYTES:
            return Trouble('disk_full', 'The disk is full (%d MB free).' % (free >> 20), error)
        return None

    def valid(self, entry):
        """Whether a finished entry's files are still there unchanged. The fast check: the
        size, modified and change time and file identity recorded at export. A file where any
        of these differs (or an entry from before times were recorded) is hashed instead, and on
        a match the new facts are recorded, so it is hashed only once; self.refreshed then says
        the entry changed. Full hashing of everything is checks.check_folder ("Check this
        folder")."""
        self.refreshed = False
        if entry.get('kind') == 'drawing' and not set(self.drawing_formats).issubset({f.get('role') for f in entry.get('files', [])}):
            return False
        # A wanted optional format counts as handled when its file is there, when this Fusion has
        # no such export, or when Fusion would not write it (its license refused it, or it wrote
        # nothing): such a design is not opened again only for that format; the format is tried
        # again whenever the design is exported again (a newer version, or another format chosen).
        if entry.get('kind') == 'electronics' and not entry.get('covered') and not set(
                ELECTRONICS_FORMATS.get(str(entry.get('extension') or ''), ())).issubset(
                {f.get('role') for f in entry.get('files', [])} | set(entry.get('format_errors') or {})):
            return False
        if entry.get('kind', 'design') == 'design' and not set(self.design_formats).issubset(
                {f.get('role') for f in entry.get('files', [])} | set(entry.get('unavailable_formats') or [])
                | set(entry.get('format_errors') or {})):
            return False
        # The readable details need no license and no Fusion export: when they are not there, saving
        # them went wrong once, so the design is opened again for them.
        if self.readable_details and entry.get('kind', 'design') == 'design' and not DETAILS_ROLES.issubset(
                {f.get('role') for f in entry.get('files', [])}):
            return False
        if entry.get('status') != 'done' or not complete(entry):
            return False
        if self.step and entry.get('kind', 'design') in DESIGN_KINDS and not has_step(entry):
            return False  # its STEP is wanted now (not requested then, or Fusion would not write it)
        if self.archive and entry.get('kind', 'design') in DESIGN_KINDS and not has_archive(entry):
            return False  # its .f3d is wanted now (only its STEP was requested then)
        copy = entry.get('linked_copy') or {}
        if self.linked_copies and copy.get('retry'):
            return False  # the experimental copy was left out for now (the design was open)
        try:
            for expected in entry['files']:
                # normpath, not resolve(): no file-system call, so long Windows paths are fine.
                path = Path(os.path.normpath(str(self.root / expected['path'])))
                if not path.is_relative_to(self.root):
                    return False
                stat = os.stat(long_path(path))
                if unavailable_file(stat) or stat.st_size != expected.get('bytes'):
                    return False
                identity = dict(mtime_ns=stat.st_mtime_ns, ctime_ns=stat.st_ctime_ns,
                                inode=stat.st_ino, device=stat.st_dev)
                if all(expected.get(key) == value for key, value in identity.items()):
                    continue
                if (expected.get('mtime_ns') == stat.st_mtime_ns
                        and not any(key in expected for key in ('ctime_ns', 'inode', 'device'))):
                    # Recorded before identity was kept: trust size and time as before (no
                    # rehash of a whole old export), and keep the identity from now on.
                    expected.update(identity)
                    self.refreshed = True
                    continue
                if checks.file_sha256(path) != expected.get('sha256'):
                    return False
                expected.update(identity)
                self.refreshed = True
            return True
        except (OSError, ValueError):
            return False

    def set_times(self, paths, file):
        """Give exported files the design's modified date, as a file browser shows it. Done
        before the files are recorded, so the recorded time (the fast check on resume) is this
        one. A bad date or a file system that refuses leaves the time of writing."""
        when = design_time(date_modified(file))
        if when is None:
            return
        for path in paths:
            try:
                os.utime(long_path(path), (when, when))
            except (OSError, ValueError, OverflowError) as error:
                self.log('could not set a file time: ' + str(error))
                return

    def segments(self, hub, project, folders):
        """[(cleaned name, identity), ...] from the output root to an item's folder."""
        ids = getattr(folders, 'ids', None) or [None] * len(folders)
        limit = self.name_limit
        segments = [(clean(hub.name, limit), 'hub:' + str(hub.id)),
                    (clean(project.name, limit), 'project:' + str(project.id))]
        for index, (name, identity) in enumerate(zip(folders, ids)):
            segments.append((clean(name, limit), 'folder:' + identity if identity is not None else
                             'path:' + json.dumps([str(project.id)] + list(folders[:index + 1]), ensure_ascii=False)))
        return segments

    def placed(self, hub, project, folders, base, suffixes):
        """(segments, base) an item is claimed under: its real folders and name, or on Windows a
        shorter form when its path would be too long for Explorer (names.compact)."""
        segments = self.segments(hub, project, folders)
        if self.platform != 'win32':
            return segments, base
        return compact(segments, base, self.ending_room(suffixes), self.root, 2)

    @staticmethod
    def ending_room(suffixes):
        """Characters to keep free after a base name for its longest ending; a version is counted
        with at least three digits, so that a design does not change folders at v10 or v100."""
        endings = [re.sub(r'^ v(\d{1,2})(?!\d)', ' v999', suffix) for suffix in suffixes
                   if not suffix.endswith(LINKED_SUFFIX)]
        return max([len(ending) for ending in endings] or [0])

    def needs_shorter_path(self, entry, hub, project, folders, file):
        """Whether a design saved by an earlier version of this add-in has a path too long for
        Explorer and there is a shorter one for it now."""
        if self.platform != 'win32' or not entry.get('long_path') or not entry.get('location'):
            return False
        segments, _ = self.placed(hub, project, folders, clean(file.name, self.name_limit),
                                  design_suffixes(file.versionNumber))
        return [identity for _, identity in segments] != entry.get('identities')

    def short_directory(self, hub, project, folders):
        """The folder of the layout of schema 1: 12 ASCII characters and a hash per name."""
        def segment(obj):
            return sanitize(obj.name, 12) + '~' + digest(str(obj.id))[:8]
        directory = self.root / segment(hub) / segment(project)
        if folders:
            directory /= 'folders~' + digest(json.dumps([str(project.id)] + list(folders), ensure_ascii=False))[:16]
        return directory

    def make_directory(self, directory):
        """True when the folder exists now; False when it cannot be created (the item then goes to
        the shortened layout). Raises when the output folder as a whole is unusable."""
        try:
            os.makedirs(long_path(directory), exist_ok=True)
            return True
        except OSError as error:
            if self.trouble(error) is not None:
                raise
            self.log('cannot create a folder, using the shortened layout: ' + str(error))
            return False

    @property
    def name_limit(self):
        """Characters in one folder or file name. Shorter on Windows, so that typical layouts
        stay under its 260-character paths, which Explorer and many programs still need."""
        return WINDOWS_NAME_LIMIT if self.platform == 'win32' else NAME_LIMIT

    def show_step(self, value):
        """The step Fusion is in, for `autorun.py status` (progress.json; {} between designs).
        Best effort: a file that cannot be written (a reader has it open on Windows) never fails
        a design, and nothing is written when nothing changed (reruns pass thousands of items)."""
        if value == self.shown_step:
            return
        try:
            with open(long_path(self.root / 'progress.json'), 'w', encoding='utf-8') as stream:
                json.dump(value, stream)
            self.shown_step = value
        except OSError:
            self.shown_step = None

    def mark_long_path(self, entry):
        """On Windows, long_path: true on an entry with a file whose full path is over 259
        characters: it is written (with the long-path prefix), but Explorer, many programs, and
        Fusion's own Open cannot use it. The report lists such items."""
        entry.pop('long_path', None)
        if self.platform != 'win32':
            return
        infos = list(entry.get('files') or []) + [entry.get('thumbnail') or {}]
        if any(info.get('path') and windows_length(self.root / info['path']) > WINDOWS_LIMIT for info in infos):
            entry['long_path'] = True

    def hold(self, entry, paths=None):
        """Record that entry's cloud file holds these relative paths (default: its recorded files
        and thumbnail)."""
        if paths is None:
            paths = [info.get('path') for info in recorded_files(entry)]
        for path in paths:
            if path:
                self.holders.setdefault(fold(path), set()).add(str(entry.get('id')))

    def free(self, location, name, file_id, owned=()):
        """Whether the item with this cloud id may write location/name: nothing is there, or what
        is there is its own (an earlier version, an earlier attempt, its record before this run)."""
        relative = location + '/' + name if location else name
        if location not in self.disk_names:
            try:
                existing = os.listdir(long_path(self.root / location))
            except OSError:  # missing, or a path the system cannot list (too long): as lexists below
                existing = []
            aliases = {}
            for existing_name in existing:
                # macOS lists NFD spellings even for paths recorded from Fusion in NFC.
                # Compare ownership in NFC too; leave the files themselves untouched.
                aliases.setdefault(fold(existing_name), []).append(unicodedata.normalize('NFC', existing_name))
            self.disk_names[location] = aliases
        spellings = self.disk_names[location].get(fold(name), ())
        for existing_name in spellings:
            existing = location + '/' + existing_name if location else existing_name
            if existing not in owned and str(file_id) not in self.holders.get(fold(existing), ()):
                return False
        if spellings:
            # Every spelling on disk is its own: a rename in letter case only is that same file.
            return True
        if relative in owned or str(file_id) in self.holders.get(fold(relative), ()):
            return True
        return not os.path.lexists(long_path(self.root / relative))

    def prepare_names(self, hub, project, folders, file):
        """Reserve paths deterministically without changing export or cancellation order. hub, project,
        and file hold facts read already (Place, FileFacts): nothing here asks Fusion."""
        if project is None:
            self.names.claim('', clean(hub.name, self.name_limit), 'hub:' + str(hub.id))
            return
        if file is None:
            self.names.directory(self.segments(hub, project, folders))
        elif self.item_kind(file) == 'design':
            suffixes = design_suffixes(file.versionNumber)
            self.claim_names(*self.placed(hub, project, folders, clean(file.name, self.name_limit), suffixes),
                             suffixes, file, ())
        elif self.item_kind(file) == 'electronics' and ELECTRONICS_FORMATS[extension_of(file)]:
            suffixes = self.suffixes(file, ' v' + str(int(file.versionNumber)))
            self.claim_names(*self.placed(hub, project, folders, clean(file.name, self.name_limit), suffixes),
                             suffixes, file, ())
        elif self.item_kind(file) == 'file':
            name, extension = file_name_parts(file)
            suffix = '.' + extension if extension else ''
            self.claim_names(*self.placed(hub, project, folders, clean(name, self.name_limit - len(suffix)),
                                          [suffix]), [suffix], file, ())

    def claim_names(self, segments, base, suffixes, file, owned):
        """(relative directory parts, base) for an item: its folder, and a base name whose
        files (base + each suffix) are free for it in the folder's single namespace of full
        names, wherever they come from (designs, thumbnails, other files). The paths are then
        held for this item, so a second attempt writes them again."""
        parts = self.names.directory(segments)
        location = '/'.join(parts)
        base = self.names.claim_group(location, base, suffixes, 'file:' + str(file.id),
                                      free=lambda name: self.free(location, name, file.id, owned))
        self.hold(dict(id=str(file.id)), [location + '/' + base + suffix for suffix in suffixes])
        return parts, base

    def suffixes(self, file, version):
        """The endings an item's files can have after its stem (its name is claimed with them)."""
        if is_drawing(file):
            return [version + '.' + fmt for fmt in ('dxf', 'dwg', 'pdf', 'png')]
        if is_electronics(file):
            return [version + electronics_ending(extension_of(file), fmt) for fmt in ELECTRONICS_FORMATS[extension_of(file)]]
        return design_suffixes(file.versionNumber)

    def destination(self, hub, project, folders, file, short=False, owned=()):
        """Where a design goes: (stem path without extension, facts for its manifest entry).

        Real names: <hub>/<project>/<folders...>/<design> v<version>, made portable by
        names.clean, with a "~1a2b" suffix only where two items would share a name (on Windows in
        fewer, shorter folders where the path would be too long for Explorer: placed). When that
        path is too long for this system, cannot be created, or short is set, the design goes
        to the shortened layout of earlier versions instead, recorded as shortened: true."""
        version = ' v' + str(int(file.versionNumber))
        if not short:
            suffixes = self.suffixes(file, version)
            segments, base = self.placed(hub, project, folders, clean(file.name, self.name_limit), suffixes)
            parts, base = self.claim_names(segments, base, suffixes, file, owned)
            directory = self.root.joinpath(*parts)
            stem = directory / (base + version)
            facts = dict(location='/'.join(parts), identities=[identity for _, identity in segments],
                         base=base, shortened=False)
            if not too_long(str(stem) + self.longest_suffix(), self.platform) and self.make_directory(directory):
                return stem, facts
        directory = self.short_directory(hub, project, folders)
        stem = directory / (sanitize(file.name, 12) + '~' + digest(str(file.id))[:24] + version)
        if too_long(str(stem) + self.longest_suffix(), self.platform):
            raise ValueError('The export path is too long even when shortened; choose a shorter output folder.')
        os.makedirs(long_path(directory), exist_ok=True)
        return stem, dict(location=None, identities=None, base=None, shortened=True)

    def file_destination(self, hub, project, folders, file, owned=()):
        """Where another file (not a design) goes: (path, facts for its manifest entry). It keeps
        its own name and extension, "<name>.<extension>", in the same layout as designs; the
        "~1a2b" suffix, where needed, goes before the extension. A newer version of the file
        replaces the older one at the same path."""
        name, extension = file_name_parts(file)
        suffix = '.' + extension if extension else ''
        identity = 'file:' + str(file.id)
        segments, base = self.placed(hub, project, folders, clean(name, self.name_limit - len(suffix)), [suffix])
        parts, base = self.claim_names(segments, base, [suffix], file, owned)
        location = '/'.join(parts)
        directory = self.root.joinpath(*parts)
        target = directory / (base + suffix)
        facts = dict(location=location, identities=[identity for _, identity in segments], base=base,
                     extension=extension, shortened=False)
        if not too_long(str(target), self.platform) and self.make_directory(directory):
            return target, facts
        directory = self.short_directory(hub, project, folders)
        target = directory / (sanitize(name, 12) + '~' + digest(str(file.id))[:24] + sanitize(suffix, 16))
        if too_long(str(target), self.platform):
            raise ValueError('The export path is too long even when shortened; choose a shorter output folder.')
        os.makedirs(long_path(directory), exist_ok=True)
        return target, dict(location=None, identities=None, base=None, extension=extension, shortened=True)

    def forget_positions(self):
        """Drop the indexes over manifest['entries'] after changing that list in another way."""
        self.__dict__.pop('_entry_positions', None)
        self.__dict__.pop('_file_versions', None)

    def entry_positions(self):
        """Build the position index once; replacement keeps each existing slot."""
        if not hasattr(self, '_entry_positions'):
            self._entry_positions = {id(e): i for i, e in enumerate(self.manifest['entries'])}
        return self._entry_positions

    def replace_entry(self, old, entry):
        positions = self.entry_positions()
        position = positions.pop(id(old))
        self.manifest['entries'][position] = entry
        positions[id(entry)] = position
        if hasattr(self, '_file_versions') and old.get('kind') == 'file':
            known = self._file_versions.get(old.get('id'), [])
            known[:] = [entry if item is old else item for item in known]

    def drop_replaced(self, entry, entries):
        """Forget overwritten other files, looking only at versions of the same file."""
        if not hasattr(self, '_file_versions'):
            self._file_versions = {}
            for old in self.manifest['entries']:
                if old.get('kind') == 'file':
                    self._file_versions.setdefault(old.get('id'), []).append(old)
        known = self._file_versions.setdefault(entry['id'], [])
        paths = {info['path'] for info in entry['files']}
        replaced = [old for old in known if old is not entry and
                    {i.get('path') for i in old.get('files') or []} & paths]
        manifest_entries = self.manifest['entries']
        if len(replaced) == 1 and manifest_entries[-1] is entry:
            # The new version was just appended: reuse the old slot without shifting the list.
            positions = self.entry_positions()
            positions.pop(id(manifest_entries.pop()), None)
            self.replace_entry(replaced[0], entry)
        elif replaced:
            gone = {id(old) for old in replaced}
            manifest_entries[:] = [old for old in manifest_entries if id(old) not in gone]
            self.__dict__.pop('_entry_positions', None)
        for old in replaced:
            entries.pop(old['key'], None)
        gone = {id(old) for old in replaced}
        self._file_versions[entry['id']] = [old for old in known if id(old) not in gone and old is not entry] + [entry]

    def run(self, data, cancelled=lambda: False, progress=lambda state: None, limit=None, selection=None,
            on_trouble=None, other_files=True, linked_copies=None, step=True, older_versions=OLDER_MOVE,
            tool_libraries=False, designs=True, f3z_bundles=False, archive=True, design_formats=None, details=False,
            cloud_versions=CLOUD_OFF):
        """Export as designs are found: each folder is listed, its designs exported, then the next.

        tool_libraries: first, before any design, save the user's CAM tool libraries (toollibs.py:
        one .json file each in "Tool libraries", recorded in manifest["tool_libraries"], this run's
        tally in run_info["tool_libraries"]). Off unless asked for: the dialog and the job ask for
        it by default. A Fusion whose CAM API is missing or fails gives a warning there, never a
        failed run. designs: False exports no designs or other files at all (only the tool
        libraries: the command line's --tool-libraries-only).

        limit: stop once this many designs were exported in this run (designs already up to
        date, failures, and other files do not count, nor does a version that an earlier run
        exported already: one whose STEP Fusion refuses is exported again in every run). Other
        files are saved in every folder visited until then, including the rest of the folder in
        which the limit was reached; its remaining designs, and every later folder, are left for
        the next run.

        self.recent_first (off by default): list everything first, then export the designs changed
        most recently first, whatever their folder, project, or hub, and the other files after them
        (newest_first). With limit the run stops at the Nth design; other files are left for the next run.

        progress(state) is called while listing and before each item, with a dict:
        phase ('listing' or 'design') plus project and projects (position among the chosen projects),
        project_name, path (folder names), design (items found so far: designs and other files),
        name, id (its cloud id) and kind ('design', or 'file' for another file); also
        folder_files (the current folder's file count, or None when not known), folder_item
        (position of this design in that folder), counts (a copy of the run's counts so far),
        elapsed (seconds since the run started) and seconds_per_design (average time of the
        designs opened so far, not counting those already up to date; None before the first).

        When the run cannot go on (disk full, output folder gone, or FAILURES_IN_A_ROW designs
        failing in a row, as when offline or signed out; see FAILURES_IN_A_ROW for what counts),
        on_trouble(reason, last_error) is
        asked: 'retry' carries on (designs failed so far are retried on the next run), anything
        else stops. Without on_trouble it stops. run_info['stopped_reason'] then says why.

        other_files: also save the files that are not designs (PDFs, uploads) as Fusion hands
        them out; when false they are skipped as "Not a Fusion design".

        step: also write each design's STEP (on by default). Off, a design gets its .f3d only and
        its entry records step: "off"; a later run with it on re-exports those designs to add the
        STEP. A design exported with its STEP stays up to date in a run with it off (nothing is
        deleted).

        archive: also write each design's .f3d (on by default). Off (the STEP only; step must then
        be on), a design gets its STEP and thumbnail, its entry records archive: "off", and a STEP
        Fusion would not write fails the design. A design exported earlier with its .f3d stays up
        to date (and gets its .f3d again when it is exported again); a run with it on re-exports
        the STEP-only designs to add the .f3d.

        older_versions: what happens to the files this export recorded for a design's older
        versions once its newest is in the folder (exported now or already up to date): OLDER_MOVE
        (the default) moves them into the "Older versions" folder, OLDER_DELETE deletes them,
        OLDER_KEEP leaves them where they are. See tidy_older_versions for exactly which files.
        Only OLDER_DELETE ever deletes a file the export saved.

        cloud_versions: also export earlier versions of each design that are still in the account:
        CLOUD_OFF (the default), the N newest before the current one, or CLOUD_ALL. Only once every
        design of the selection had its turn at its current version; not at all in a run that was
        canceled, stopped, or reached its limit before that. OLDER_DELETE is then OLDER_MOVE, so
        that no saved version goes before its copy from the account is there. See
        export_cloud_versions.

        linked_copies: testing only, off by default. None reads LINKED_COPIES_ENV from this
        process's environment; a recipe name or a job's value (link_recipe) switches it on, False
        off. When on, a design with linked components also gets an experimental second archive
        with its links removed in memory (FusionAdapter.linked_copy). A design whose account
        version or date changes meanwhile (which must never happen) stops the run at once,
        without asking on_trouble: stopped_code 'account_changed'.

        f3z_bundles: at the end of the run (unless it was canceled or stopped), build an .f3z
        beside each assembly's .f3d from the .f3d files in the folder (f3z.py; run_info["f3z"] is
        the tally). Off unless asked for. The files Fusion wrote are never changed.

        Drawings (.f2d) are never opened: they are recorded as unsupported (DRAWING_REASON).

        The output folder is locked (export.lock) for the run: FolderBusy is raised when another
        export is using it.
        """
        self.readable_details = details
        if design_formats is not None:
            self.design_formats = list(design_formats)
        if not archive and not step:
            raise ValueError('Each design needs its .f3d, its STEP, or both formats.')
        self.archive = bool(archive)
        self.cloud_versions = cloud_versions_choice(cloud_versions)
        lock = FolderLock(self.root)
        lock.acquire()
        try:
            if self.on_locked is not None:
                self.on_locked()
            return self._run(data, cancelled, progress, limit, selection, on_trouble, other_files, linked_copies,
                             step, older_versions, tool_libraries, designs, f3z_bundles)
        finally:
            lock.release()

    def _run(self, data, cancelled, progress, limit, selection, on_trouble, other_files, linked_copies=None,
             step=True, older_versions=OLDER_MOVE, tool_libraries=False, designs=True, f3z_bundles=False):
        self._move_index = None
        self._move_references = None
        self._older_index = None
        self._versions_by_id = None
        self.forget_positions()
        self._older_resolved = {}
        self.drawing_cancelled = cancelled
        self.adapter.design_cancelled = cancelled
        self.drawing_timeouts = 0
        self.electronics_timeouts = 0
        self.other_files = bool(other_files)
        self.run_info['f3z_bundles'] = bool(f3z_bundles) and bool(designs)
        self.step = bool(step)
        self.older_versions = older_versions_choice(older_versions)
        if self.older_versions == OLDER_DELETE and self.cloud_versions != CLOUD_OFF:
            # Asked for the versions in the account too: deleting a saved one first could lose it
            # for good, when the account no longer has it or Fusion cannot open it.
            self.older_versions = OLDER_MOVE
        self.run_info['older_versions'] = self.older_versions
        if self.older_versions != OLDER_KEEP:
            self.run_info[MOVED if self.older_versions == OLDER_MOVE else REMOVED] = \
                dict(versions=0, files=0, kept=0, errors=0)
        self.linked_copies = linked_copies_experiment() if linked_copies is None else link_recipe(linked_copies)
        self.run_info.update(other_files=self.other_files, step=self.step, archive=self.archive,
                             drawing_formats=list(self.drawing_formats))
        if self.recent_first:
            self.run_info['recent_first'] = True
        if self.cloud_versions != CLOUD_OFF:
            self.run_info['cloud_versions'] = self.cloud_versions
        if not designs:
            self.run_info['designs'] = False
        if self.linked_copies:
            self.run_info['experiment_linked_copies'] = self.linked_copies
            self.log('experiment: copies with linked parts on, recipe ' + self.linked_copies)
        counts = new_counts()
        by_id = getattr(data, 'designs_at', None)  # a list of design ids: see autorun.design_list
        links_read = getattr(data, 'links_read', ())
        left_out, uploads = getattr(data, 'unfinished_uploads', 0), None
        uploads_of = getattr(data, 'uploads_of', None)
        gaps = self.gaps
        selection = selection or Selection()
        self.run_info['selection'] = selection.describe()
        unmatched = []  # projects that could not be read, while a chosen one was not found
        if not selection.everything:
            data = select_projects(data, selection.keeps_project,
                                   lambda where, error: unmatched.append(([], error)))
            matched = {identity for hub in collection(data.dataHubs) for _, identity in readable(
                collection(hub.dataProjects), lambda project: str(project.id), lambda error: None)}
            if matched >= set(selection.projects):
                unmatched = []
            not_found = sorted(set(selection.projects) - matched)
        self.run_info.update(discovery_errors=[], stopped_reason=None, stopped_code=None,
                             journal_replayed=self.replayed)
        free = free_bytes(self.root)
        self.run_info.update(free_bytes=free, low_space=free is not None and free < LOW_SPACE_BYTES)
        if self.run_info['low_space']:
            self.log('low disk space: %d MB free' % (free >> 20))

        records = {}

        def unreadable(where, error):
            if not note_unreadable(self.run_info['discovery_errors'], where, error, records):
                return  # one more item of a folder already reported: counted there
            record, ids = self.run_info['discovery_errors'][-1], getattr(where, 'ids', None) or []
            if any(identity is not None for identity in ids):
                record['ids'] = list(ids)
            if isinstance(error, ChosenFolderGone):
                record['deleted'] = True
            elif by_id is None:
                if unmatched and not where and record.get('items'):
                    record['waits_for'] = [PROJECT + identity for identity in not_found]
                gaps.noted(where, ids, ITEMS if record.get('items') else FOLDER, record.get('waits_for'))
            self.log('could not read ' + json.dumps(where, ensure_ascii=False) + ': ' + str(error))
            if self.error_callback:
                self.error_callback('discovery ' + json.dumps(where, ensure_ascii=False), error)
        for where, error in unmatched:
            unreadable(where, error)
        self.staging.clean()  # anything a stopped run left half-written
        self.begin_documents()
        self.save()
        found = 0
        failing = []  # errors of the designs that failed one after another
        lost = []  # errors of the items one after another that could be read when listed, but not now
        # The last run's list goes on in this one: those are not counted, so that the same items
        # cannot stop every run. An item leaves the list once it can be read.
        for run in self.manifest['runs'][-2:-1]:
            self.lost_items = dict.fromkeys(run.pop('lost_items', None) or ())
        lost_before = frozenset(self.lost_items)
        listed_ids = {}  # id() of a listed file -> its cloud id, until its turn
        # What a limit does not count: versions that were exported before this run.
        self.exported_before = {(str(entry.get('id')), entry.get('version')) for entry in self.manifest['entries']
                                if entry.get('kind', 'design') in DESIGN_KINDS and entry.get('status') in ('done', MOVED)}
        self.limit_used = 0
        self.closed = {(str(entry.get('id')), entry.get('version')): entry for entry in self.manifest['entries']
                       if entry.get('kind', 'design') == 'design' and entry.get('closed_fusion')}
        stopping = None
        tracker = None
        with keep_awake(log=self.log), (StallMeter(self.adapter.app)
                if callable(getattr(getattr(self.adapter, 'app', None), 'registerCustomEvent', None))
                else nullcontext()) as stall_meter:
            try:
                self.log('run started')
                if tool_libraries:
                    stopping = self.export_tool_libraries(cancelled, progress)
                    if stopping is not None:
                        self.run_info.update(stopped_reason=stopping.reason, stopped_code=stopping.code)
                        self.log('trouble: ' + stopping.reason + ' ' + (stopping.error or ''))
                    elif cancelled():
                        self.run_info.update(cancelled=True, canceled=True)
                    self.save()  # the libraries are in manifest.json before the first design
                if not designs or stopping is not None or self.run_info['cancelled']:
                    data = _View()
                    data.dataHubs = Listing([])  # nothing to walk: no design or other file
                numbers = {}
                for hub in read_list(lambda: collection(data.dataHubs)):
                    try:
                        for _, identity in readable(read_list(lambda: collection(hub.dataProjects)),
                                                    lambda project: str(project.id), lambda error: None):
                            numbers[(str(hub.id), identity)] = len(numbers) + 1
                    except Exception:
                        pass  # reported by the walk below
                to_export = (designs_to_export(self.root, self.manifest, numbers, selection)
                             if limit is None else None)
                if to_export is not None:
                    self.designs_expected = designs_to_export(self.root, {}, numbers, selection)
                started = self.clock()
                timing = dict(seconds=0.0, designs=0)
                state = dict(phase='listing', project=0, projects=len(numbers), project_name=None,
                             path=[], design=0, name=None, id=None, kind=None, folder_files=None, folder_item=0)

                def left():
                    count = timing['designs']
                    return minutes_left(None if to_export is None else to_export - count, count,
                                        timing['seconds'] / count if count else None)

                def report(phase):
                    state['phase'] = phase
                    snapshot = dict(state, counts=dict(counts), elapsed=self.clock() - started,
                                    seconds_per_design=(timing['seconds'] / timing['designs']
                                                        if timing['designs'] else None))
                    snapshot['minutes_left'] = left()
                    snapshot['time_left'] = time_left(snapshot['minutes_left'])
                    progress(snapshot)

                def begin_step(name):
                    state.update(step=name, step_started=self.clock(), step_seconds=dict(self.phases))
                    value = dict(step=name, started=time.time())
                    if left():
                        value['minutes_left'] = left()
                    self.show_step(value)
                    report('step')  # its own phase: 'design' is once per item (counted and logged)

                self.adapter.begin_step = begin_step

                def place(hub, project, path):
                    state.update(project=numbers.get((str(hub.id), str(project.id)), state['project']),
                                 project_name=project.name, path=list(path))

                def visiting(hub, project, path, folder):
                    place(hub, project, path)
                    try:
                        files = call('listing', lambda: int(folder.dataFiles.count))  # known without listing the files
                    except Exception:
                        files = None
                    state.update(name=None, id=None, folder_files=files, folder_item=0)
                    report('listing')

                entries = {entry['key']: entry for entry in self.manifest['entries']}
                tracker = memory.Tracker(self.memory_sampler, self.run_info.setdefault('memory', {}), self.log)
                if tracker.begin() is None:
                    self.run_info.pop('memory', None)  # nothing could be sampled: the guard is off
                guard = MemoryGuard(bool(self.memory_guard) and memory_guard_enabled(), self.memory_clock,
                                    memory_test_limit())
                if tracker.active and not guard.enabled:
                    self.run_info['memory_guard'] = 'off'
                    self.log('memory guard: off')
                # Snapshot history before this run changes entries. Match the lineage even
                # when a newer version is now selected.
                deferred = {tuple(json.loads(key)[:3]) for key, entry in entries.items()
                            if (entry.get('kind') or 'design') == 'design'
                            and (entry.get('slow_seconds') or entry.get('status') == 'failed')}
                def defer(item):
                    hub, project, _, file = item
                    return (self.item_kind(file) == 'design'
                            and (str(hub.id), str(project.id), str(file.id)) in deferred)

                def memory_stop(sample):
                    """The Trouble that ends the run when Fusion holds too much memory, or None."""
                    rule = guard.check(tracker.start, sample) if sample is not None else None
                    if guard.low_memory and not self.run_info.get('low_memory'):
                        self.run_info['low_memory'] = True
                        self.log('low memory: the computer is under memory pressure, Fusion is not the cause')
                    if rule is None:
                        return None
                    # Between items, like a Cancel: everything so far is saved; a run after
                    # restarting Fusion carries on from here.
                    self.run_info.update(stopped_reason=MEMORY_REASON, stopped_code='memory', memory_rule=rule)
                    self.log('stopped: memory (%s rule, %d checks in a row), Fusion %s MB, available %s MB' % (
                        rule, guard.rule.count, '?' if sample.get('rss') is None else sample['rss'] >> 20,
                        '?' if sample.get('available') is None else sample['available'] >> 20))
                    return Trouble('memory', MEMORY_REASON)

                earlier = deque()  # designs with earlier versions, for after every current one
                finishing = None  # the folder in which the limit was reached: only its other files go on

                def waiting(count):
                    if count and state.get('uploading') != count:
                        self.log('waiting for unfinished uploads: %d' % count)
                    state['uploading'] = count
                    if count:
                        report('listing')

                old_uploads = [entry for entry in self.manifest['entries']
                               if (entry.get('kind') or 'design') == 'design' and is_unfinished_upload(entry.get('id'))]

                def settled(hub, project, path, files):
                    if old_uploads:
                        self.adopt_uploads(old_uploads, hub, project, path, files, entries)

                def upload_left(where, record):
                    self.run_info['upload_gaps'] = uploads.gaps
                    if by_id is None:
                        gaps.noted(where, where.ids, UPLOADS)

                uploads = UploadWait(cancelled, waiting, settled, lambda: finishing is not None, upload_left)
                if left_out:
                    uploads.leave(place_path(), left_out)

                def listed(pairs):
                    listed_ids.update((id(file), str(facts.id)) for file, facts in pairs)

                def closes_fusion(item):
                    return bool(self.closed) and self.item_kind(item[3]) == 'design' and (
                        str(item[3].id), int(item[3].versionNumber)) in self.closed

                def listing(stop=None):
                    return walk(data, unreadable, None if selection.everything else selection,
                                visiting, self.prepare_names, self.name_limit,
                                lambda: uploads.canceled or (stop is not None and stop()), uploads,
                                gaps if by_id is None else None, listed)

                if self.recent_first:
                    # No deferring here: the order is by date only, so a design that was slow or
                    # failed (perhaps offline) does not wait behind every older one.
                    items = drawings_last(self.newest_first(listing, lambda: uploads.canceled or cancelled(), unreadable,
                                                            state, report), self.electronics, last=closes_fusion)
                else:
                    items = drawings_last(listing(), self.electronics, defer, closes_fusion)

                def gives_up(problem):
                    """Whether the run stops for problem (a Trouble), or the person chose to retry."""
                    nonlocal stopping, failing
                    last = str(problem.error) if problem.error is not None else ''
                    self.log('trouble: ' + problem.reason + ' ' + last)
                    # The account changed: never carried on, whatever anyone would answer.
                    answer = (on_trouble(problem.reason, last) if on_trouble and problem.code != 'account_changed'
                              else 'stop')
                    failing = []
                    lost.clear()
                    if answer == 'retry':
                        return False
                    stopping = problem
                    self.run_info.update(stopped_reason=problem.reason, stopped_code=problem.code)
                    return True

                def in_a_row(errors):
                    return Trouble('failing', '%d designs in a row failed (offline or signed out?).'
                                   % len(errors), errors[-1])

                def facts_now(file, where, identity):
                    """The file's FileFacts, or None: it could be read when its folder was listed,
                    but not now (reported). Several such one after another point to the connection,
                    unless the last run had the same trouble with them. identity: its id when listed."""
                    try:
                        facts = read_item(file, FileFacts)
                    except ItemsUnreadable as error:
                        unreadable(where, error)
                        if identity not in lost_before:
                            lost.append(str(error))
                        if identity is not None:
                            self.lost_items[identity] = None
                        return None
                    lost.clear()
                    self.lost_items.pop(identity, None)
                    return facts

                for hub, project, folders, file in items:
                    identity = listed_ids.pop(id(file), None)
                    if cancelled():
                        self.run_info.update(cancelled=True, canceled=True)
                        break
                    if not selection.keeps(hub, project, folders):
                        continue
                    if finishing is not None:
                        if finishing != (str(hub.id), str(project.id), list(folders)):
                            break  # the limit's folder is done
                    where = place_path(hub, project, folders)
                    facts = facts_now(file, where, identity)
                    if facts is None:
                        if len(lost) >= FAILURES_IN_A_ROW and gives_up(in_a_row(lost)):
                            break
                        continue
                    if is_unfinished_upload(facts.id):  # saved again since its folder was listed
                        if finishing is None:
                            uploads.leave(where)
                        continue
                    if finishing is not None and self.item_kind(facts) == 'design':
                        continue  # left for the next run
                    found += 1
                    place(hub, project, folders)
                    state.pop('step', None)
                    state.pop('step_started', None)
                    self.show_step({})
                    state.update(design_started=self.clock(), step_seconds={}, design=found, name=facts.name,
                                 id=str(facts.id), folder_item=state['folder_item'] + 1,
                                 kind=self.item_kind(facts))
                    report('design')
                    if cancelled():
                        self.run_info.update(cancelled=True, canceled=True)
                        break
                    # Again: Fusion worked meanwhile (the progress report), and a design saved just
                    # then has a new version. The record must name what is exported.
                    facts = facts_now(file, where, identity)
                    if facts is None:
                        found -= 1
                        continue
                    if is_unfinished_upload(facts.id):  # that save is still being uploaded
                        found -= 1
                        uploads.leave(where)
                        continue
                    began = self.clock()
                    key = self.item_key(hub, project, facts)
                    version = (str(facts.id), int(facts.versionNumber))
                    if version in self.closed:
                        self.place_closed(self.closed[version], key, hub, project, folders, facts, entries)
                    known = entries.get(key)
                    failed_before = known is not None and known.get('status') == 'failed'
                    previous_entry = dict(known) if known is not None else None
                    try:
                        status = self.export_one(hub, project, folders, file, entries, counts, facts)
                        problem = None
                    except DesignCanceled:
                        current = entries.pop(key, None)
                        if current is not None:
                            self.manifest['entries'].remove(current)
                        if previous_entry is not None:
                            entries[key] = previous_entry
                            self.manifest['entries'].append(previous_entry)
                        self.forget_positions()
                        self.run_info.update(cancelled=True, canceled=True)
                        break
                    except Trouble as error:
                        # Its traceback holds export_one's frame (the item's DataFile): not kept.
                        status, problem = 'failed', error.with_traceback(None)
                    except OSError as error:  # writing the manifest or log
                        problem = self.trouble(error)
                        if problem is None:
                            raise
                        status = 'failed'
                    self.show_step({})
                    state.pop('step', None)
                    state.pop('step_started', None)
                    if status not in ('verified', 'crashed') and str(facts.fileExtension).lower() == 'f3d':
                        timing['seconds'] += self.clock() - began
                        timing['designs'] += 1
                    sample = None
                    if status != 'verified':
                        self.collect()  # Fusion worked on this item: release what it left behind
                        sample = tracker.update(timing['designs'])
                    if self.reached_cloud(status, entries.get(key)):
                        failing = []
                    elif status == 'failed' and (problem is not None or not (failed_before or self.design_failure)):
                        failing.append(str(problem.error if problem else self.last_error))
                        if problem is None and len(failing) >= FAILURES_IN_A_ROW:
                            problem = in_a_row(failing)
                    if problem is not None and gives_up(problem):
                        break
                    gaps.met.add(str(facts.id))
                    if self.closed and self.item_kind(facts) == 'design':
                        self.drop_closed(facts, entries)
                    if status == 'done' and self.item_kind(facts) == 'design' and version not in self.exported_before:
                        self.limit_used += 1
                    stopping = memory_stop(sample)
                    if stopping is not None:
                        break
                    if (self.cloud_versions != CLOUD_OFF and self.item_kind(facts) == 'design'
                            and int(facts.versionNumber) > 1):
                        # What was read above, as text: hours later Fusion may no longer read it
                        # (deleted since, or signed out), and one design must not end the run.
                        earlier.append((hub, project, folders, file, dict(
                            hub=hub.name, hub_id=str(hub.id), project=project.name, project_id=str(project.id),
                            name=facts.name, id=str(facts.id), facts=facts)))
                    if limit is not None and self.limit_used >= limit and self.recent_first:
                        self.run_info['limit_reached'] = True
                        break  # the other files come after every design: left for the next run
                    if limit is not None and self.limit_used >= limit and finishing is None:
                        # A small run on a large account need not list everything; the other files
                        # of this folder are still saved (they do not count toward the limit).
                        finishing = (str(hub.id), str(project.id), list(folders))
                        self.run_info['limit_reached'] = True
                if uploads.canceled:
                    self.run_info.update(cancelled=True, canceled=True)
                if by_id is not None:
                    self.name_gaps(by_id, uploads_of or [])
                    gaps.links_met = gaps.met.intersection(links_read).difference(uploads_of or [])
                gaps.finish(stopping is not None or self.run_info['cancelled']
                            or bool(self.run_info.get('limit_reached')))
                if (earlier and stopping is None and not self.run_info['cancelled']
                        and not self.run_info.get('limit_reached')):
                    # Everything about the current versions comes first, their .f3z included: a run
                    # cut off among the earlier versions then lacks nothing else.
                    link_paths(self.manifest)
                    if self.run_info.get('f3z_bundles'):
                        self.build_bundles(cancelled, progress)
                    self.save()
                    to_export = None  # the time left was about the current versions
                    total = len(earlier)

                    def show(item, name, number):
                        known = item[4]
                        state.update(project=numbers.get((known['hub_id'], known['project_id']), state['project']),
                                     project_name=known['project'], path=list(item[2]))
                        for key in ('step', 'step_started'):
                            state.pop(key, None)
                        self.show_step({})
                        state.update(design_started=self.clock(), step_seconds={}, design=number, designs=total,
                                     name=name, id=known['id'], folder_files=None, folder_item=0, kind=VERSION)
                        report('version')

                    def after():
                        self.collect()
                        return memory_stop(tracker.update(timing['designs'] + counts.get('versions', 0)))

                    stopping = self.export_cloud_versions(earlier, counts, cancelled, limit, on_trouble, show, after)
            except Exception as error:
                self.run_info['error'] = str(error)
                raise
            finally:
                if tracker is not None:
                    tracker.finish()
                self.adapter.begin_step = None
                self.show_step({})
                self.finish_documents()
                self.staging.clean()
                link_paths(self.manifest)  # every link to its exported file, now that the run's exports are known
                if (self.run_info.get('f3z_bundles') and stopping is None and not self.run_info.get('cancelled')
                        and 'error' not in self.run_info and 'f3z' not in self.run_info):
                    self.build_bundles(cancelled, progress)
                self.log_assemblies()
                if stall_meter is not None:
                    stall_meter.stop()
                    self.run_info.update(stall_max_seconds=round(stall_meter.maximum, 3),
                                         stalls_over_5s=stall_meter.count)
                    self.log('stalls max %.3f s; %d over 5 s' % (stall_meter.maximum, stall_meter.count))
                self.run_info.update(finished=now(), counts=counts, found=found)
                if uploads is not None:
                    left_out = uploads.left_out
                if left_out:
                    self.run_info['unfinished_uploads'] = left_out
                    self.log('unfinished uploads left out: %d' % left_out)
                try:
                    self.save()
                except OSError as error:
                    if disk_full(error):
                        self.run_info.update(stopped_reason='The disk is full.', stopped_code='disk_full')
                    elif stopping is None:
                        raise  # with a stop reason, the folder is known to be unusable
                self.log('run finished ' + json.dumps(counts))
        return counts

    def name_gaps(self, designs_at, uploads_of):
        """After a run of listed designs: say in its own gaps which designs they stand for (the ones
        of that folder that had no turn), so that a later run of the same list can settle them. It
        saw no whole folder."""
        def waiting(record):
            key = place_keys(record['path'], record.get('ids'))[0]
            return [identity for identity in designs_at.get(key, []) if identity not in self.gaps.met]
        for record in self.run_info['discovery_errors']:
            waits = waiting(record) if record.get('items') else None
            if waits:
                record['waits_for'] = waits
                self.gaps.noted(record['path'], record.get('ids'), ITEMS, waits)
        for record in self.run_info.get('upload_gaps') or []:
            waits = waiting(record) if record['path'] else list(uploads_of)
            if waits:
                record['uploads_of'] = waits
                self.gaps.noted(record['path'], record['ids'], UPLOADS, waits)

    def newest_first(self, listing, cancelled, unreadable, state, report):
        """The items of listing(stop) (walk), all listed before the first is given out: the designs
        changed most recently first, then everything else in the usual order. Designs with the same
        date keep their usual order; those whose date cannot be read come after the dated ones.
        state and report are the run's: each folder, and every LISTING_REPORT_SECONDS in a large
        one, reports how many items were found. A Cancel while listing ends the run there. An item
        that can no longer be read is left out by itself, as in walk: unreadable(where, error). An
        error that ends the listing is raised only after everything listed until then was given
        out, as in the usual order: it must not keep the rest from being saved."""
        canceled, failed = False, None

        def stop():
            nonlocal canceled
            canceled = canceled or bool(cancelled())
            return canceled

        designs, others = [], []
        state['listing_first'] = True
        reported = self.clock()
        try:
            for item in listing(stop):
                hub, project, folders, file = item
                try:
                    facts = read_item(file, FileFacts)
                except ItemsUnreadable as error:  # read when its folder was listed, but not now
                    unreadable(place_path(hub, project, folders), error)
                    continue
                if self.item_kind(facts) == 'design':
                    # No upper limit: with a clock that is behind, the newest dates look like future ones.
                    designs.append((design_time(date_modified(file), now=float('inf')), item))
                else:
                    others.append(item)
                state['design'] += 1
                if self.clock() - reported >= LISTING_REPORT_SECONDS:
                    report('listing')
                    reported = self.clock()
        except Exception as error:
            failed = error
            self.log('newest first: the listing ended early: ' + (str(error) or type(error).__name__))
        if stop():
            self.run_info.update(cancelled=True, canceled=True)
            return
        report('listing')
        del state['listing_first']
        state.update(newest_first=True, designs_listed=len(designs), items_listed=len(designs) + len(others),
                     folder_files=None)
        self.log('newest first: %s listed, %d without a date'
                 % (plural(len(designs), 'design'), sum(when is None for when, _ in designs)))
        # Sorting is stable. The lists are emptied as the run goes on, so it lets go of each item.
        designs.sort(key=lambda design: (design[0] is None, -(design[0] or 0)))
        designs.reverse()
        while designs:
            yield designs.pop()[1]
        others.reverse()
        while others:
            yield others.pop()
        if failed is not None:
            raise failed
    def export_cloud_versions(self, designs, counts, cancelled, limit, on_trouble, show, after):
        """Export the earlier versions the account still holds (self.cloud_versions of them, newest
        first) of designs, a deque of (hub, project, folders, current DataFile, dict of its
        FileFacts, and its names and ids as text) that is emptied on the way. Returns the Trouble that ends the run, or None.

        Called once every current version had its turn. A version that fails is a failed item and
        the next one follows, however many fail in a row: only a problem with the output folder or
        Fusion's memory ends the run. A design whose versions cannot be listed is counted in
        run_info['versions_unlisted'] and tried again on the next run. limit: the run's limit,
        which the versions exported count toward as designs do. A version that closed Fusion in an
        earlier run comes after all others, or is left out (left_out)."""
        self.forget_positions()
        saved = {}  # (cloud id, version) -> the entries that may hold it
        for entry in self.manifest['entries']:
            if entry.get('kind', 'design') in DESIGN_KINDS:
                saved.setdefault((str(entry.get('id')), entry.get('version')), []).append(entry)
        # Earlier versions get their .f3d and STEP only.
        formats, copies, details = self.design_formats, self.linked_copies, self.readable_details
        self.design_formats, self.linked_copies, self.readable_details = [], None, False

        def turns():
            """(item, its position, version, DataFile) of every version to export, listing each design's
            when its turn comes; it ends early when the person canceled."""
            number, last = 0, []
            while designs:
                item = designs.popleft()
                number += 1
                current, known = item[3:]
                if cancelled():
                    self.run_info.update(cancelled=True, canceled=True)
                    return
                show(item, known['name'], number)
                try:
                    files = self.wanted_versions(current, known, saved, counts)
                except Exception as error:
                    self.versions_unlisted(known, str(error) or type(error).__name__)
                    continue
                for version, file in files:
                    turn = (item, number, version, file)
                    if self.closed_before(saved.get((known['id'], version)) or ()):
                        last.append(turn)
                    else:
                        yield turn
            yield from last

        try:
            for item, number, version, file in turns():
                identity = (item[4]['id'], version)
                held = saved.get(identity) or ()
                if self.left_out(self.closed_before(held)):
                    counts['failed'] += 1
                    self.log('left out (it closed Fusion): ' + json.dumps(identity))
                    continue
                if limit is not None and self.limit_used >= limit:
                    self.run_info['limit_reached'] = True
                    return None
                if cancelled():
                    self.run_info.update(cancelled=True, canceled=True)
                    return None
                show(item, '%s v%d' % (item[4]['name'], version), number)
                problem = None
                try:
                    status = self.export_version(item, file, version, saved, counts)
                    if status == 'done' and identity not in self.exported_before:
                        self.limit_used += 1
                except DesignCanceled:
                    self.run_info.update(cancelled=True, canceled=True)
                    return None
                except Trouble as error:
                    problem = error.with_traceback(None)
                except OSError as error:  # writing the manifest or log
                    problem = self.trouble(error)
                    if problem is None:
                        raise
                if problem is not None:
                    last = problem.error or ''
                    self.log('trouble: ' + problem.reason + ' ' + last)
                    if not on_trouble or on_trouble(problem.reason, last) != 'retry':
                        self.run_info.update(stopped_reason=problem.reason, stopped_code=problem.code)
                        return problem
                stopping = after()
                if stopping is not None:
                    return stopping
            return None
        finally:
            self.design_formats, self.linked_copies, self.readable_details = formats, copies, details

    def versions_unlisted(self, known, error):
        """Count a design with earlier versions the account did not hand out (all, or some)."""
        self.run_info['versions_unlisted'] = self.run_info.get('versions_unlisted', 0) + 1
        self.log('could not list the versions of %s: %s' % (
            json.dumps([known['hub_id'], known['project_id'], known['id']]), error))

    @staticmethod
    def closed_before(entries):
        """How many times in a row Fusion closed on the design version these entries are about."""
        return max((entry.get('closed_fusion') or 0 for entry in entries), default=0)

    def left_out(self, closed):
        """Whether a design that Fusion closed on this many times in a row is not tried in this run."""
        return closed >= CLOSED_LEFT_OUT and not self.retry_drawings

    def place_closed(self, entry, key, hub, project, folders, facts, entries):
        """The mark of a design that closed Fusion goes with it to another name, folder, or project."""
        if entries.get(entry['key']) is entry:
            del entries[entry['key']]
            entry.update(key=key, hub=hub.name, project=project.name, path=list(folders), name=facts.name)
            entries[key] = entry

    def drop_closed(self, facts, entries):
        """After a design's turn: forget that its older versions closed Fusion, so that such entries do
        not pile up. While earlier versions are exported too, they say which ones to leave out."""
        if self.cloud_versions != CLOUD_OFF:
            return
        for (identity, version), entry in list(self.closed.items()):
            if identity == str(facts.id) and version < int(facts.versionNumber):
                del self.closed[identity, version]
                if entries.get(entry['key']) is entry and not recorded_files(entry):
                    del entries[entry['key']]
                    self.manifest['entries'].remove(entry)
                    self.forget_positions()

    def note_opening(self, entry, closed, previous=None):
        """Before Fusion opens a design: write down what to record should Fusion close now (closed:
        how many times it did before; previous: the entry this one replaces). One small write;
        the design's record follows it, or cut() removes it. Returns where it begins."""
        what = 'earlier version' if entry['kind'] == VERSION else 'design'
        pending = dict(entry, status='failed', closed_fusion=closed + 1,
                       error=(CLOSED_ONCE if closed + 1 < CLOSED_LEFT_OUT else CLOSED_AGAIN) % what)
        if previous is not None:
            self.keep_files(pending, previous, check=False)
        return self.journal.note(pending)

    def keep_files(self, entry, previous, check=True):
        """An attempt that did not export its item (entry): the files its earlier record (previous) holds
        stay recorded, those that are still there and unchanged (check), so that no later run
        takes them for someone else's."""
        def there(info):
            return not check or self.unchanged(info)
        new = {info.get('path') for info in entry.get('files') or []}
        kept = [info for info in previous.get('files') or [] if info.get('path') not in new and there(info)]
        entry['files'] = kept + list(entry.get('files') or [])
        thumbnail = previous.get('thumbnail') or {}
        if thumbnail.get('path') and not entry.get('thumbnail') and there(thumbnail):
            entry['thumbnail'] = thumbnail
        if (kept or entry.get('thumbnail')) and 'location' not in entry:
            for fact in ('location', 'identities', 'base', 'shortened', 'long_path'):  # where they are
                if fact in previous:
                    entry[fact] = previous[fact]

    def unchanged(self, info):
        """Whether a recorded file is in the export folder with its recorded size and SHA-256 (its time,
        for a record without one)."""
        try:
            path = self.root / info['path']
            if not path.resolve().is_relative_to(self.root.resolve()):
                return False
            stat = os.stat(long_path(path))
            if unavailable_file(stat) or stat.st_size != info.get('bytes'):
                return False
            if info.get('sha256'):
                return checks.file_sha256(path) == info['sha256']
            return info.get('mtime_ns') is not None and stat.st_mtime_ns == info['mtime_ns']
        except (OSError, ValueError, KeyError):
            return False

    def wanted_versions(self, current, known, saved, counts):
        """[(number, DataFile), ...]: the earlier versions of a design still to export, newest
        first; the others wanted are counted as up to date. The account is asked for the list
        (DataFile.versions) only when one of the numbers just below the current one is not in the
        folder: with all of those there, they are the newest there can be. A version that cannot be
        read is left out by itself, and the design counted in versions_unlisted. known: what
        was read of the current version when it had its turn (its FileFacts: known['facts'])."""
        facts = known['facts']
        newest, identity = int(facts.versionNumber), str(facts.id)
        amount = newest - 1 if self.cloud_versions == CLOUD_ALL else min(self.cloud_versions, newest - 1)
        found = {}

        def there(number):
            if number not in found:
                found[number] = self.version_saved(saved.get((identity, number)) or ())
            return found[number]

        numbers = list(range(newest - 1, newest - 1 - amount, -1))
        files = {}
        if not all(there(number) for number in numbers):
            unread = []
            try:
                listed = call('listing', lambda: read_list(lambda: collection(current.versions)))
            except Exception as error:
                listed, left_out = call('listing', lambda: list_each(current.versions))
                if not listed:
                    raise
                if left_out:
                    unread.append(error)
            if not listed:  # a design past version 1 has versions: Fusion did not read them
                raise RuntimeError('Fusion listed no versions')
            for file, number in readable(listed, lambda file: int(file.versionNumber), unread.append):
                if number < newest:
                    files.setdefault(number, file)
            if unread:
                self.versions_unlisted(known, str(unread[0]) or type(unread[0]).__name__)
            numbers = sorted(files, reverse=True)[:amount]
        missing = [(number, files[number]) for number in numbers if not there(number)]
        if len(numbers) > len(missing):
            counts['versions_up_to_date'] = counts.get('versions_up_to_date', 0) + len(numbers) - len(missing)
        return missing

    def version_saved(self, entries):
        """Whether one of entries (all of one version of one design) has its files in the folder:
        exported from the account, or exported while it was the current version and since kept, or
        moved to the Older versions folder (or still where they were: they could not be moved, or
        a later attempt to export it again failed)."""
        for entry in entries:
            if entry.get('status') == MOVED or (entry.get('status') == 'failed' and entry.get('kind') != VERSION):
                # Size only: moved files are never checked again, and hashing them all on every
                # run would cost more than the run itself.
                roles = set()
                places = [(info, info.get('moved_to')) for info in entry.get('moved_files') or []]
                places += [(info, info.get('path')) for info in entry.get('files') or []]
                for info, place in places:
                    try:
                        if place and os.stat(long_path(self.root / place)).st_size == info.get('bytes'):
                            roles.add(checks.file_role(info))
                    except OSError:
                        pass
                if (not self.archive or ROLE_ARCHIVE in roles) and (not self.step or ROLE_STEP in roles):
                    return True
            elif self.valid(entry):
                if self.refreshed:
                    self.record(entry)
                return True
        return False

    def export_version(self, item, file, version, saved, counts):
        """Export one earlier version (file: its DataFile) of a design; its entry has kind VERSION.
        Returns its status; raises Trouble when the run must stop."""
        hub, project, folders, _, known = item
        began = self.clock()
        held = saved.setdefault((known['id'], version), [])
        old = next((entry for entry in held if entry.get('kind') == VERSION), None)
        # The key of a design's own entry, and what it is: the same version may also have been
        # exported while it was the current one.
        key = old['key'] if old is not None else json.dumps(
            [known['hub_id'], known['project_id'], known['id'], version, VERSION])
        entry = dict(key=key, kind=VERSION, hub=known['hub'], project=known['project'], path=list(folders),
                     name=known['name'], id=known['id'], version=version, date=date_modified(file),
                     files=list(old.get('files') or []) if old is not None else [], status='skipped', error=None,
                     attempts=0)
        before = list(entry['files'])
        owned = {info['path'] for info in before if info.get('path')}
        self.log('exporting ' + key)
        stem = []

        def destination():
            if not stem:  # once: the second attempt writes over the first
                stem.append(self.version_destination(item, version, owned))
            return stem[0]
        note = self.note_opening(entry, self.closed_before(held))
        try:
            trouble = self.export_design(hub, project, folders, file, entry, key, owned,
                                         any(checks.file_role(info) == ROLE_ARCHIVE for info in before), destination)
        except BaseException:
            self.journal.cut(note)
            raise
        if entry['status'] != 'done':
            # What an attempt left at names that were free goes; files of an earlier run stay recorded.
            for path in (str(stem[0]) + suffix for suffix in ('.f3d', '.step')) if stem else ():
                if Path(path).relative_to(self.root).as_posix() not in owned:
                    try:
                        os.unlink(long_path(path))
                    except OSError:
                        pass
            entry['files'] = [info for info in before if self.unchanged(info)]
        took = self.clock() - began
        if took > SLOW_SECONDS:
            entry['slow_seconds'] = int(round(took))
            entry['step_seconds'] = {name: round(seconds, 1) for name, seconds in self.phases.items()}
            self.run_info['slow'] = self.run_info.get('slow', 0) + 1
        self.log('timing %s %s' % (key, self.phases.line()))
        self.phases.clear()
        self.log(entry['status'] + ' ' + key)
        if old is not None:
            self.replace_entry(old, entry)
            held.remove(old)
        else:
            self.manifest['entries'].append(entry)
            self.forget_positions()
        for other in [other for other in held if entry['status'] == 'done' and other.get('closed_fusion')
                      and not recorded_files(other)]:
            held.remove(other)  # from when this version was the current one, and closed Fusion
            self.manifest['entries'].remove(other)
            self.forget_positions()
        held.append(entry)
        count = count_key(entry, entry['status'])
        counts[count] = counts.get(count, 0) + 1
        if trouble is not None:
            self.journal.cut(note)
            raise trouble
        self.record(entry)
        return entry['status']

    def version_destination(self, item, version, owned):
        """The stem (path without extension) of an earlier version: the current version's own, with
        its number, inside the Older versions folder; with " (2)", " (3)"... when a file is there
        already that is not this item's. With files from an earlier run (owned), theirs, unless
        another file has come to one of the two names since (that design's own, or the person's).
        So whatever is at a returned name is in owned: nobody else's file is written over, or
        removed after a failure. On Windows the path stays short enough for Explorer (older_path)."""
        if owned:
            stem = os.path.splitext(str(self.root / min(owned)))[0]
            if all(Path(stem + suffix).relative_to(self.root).as_posix() in owned
                   or not os.path.lexists(long_path(stem + suffix)) for suffix in ('.f3d', '.step')):
                return Path(stem)
        hub, project, folders, _, known = item
        current = known['facts']
        ending = ' v%d' % int(current.versionNumber)
        for short in (False, True):
            path = self.destination(hub, project, folders, current, short=short)[0].relative_to(self.root)
            path = path.with_name(path.name[:-len(ending)] + ' v%d.step' % version)
            base = older_path(self.root, path.as_posix(), self.platform)
            base = base.with_name(base.name[:-len('.step')])
            if too_long(str(base) + ' (99).step', self.platform):
                continue
            os.makedirs(long_path(base.parent), exist_ok=True)
            stem, number = base, 1
            while any(os.path.lexists(long_path(str(stem) + suffix)) for suffix in ('.f3d', '.step')):
                number += 1
                stem = base.with_name('%s (%d)' % (base.name, number))
            return stem
        raise ValueError('The export path is too long even when shortened; choose a shorter output folder.')

    def build_bundles(self, cancelled, progress):
        """The .f3z beside each assembly (f3z.Builder), once the run's exports are known;
        run_info["f3z"] is the tally. Never raises: the designs are exported all the same."""
        from . import f3z

        def step(number, total, entry):
            progress(dict(phase='f3z', project=0, projects=0, project_name=None, path=list(entry.get('path') or []),
                          design=number, designs=total, name=entry.get('name'), kind='design', folder_files=None,
                          folder_item=0, counts=new_counts(), elapsed=0.0, seconds_per_design=None))
        builder = f3z.Builder(self.root, self.manifest, self.older_versions, self.log)
        try:
            builder.run(cancelled, step)
        except Exception as error:
            builder.tally['error'] = str(error) or type(error).__name__
            self.log('f3z: stopped: ' + builder.tally['error'])
            if self.error_callback:
                self.error_callback('f3z', error)
        self.run_info['f3z'] = builder.tally

    def log_assemblies(self):
        """One export.log line per assembly in the folder (checks.inserted_designs): its key and
        name, and how many designs are inserted into it (how many of them are not in this export).
        Never raises: the log is a convenience."""
        try:
            for item in checks.inserted_designs(self.manifest):
                entry, inserted = item['entry'], item['inserted']
                missing = sum(1 for design in inserted if design['path'] is None)
                self.log('assembly with inserted designs %s %s: %s%s' % (
                    entry.get('key'), json.dumps(str(entry.get('name') or ''), ensure_ascii=False),
                    plural(len(inserted), 'inserted design'),
                    ', %d not in this export' % missing if missing else ''))
        except Exception as error:
            self.log('could not list the assemblies: ' + (str(error) or type(error).__name__))

    def export_tool_libraries(self, cancelled, progress):
        """The tool library part of the run (toollibs.ToolLibraryExport): the Trouble that stops the
        run (the output folder cannot be written), else None. Anything else that goes wrong is a
        warning in run_info["tool_libraries"]: the designs are exported all the same."""
        from . import toollibs

        def step(number, found):
            progress(dict(phase='tool_libraries', project=0, projects=0, project_name=None, path=list(found.folder),
                          design=number, name=found.name, kind=toollibs.KIND, folder_files=None, folder_item=0,
                          counts=new_counts(), elapsed=0.0, seconds_per_design=None, location=found.location))
        try:
            return toollibs.ToolLibraryExport(self).run(self.cam, cancelled, step)
        except Exception as error:
            tally = self.run_info.get('tool_libraries')
            if not isinstance(tally, dict):
                tally = self.run_info['tool_libraries'] = toollibs.new_tally()
            tally['warning'] = 'Fusion raised an error while they were read: %s' % (str(error) or type(error).__name__)
            self.log('tool libraries not exported: ' + (str(error) or type(error).__name__))
            if self.error_callback:
                self.error_callback('tool libraries', error)
            return None

    def begin_documents(self):
        """Ask the adapter (when it can) to remember the documents open in Fusion as the run
        begins; run_info['documents_at_start'] is how many."""
        begin = getattr(self.adapter, 'begin_run', None)
        if begin is None:
            return
        try:
            count = begin()
        except Exception as error:
            self.log('could not list the open documents: ' + (str(error) or type(error).__name__))
            return
        self.run_info['documents_at_start'] = count
        self.log('documents open at start: %s' % count)

    def finish_documents(self):
        """At the end of the run: the adapter closes the documents the run left open (never one
        open when it began; see FusionAdapter.finish_run). run_info records documents_at_end and
        closed_leftovers (documents closed after their own item had finished). Never raises."""
        finish = getattr(self.adapter, 'finish_run', None)
        if finish is None or 'documents_at_start' not in self.run_info:
            return
        try:
            count, closed = finish()
        except Exception as error:
            self.log('could not close the documents left open: ' + (str(error) or type(error).__name__))
            return
        self.run_info.update(documents_at_end=count, closed_leftovers=closed)
        self.log('documents open at end: %s (at start %s), left open by the run and closed: %d'
                 % (count, self.run_info['documents_at_start'], closed))

    def collect(self):
        """Run Python's cycle collector once (see COLLECT_AFTER_ITEM), and add its cost to
        run_info['gc']: collections (full: how many were full), seconds, and objects it found unreachable (objects near 0
        run after run means the add-in leaves no cycles behind)."""
        if not COLLECT_AFTER_ITEM:
            return
        stats = self.run_info.setdefault('gc', dict(collections=0, full=0, seconds=0.0, objects=0))
        full = (stats['collections'] + 1) % FULL_COLLECT_EVERY == 0
        began = time.perf_counter()
        found = gc.collect() if full else gc.collect(1)
        stats['collections'] += 1
        stats['full'] += 1 if full else 0
        stats['seconds'] = round(stats['seconds'] + time.perf_counter() - began, 3)
        stats['objects'] += found

    def item_kind(self, file):
        """What the progress text calls an item: 'design' or 'file'."""
        return self.kind_of(file)

    def kind_of(self, file):
        """'drawing', 'electronics' (only while the Electronics option is on), 'design', or 'file'."""
        if is_drawing(file):
            return 'drawing'
        if self.electronics and is_electronics(file):
            return 'electronics'
        return 'design' if str(file.fileExtension).lower() == 'f3d' else 'file'

    @staticmethod
    def item_key(hub, project, file):
        return json.dumps([str(hub.id), str(project.id), str(file.id), int(file.versionNumber)])

    @staticmethod
    def reached_cloud(status, entry):
        """Whether this item shows that Fusion can reach the account now: a design exported or
        opened (a skip as not a design), another file downloaded."""
        if status == 'done':
            return True
        return (status == 'skipped' and entry is not None and entry.get('kind') == 'design'
                and entry.get('attempts', 0) > 0)

    @staticmethod
    def retry_move(operation, *args, sleep=None, **kwargs):
        """Briefly wait for a Windows file lock; leave exhausted moves journaled."""
        sleep = time.sleep if sleep is None else sleep
        for attempt in range(3):
            try:
                return operation(*args, **kwargs)
            except PermissionError:
                if attempt == 2:
                    raise
                sleep(0.2)

    def renamed_limit(self, entry, file):
        """Characters for a renamed design's new name in the folder it stays in: on Windows no more
        than keep its path short enough for Explorer, if that leaves a readable name."""
        if self.platform != 'win32':
            return self.name_limit
        room = (WINDOWS_LIMIT - WINDOWS_MOVE_ROOM - TAG_ROOM - self.ending_room(design_suffixes(file.versionNumber))
                - windows_length(self.root / entry['location']) - 1)
        return min(self.name_limit, room) if room >= 12 else self.name_limit

    def rename_design(self, entry, file):
        """Journal each move before touching disk; interrupted moves resume before validation."""
        plan = entry.get('rename_pending')
        if plan is None:
            base = self.names.claim_group(
                entry['location'], clean(file.name, self.renamed_limit(entry, file)),
                design_suffixes(file.versionNumber), 'file:' + str(file.id),
                free=lambda name: self.free(entry['location'], name, file.id, ()))
            records = list(entry.get('files') or [])
            records += [entry[key] for key in ('thumbnail', 'f3z')
                        if isinstance(entry.get(key), dict) and entry[key].get('path')]
            prefix = entry['base'] + ' v' + str(entry['version'])
            moves = {}
            for info in records:
                old = info['path']
                leaf = old.rsplit('/', 1)[-1]
                if leaf.startswith(prefix):
                    moves[old] = entry['location'] + '/' + base + leaf[len(entry['base']):]
            plan = dict(name=file.name, base=base, moves=moves)
            entry['rename_pending'] = plan
            self.record(entry)
        try:
            for old, new in plan['moves'].items():
                if old == new:
                    continue
                source, target = self.root / old, self.root / new
                if os.path.lexists(long_path(source)):
                    if (os.path.lexists(long_path(target))
                            and not os.path.samefile(long_path(source), long_path(target))):
                        raise OSError('Rename destination is occupied')
                    if not os.stat(long_path(source)).st_mode & 0o222:
                        raise PermissionError('Rename source is read-only')
                    self.retry_move(os.rename, long_path(source), long_path(target))
                else:
                    # Only accept our own completed move, never an unrelated destination.
                    info = next((info for info in entry['files'] +
                                 [entry.get('thumbnail') or {}, entry.get('f3z') or {}]
                                 if info.get('path') == old), {})
                    if not info.get('sha256') or checks.file_sha256(target) != info['sha256']:
                        raise OSError('Rename destination does not match')
            for info in entry['files'] + [entry.get('thumbnail') or {}, entry.get('f3z') or {}]:
                if info.get('path') in plan['moves']:
                    info['path'] = plan['moves'][info['path']]
            entry.update(name=plan['name'], base=plan['base'])
            entry.pop('rename_pending', None)
            entry.pop('rename_error', None)
            self.mark_long_path(entry)
            self.disk_names.pop(entry['location'], None)
            link_paths(self.manifest)
            self.record(entry)
            return True
        except OSError as error:
            entry['rename_error'] = type(error).__name__
            self.record(entry)
            return False

    def respell(self, old, new):
        """Rename each part of the relative path old that differs from new (same name once case and
        Unicode form are ignored) to new's spelling, outermost first."""
        current = self.root
        for before, after in zip(old.split('/'), new.split('/')):
            if before != after and os.path.lexists(long_path(current / before)):
                self.retry_move(os.rename, long_path(current / before), long_path(current / after))
            current = current / after

    def remove_emptied_folders(self, source):
        """On Windows, after a file left the relative path source because it was too long for
        Explorer: remove its folders that are empty now, up to its project's folder. Left there,
        they would stop Explorer from copying or deleting the export folder. rmdir removes only
        an empty folder; anything else in one keeps it."""
        if self.platform != 'win32' or windows_length(self.root / source) <= WINDOWS_LIMIT:
            return
        parts = source.split('/')[:-1]
        while len(parts) > 2:
            try:
                os.rmdir(long_path(self.root.joinpath(*parts)))
            except OSError:
                return
            self.disk_names.pop('/'.join(parts), None)
            parts.pop()

    def adopt_uploads(self, old, hub, project, folders, files, entries):
        """Give an entry an earlier version recorded under a local path (is_unfinished_upload) its
        lasting id: old is the list of those entries, files the FileFacts of one folder now. Only when
        exactly one entry and exactly one design there have the same name and version, and that
        design has no entry yet. Its exported files stay as they are."""
        def place(entry):
            return (json.loads(entry['key'])[:2] == [str(hub.id), str(project.id)]
                    and entry.get('path') == list(folders) and entry.get('status') in ('done', 'failed'))
        here = [entry for entry in old if place(entry)]
        if not here:
            return
        designs = {}
        for file in files:
            if self.item_kind(file) == 'design':
                designs.setdefault((file.name, int(file.versionNumber)), []).append(file)
        known = {(str(entry.get('id')), entry.get('version')) for entry in self.manifest['entries']}
        ids = {}
        for (name, version), found in designs.items():
            matches = [entry for entry in here if (entry.get('name'), entry.get('version')) == (name, version)]
            if len(matches) != 1 or len(found) != 1 or (str(found[0].id), version) in known:
                continue
            entry, file = matches[0], found[0]
            before, identity = str(entry['id']), str(file.id)
            entries.pop(entry['key'], None)
            entry.update(id=identity, key=self.item_key(hub, project, file))
            entries[entry['key']] = entry
            self.names.pass_on(entry, before)
            self.hold(entry)
            old.remove(entry)
            ids[before] = identity
        if ids:
            for entry in self.manifest['entries']:
                for reference in entry.get('references') or []:
                    if isinstance(reference, dict) and reference.get('id') in ids:
                        reference['id'] = ids[reference['id']]
            self._move_index = self._versions_by_id = self._older_index = None  # built again when needed
            self.log('unfinished uploads recorded earlier, now with their lasting id: %d' % len(ids))
            # In full, not in the journal: a journal line cannot say which key it replaces.
            self.save()

    def follow_move(self, entry, hub, project, folders, file):
        """Journal destinations before moving unchanged files; retry partial moves safely."""
        plan = entry.get('move_plan')
        if plan is None:
            stem, facts = self.destination(hub, project, folders, file)
            plan = dict(facts=facts, key=self.item_key(hub, project, file),
                        hub=hub.name, project=project.name, path=list(folders), name=file.name, files=[])
            primary = next((info for info in entry['files']
                            if checks.file_role(info) in (ROLE_ARCHIVE, ROLE_STEP)), entry['files'][0])
            old_stem = str(Path(primary['path']).with_suffix(''))
            for info in recorded_files(entry):
                source = info['path']
                ending = source[len(old_stem):] if source.startswith(old_stem) else Path(source).suffix
                target = stem.relative_to(self.root).as_posix() + ending
                plan['files'].append(dict(source=source, target=target))
            entry['move_plan'] = plan
            self.record(entry)
        try:
            for item in plan['files']:
                source, target = (self.root / item[k] for k in ('source', 'target'))
                if source == target:
                    continue
                folders = [item[k].rsplit('/', 1)[0] for k in ('source', 'target')]
                if folders[0] != folders[1] and fold(folders[0]) == fold(folders[1]):
                    # The folder moved only in letter case or Unicode form: on a disk that
                    # ignores both it is the same folder, so rename it instead of copying.
                    self.respell(*folders)
                if os.path.lexists(long_path(source)):
                    # A hard link reserves the destination without ever overwriting a file.
                    if os.path.lexists(long_path(target)):
                        if not os.path.samefile(long_path(source), long_path(target)):
                            raise FileExistsError()
                        if fold(item['source']) == fold(item['target']):
                            # One name on this disk (letter case or Unicode form only): never
                            # unlink it, only spell it the new way.
                            self.respell(item['source'], item['target'])
                        else:
                            self.retry_move(os.unlink, long_path(source))
                    else:
                        self.retry_move(os.makedirs, long_path(target.parent), exist_ok=True)
                        try:
                            self.retry_move(os.link, long_path(source), long_path(target))
                        except FileExistsError:
                            raise
                        except OSError:
                            # No hard links on this drive (FAT, exFAT, some network shares).
                            self.retry_move(os.rename, long_path(source), long_path(target))
                        else:
                            self.retry_move(os.unlink, long_path(source))
                elif not os.path.lexists(long_path(target)):
                    raise FileNotFoundError()
                else:
                    info = next((info for info in recorded_files(entry)
                                 if info['path'] == item['source']), {})
                    if not info.get('sha256') or checks.file_sha256(long_path(target)) != info['sha256']:
                        raise FileExistsError()
        except OSError as error:
            entry['relocate_error'] = type(error).__name__
            self.record(entry)
            return False
        for source in {item['source'] for item in plan['files'] if item['source'] != item['target']}:
            self.remove_emptied_folders(source)
        paths = {item['source']: item['target'] for item in plan['files']}
        for info in recorded_files(entry):
            info['path'] = paths.get(info['path'], info['path'])
        if getattr(self, '_move_references', None) is None:
            self._move_references = {}
            for assembly in self.manifest['entries']:
                for ref in assembly.get('references') or []:
                    if ref.get('path'):
                        self._move_references.setdefault(ref['path'], []).append((assembly, ref))
        changed = {}
        for source, target in paths.items():
            references = self._move_references.pop(source, [])
            for assembly, ref in references:
                ref['path'] = target
                changed[id(assembly)] = assembly
            self._move_references.setdefault(target, []).extend(references)
        for assembly in changed.values():
            self.record(assembly)
        entry.update(plan['facts'])
        if 'name' in plan:
            entry['name'] = plan['name']
        for field in ('key', 'hub', 'project', 'path'):
            entry[field] = plan[field]
        entry.pop('move_plan', None)
        entry.pop('relocate_error', None)
        self.mark_long_path(entry)
        self.hold(entry)
        self.record(entry)
        return True

    def export_one(self, hub, project, folders, file, entries, counts, facts=None):
        """Export one design or save one other file; returns its status. Raises Trouble when
        the run must stop, and ItemsUnreadable, with the item's record as it was, when the
        caller gives no facts (the file's FileFacts, read just before) and they cannot be read."""
        facts = facts or read_item(file, FileFacts)
        self.last_error = None
        self.design_failure = False
        began = self.clock()
        key = self.item_key(hub, project, facts)
        kind = self.kind_of(facts)
        entry = entries.get(key)
        if kind == 'design':
            if getattr(self, '_move_index', None) is None:
                self._move_index = {(e.get('id'), e.get('version')): e
                                    for e in entries.values() if e.get('kind') == 'design'}
            entry = entry or self._move_index.get((str(facts.id), int(facts.versionNumber)))
            moved = entry and (entry.get('move_plan') or entry.get('project') != project.name
                               or entry.get('path') != list(folders) or entry.get('key') != key
                               or self.needs_shorter_path(entry, hub, project, folders, facts))
            if moved and (entry.get('move_plan') or self.valid(entry)):
                old_key = entry['key']
                old_name = entry.get('name')
                if not self.follow_move(entry, hub, project, folders, facts):
                    counts['failed'] += 1
                    return 'failed'
                entries.pop(old_key, None)
                entries[key] = entry
                counts['moved'] = counts.get('moved', 0) + 1
                if entry.get('name') != old_name:
                    counts['renamed'] = counts.get('renamed', 0) + 1
                # Continue through validation: a resumed move may still need a rename,
                # and older versions need the same cleanup as any up-to-date design.
        extension = extension_of(facts) if kind != 'design' else ''
        if entry and entry.get('status') == 'crashed' and not (
                self.retry_electronics if kind == 'electronics' else self.retry_drawings):
            if extension in hand.ENDINGS and not (entry.get('hand') or {}).get('url'):
                hand.note(entry, extension, web_url(file), entry, self.run_info['started'])
                self.record(entry)
            counts['skipped'] += 1
            return 'crashed'
        closed = self.closed_before([entry] if entry and kind == 'design' else ())
        if self.left_out(closed):
            counts['failed'] += 1
            self.log('left out (it closed Fusion): ' + key)
            return 'crashed'
        renamed = False
        if entry and kind == 'design' and entry.get('rename_pending'):
            renamed = self.rename_design(entry, facts)
            if not renamed and entry.get('version') == facts.versionNumber:
                counts['up_to_date'] += 1
                return 'verified'
            # A newer version is exported under the new name; a stuck rename must not block it.
            entry.pop('rename_pending', None)
        if entry and self.valid(entry):
            if kind == 'design' and entry.get('name') != facts.name:
                renamed = self.rename_design(entry, facts)
            if renamed:
                counts['renamed'] = counts.get('renamed', 0) + 1
            count = count_key(entry, 'verified')
            counts[count] = counts.get(count, 0) + 1
            self.log('verified ' + key)
            if self.links_without_versions(entry):
                # Recorded by an earlier version, without the version each link uses (an .f3z
                # needs it): read them again from the cloud file in hand; nothing is opened.
                self.links(file, entry)
                self.record(entry)
            elif self.refreshed:
                self.record(entry)  # its files' times were recorded now; else nothing to save
            self.tidy_older_versions(entry)
            return 'verified'
        previous_drawing = entry if kind in ('drawing', 'electronics') else None
        # Fusion dateModified is a Unix timestamp, retained without conversion.
        entry = {'key': key, 'kind': kind, 'hub': hub.name, 'project': project.name, 'path': list(folders),
                 'name': facts.name, 'id': str(facts.id), 'version': int(facts.versionNumber),
                 'date': date_modified(file), 'files': [], 'status': 'skipped', 'error': None,
                 'attempts': 0}
        owned = set()  # paths this item's earlier record held: it may write over them
        had_archive = False  # its earlier record holds an .f3d: written again, even in a STEP-only run
        previous = entries.get(key)
        if previous is not None:
            if kind == 'design' and previous.get('status') in ('done', 'failed', 'skipped'):
                entry['files'] = list(previous.get('files') or [])
            owned = {info.get('path') for info in recorded_files(entries[key]) if info.get('path')}
            had_archive = any(checks.file_role(info) == ROLE_ARCHIVE for info in entries[key].get('files') or [])
            # The .f3z built beside this version (f3z.py) stays its own: rebuilt, or found up to
            # date, at the end of a run that builds them.
            for fact in ('f3z', 'f3z_older', 'f3z_not_built'):
                if entries[key].get(fact):
                    entry[fact] = entries[key][fact]
            self.replace_entry(entries[key], entry)
        else:
            self.manifest['entries'].append(entry)
            if hasattr(self, '_entry_positions'):
                self._entry_positions[id(entry)] = len(self.manifest['entries']) - 1
        entries[key] = entry
        if extension in hand.ENDINGS:
            hand.note(entry, extension, web_url(file), previous, self.run_info['started'])
        trouble = None
        # Written before Fusion is asked (opening can block it for minutes): the log then shows
        # which item is slow.
        self.log('exporting ' + key)
        if kind == 'drawing':
            trouble = self.export_drawing(hub, project, folders, file, entry, owned, previous_drawing)
        elif kind == 'electronics':
            trouble = self.export_electronics(hub, project, folders, file, entry, owned, previous_drawing)
        elif kind == 'file' and unsupported_reason(facts) is not None:
            # Never handed to Fusion: neither a failure nor something the user left out.
            entry.update(status='unsupported', error=unsupported_reason(facts))
        elif kind == 'file':
            if not self.other_files:
                entry['error'] = 'Not a Fusion design: ' + str(facts.fileExtension or '')
            elif hasattr(self.adapter, 'download'):
                trouble = self.save_file(hub, project, folders, file, entry, entries, owned)
            else:
                entry['error'] = 'Not a Fusion design: ' + str(facts.fileExtension or '')
        else:
            note = self.note_opening(entry, closed, previous)
            try:
                trouble = self.export_design(hub, project, folders, file, entry, key, owned, had_archive)
            except BaseException:
                self.journal.cut(note)
                raise
        if entry['status'] != 'done' and previous is not None:
            if kind == 'design':
                entry['files'] = []  # all from the earlier record: looked at again
            self.keep_files(entry, previous)
        took = self.clock() - began
        if took > SLOW_SECONDS:
            entry['slow_seconds'] = int(round(took))
            self.run_info['slow'] = self.run_info.get('slow', 0) + 1
            self.log('slow (%d s) %s' % (entry['slow_seconds'], key))
        count = count_key(entry, entry['status'])
        counts[count] = counts.get(count, 0) + 1
        if entry['status'] == 'done' and (entry.get('linked_copy') or {}).get('status') == 'saved':
            counts['linked_copies'] = counts.get('linked_copies', 0) + 1
        self.log(entry['status'] + ' ' + key)
        if kind == 'design' and self.phases:
            if took > SLOW_SECONDS:
                entry['step_seconds'] = {name: round(seconds, 1) for name, seconds in self.phases.items()}
            self.log('timing %s %s' % (key, self.phases.line()))
            # Totals over the run (counts only, no names), for "status" and the manifest's runs[].
            totals = self.run_info.setdefault('step_seconds', {})
            for name, seconds in self.phases.items():
                totals[name] = round(totals.get(name, 0.0) + seconds, 1)
            self.run_info['step_designs'] = self.run_info.get('step_designs', 0) + 1
            self.phases.clear()
        if trouble is not None:
            if kind == 'design':
                self.journal.cut(note)
            raise trouble  # the run's final save keeps this entry if the disk still allows
        self.record(entry)  # recorded before anything older is moved or removed
        self.tidy_older_versions(entry)
        return entry['status']

    def export_drawing(self, hub, project, folders, file, entry, owned, previous=None):
        if not self.drawings:
            entry.update(status='skipped', error='Drawing export is switched off')
            return
        if self.run_info.get('drawings_stuck'):
            entry.update(status='skipped', error=DRAWINGS_STUCK)
            return
        kept = [info for info in (previous or {}).get('files') or [] if self.unchanged(info)]
        self.adapter.drawing_paths = []
        try:
            stem, facts = self.destination(hub, project, folders, file, owned=owned)
            entry.update(facts)
            # A synced pending result survives a process crash and is replaced on success.
            pending = dict(entry, files=kept, status='crashed', error='Fusion closed or stopped responding while exporting this drawing, so it is skipped. Export it in Fusion with File > Export, or run again with Retry drawings that closed Fusion.')
            entry.update(pending)
            self.journal.append(pending)
            formats = [fmt for fmt in self.drawing_formats if fmt not in {f.get('role') for f in kept}]
            written = self.adapter.export_drawing(file, stem, formats, getattr(self, 'drawing_cancelled', lambda: False))
            replaced = {str(Path(path).relative_to(self.root).as_posix()) for path in written}
            kept = [info for info in kept if info['path'] not in replaced]
            entry['files'] = kept + [dict(file_info(Path(path), self.root), role=('thumbnail' if str(path).endswith('.png') else Path(path).suffix[1:])) for path in written]
            self.drawing_timeouts = 0
            entry.update(getattr(self.adapter, 'details', {}) or {})
            has_format = any(info.get('role') in ('dxf', 'dwg', 'pdf') for info in entry['files'])
            entry.update(status='done' if has_format else 'failed', error=None if has_format else 'No drawing formats available. Update Fusion to export drawings as DXF/DWG')
        except OpenInFusion as error:
            entry.update(status='skipped', error=str(error), files=kept)
        except Exception as error:
            if isinstance(error, DrawingTimeout):
                self.drawing_timeouts += 1
                if (self.drawing_timeouts >= DRAWING_TIMEOUT_LIMIT
                        or getattr(self.adapter, 'drawing_stuck', False)):
                    self.run_info['drawings_stuck'] = True
                    self.log('drawings stopped: Fusion is stuck')
            else:
                self.drawing_timeouts = 0
            partial = getattr(self.adapter, 'drawing_paths', [])
            written = [dict(file_info(Path(path), self.root), role=Path(path).suffix[1:]) for path in partial]
            entry['files'] = [info for info in kept if info['path'] not in {i['path'] for i in written}] + written
            entry.update(status='failed', error=str(error))
            if self.drawing_cancelled():
                entry['status'] = 'skipped'
                self.run_info.update(cancelled=True, canceled=True)
            return self.trouble(error)

    def export_electronics(self, hub, project, folders, file, entry, owned, previous=None):
        """One electronics file (.fbrd, .fsch, .flbr; a .fprj only holds the other two). Like a
        drawing: a crash marker is recorded before Fusion is asked, the file is opened alone, waited
        for within a bound and closed without saving; a failure is recorded and the run goes on."""
        extension = extension_of(file)
        entry['extension'] = extension
        if not ELECTRONICS_FORMATS[extension]:
            entry.update(status='done', error=None, covered=ELECTRONICS_COVERED)
            return
        if self.run_info.get('electronics_stuck'):
            entry.update(status='skipped', error=ELECTRONICS_STUCK)
            return
        kept = [info for info in (previous or {}).get('files') or [] if self.unchanged(info)]
        self.adapter.electronics_paths = []
        try:
            stem, facts = self.destination(hub, project, folders, file, owned=owned)
            entry.update(facts)
            pending = dict(entry, files=kept, status='crashed', error='Fusion closed or stopped responding while exporting this electronics file, so it is skipped. Export it in Fusion with File > Export, or run again with Retry electronics files that closed Fusion.')
            entry.update(pending)
            self.journal.append(pending)
            formats = [fmt for fmt in ELECTRONICS_FORMATS[extension] if fmt not in {f.get('role') for f in kept}]
            written = self.adapter.export_electronics(file, stem, formats, getattr(self, 'drawing_cancelled', lambda: False))
            details = dict(getattr(self.adapter, 'details', {}) or {})
            replaced = {str(Path(path).relative_to(self.root).as_posix()) for path in written}
            kept = [info for info in kept if info['path'] not in replaced]
            entry['files'] = kept + [dict(file_info(Path(path), self.root), role=Path(path).suffix[1:]) for path in written]
            self.electronics_timeouts = 0
            entry.update(details)
            entry.update(status='done', error=None)
        except ElectronicsUnavailable as error:
            entry.update(status='unsupported', error=str(error), files=kept)
        except OpenInFusion as error:
            entry.update(status='skipped', error=str(error), files=kept)
        except Exception as error:
            if isinstance(error, ElectronicsTimeout):
                self.electronics_timeouts += 1
                if (self.electronics_timeouts >= ELECTRONICS_TIMEOUT_LIMIT
                        or getattr(self.adapter, 'electronics_stuck', False)):
                    self.run_info['electronics_stuck'] = True
                    self.log('electronics stopped: Fusion is stuck')
            else:
                self.electronics_timeouts = 0
            partial = getattr(self.adapter, 'electronics_paths', [])
            entry['files'] = kept + [dict(file_info(Path(path), self.root), role=Path(path).suffix[1:]) for path in partial]
            entry.update(status='failed', error=str(error))
            if self.drawing_cancelled():
                entry['status'] = 'skipped'
                self.run_info.update(cancelled=True, canceled=True)
            return self.trouble(error)

    def index_version(self, entry):
        if entry.get('kind', 'design') == 'design':
            self._versions_by_id.setdefault(str(entry.get('id')), {})[entry['key']] = entry

    def tidy_older_versions(self, newest):
        """Unless older_versions is OLDER_KEEP, after newest (a design's entry for the version in
        the account) is done: move (OLDER_MOVE) or delete (OLDER_DELETE) what this export wrote
        for that design's older versions. Only:
        - when newest is a finished design entry, complete (complete()) and without a STEP failure
          (a STEP Fusion would not write leaves the older versions as they are);
        - files recorded in the manifest (files and thumbnail) of entries of the same design (cloud
          id) with a lower version number: never a file the manifest does not list, never another
          item's, never one another entry also records, never a path outside the export folder;
        - when every such file of that older entry still matches its record (size and SHA-256;
          size and modified time when no SHA-256 was recorded); otherwise none of that entry's
          files are touched and it records kept (KEPT_CHANGED or another reason).
        The older entry stays in the manifest: status MOVED with moved (the date) and moved_files
        (each file's path and moved_to, its new relative path), or status REMOVED with removed and
        removed_files. A file that cannot be moved or deleted stays recorded (move_error or
        remove_error says why) and is tried again on the next run; the run goes on. An entry left
        half done that way is finished the way it was begun, whatever this run's choice."""
        if self.older_versions == OLDER_KEEP:
            return
        if newest.get('kind', 'design') != 'design' or newest.get('status') != 'done':
            return
        if not complete(newest) or newest.get('step') == STEP_FAILED or not isinstance(newest.get('version'), int):
            return
        # Build once per run, then keep replacements current in record(). Looking through
        # every unrelated design here made an unchanged rerun quadratic.
        if self._versions_by_id is None:
            self._versions_by_id = {}
            for entry in self.manifest['entries']:
                self.index_version(entry)
        older = [entry for entry in self._versions_by_id.get(str(newest.get('id')), {}).values()
                 if entry is not newest and entry.get('kind', 'design') == 'design'
                 and str(entry.get('id')) == str(newest.get('id'))
                 and isinstance(entry.get('version'), int) and entry['version'] < newest['version']
                 and (entry.get('status') == 'done'
                      or (entry.get('status') == 'failed' and entry.get('files'))  # kept by a failed attempt
                      or (entry.get('status') in (REMOVED, MOVED) and self.older_files(entry)))]
        if not older:
            return
        if self._older_index is None:
            self._older_index = ({}, Counter(), Counter())
            for entry in self.manifest['entries']:
                self.index_older_entry(entry)
        for entry in older:
            # A rename can have moved only some files before interruption. Finish its
            # journaled plan before using the recorded paths to retire this version.
            if entry.get('rename_pending') and not self.rename_design(entry, None):
                continue
            own = Counter(self.resolve_older_path(path) for path in self._older_index[0][entry.get('key', id(entry))])
            totals = self._older_index[2]
            protected = {path for path, count in own.items() if totals[path] - count > 0}
            status = entry.get('status')
            if status == MOVED or (status in ('done', 'failed') and self.older_versions == OLDER_MOVE):
                self.move_version(entry, protected)
            else:
                self.remove_version(entry, protected)

    def resolve_older_path(self, relative):
        """Resolve each recorded spelling once during a run, including failed resolutions."""
        if relative not in self._older_resolved:
            try:
                value = os.path.normcase(str((self.root / relative).resolve()))
            except (OSError, RuntimeError):
                value = None
            self._older_resolved[relative] = value
        return self._older_resolved[relative]

    def index_older_entry(self, entry):
        """Update reference counts from this entry alone when its journal record changes."""
        entries, paths, resolved = self._older_index
        key = entry.get('key', id(entry))
        current = Counter({info['path'] for info in self.older_files(entry) if info.get('path')})
        previous = entries.get(key, Counter())
        for path in previous.keys() | current.keys():
            change = current[path] - previous[path]
            paths[path] += change
            resolved[self.resolve_older_path(path)] += change
        entries[key] = current

    def removable(self, info, protected):
        """(full path, None) when this recorded file may be removed; (None, None) when it is gone
        already; (None, reason) when it must be kept."""
        relative = info.get('path')
        if not relative or relative in protected:
            return None, KEPT_SHARED
        path = Path(os.path.normpath(str(self.root / relative)))
        canonical = self.resolve_older_path(relative)
        if canonical is None:
            return None, KEPT_OUTSIDE
        if canonical in protected:
            return None, KEPT_SHARED
        resolved = Path(canonical)
        root = Path(os.path.normcase(str(self.root.resolve())))
        if (path == self.root or not path.is_relative_to(self.root)
                or not resolved.is_relative_to(root)
                or resolved == root
                or (resolved.relative_to(root).parts
                    and resolved.relative_to(root).parts[0].casefold() == OLDER_FOLDER.casefold())):
            return None, KEPT_OUTSIDE
        try:
            stat = os.lstat(long_path(path))
        except FileNotFoundError:
            return None, None
        except OSError as error:
            return None, 'kept: could not be read (%s)' % (error.strerror or type(error).__name__)
        if not S_ISREG(stat.st_mode):
            return None, KEPT_NOT_FILE
        if info.get('bytes') is None or stat.st_size != info['bytes']:
            return None, KEPT_CHANGED
        if info.get('sha256'):
            try:
                same = checks.file_sha256(path) == info['sha256']
            except OSError as error:
                return None, 'kept: could not be read (%s)' % (error.strerror or type(error).__name__)
        else:
            same = info.get('mtime_ns') is not None and stat.st_mtime_ns == info['mtime_ns']
        return (path, None) if same else (None, KEPT_CHANGED)

    @staticmethod
    def older_files(entry):
        infos = recorded_files(entry)
        for info in entry.get('f3z_older') or []:
            if info.get('kept_as'):
                infos.append(dict(info, path=info['kept_as'], role='f3z_bundle'))
        return infos

    @staticmethod
    def retire_older_bundles(entry, gone):
        for info in entry.get('f3z_older') or []:
            if info.get('kept_as') in gone:
                target = gone[info.pop('kept_as')]
                if target is None:
                    info['removed'] = now()
                else:
                    info['moved_to'] = target

    def older_plan(self, entry, protected, action):
        """([(info, full path (or None), None), ...], the run's tally for action) for an older
        version whose recorded files may all be moved or deleted; (None, tally) when one must be
        kept (the entry then records why: kept)."""
        plan = [(info,) + self.removable(info, protected) for info in self.older_files(entry)]
        kept = next((reason for _, _, reason in plan if reason), None)
        tally = self.run_info.setdefault(action, dict(versions=0, files=0, kept=0, errors=0))
        if not kept:
            return plan, tally
        tally['kept'] += 1
        if entry.get('kept') != kept:
            entry['kept'] = kept
            self.log('older version %s %s' % (entry.get('key'), kept))
            self.record(entry)
        return None, tally

    def older_target(self, relative, info, recover=False):
        """(relative path in the Older versions folder, whether the file is there already) for a
        recorded file: OLDER_FOLDER/<its relative path> (shorter on Windows if need be: older_path), or with " (2)", " (3)"... before the
        extension when that name is taken by another file. A file there matching its recorded size
        and SHA-256 (or modified time without a hash) was moved before its record was saved
        only when recover is true (the original is missing). With an original still present,
        even an identical destination belongs to someone else and must stay untouched."""
        base = older_path(self.root, relative, self.platform)
        candidate, number = base, 1
        while True:
            try:
                stat = os.lstat(long_path(candidate))
            except FileNotFoundError:
                return candidate.relative_to(self.root).as_posix(), False
            if (recover and S_ISREG(stat.st_mode) and stat.st_size == info.get('bytes')
                    and (checks.file_sha256(candidate) == info['sha256'] if info.get('sha256')
                         else info.get('mtime_ns') is not None and stat.st_mtime_ns == info['mtime_ns'])):
                return candidate.relative_to(self.root).as_posix(), True
            number += 1
            candidate = numbered(base, number)

    def move_version(self, entry, protected):
        """Move one older version's recorded files into the Older versions folder (see
        tidy_older_versions). Moved within the export folder (one disk), never copied."""
        plan, tally = self.older_plan(entry, protected, MOVED)
        if plan is None:
            return
        # Save the action before touching files, so a crash followed by delete still
        # finishes this move rather than deleting its remaining files.
        entry.update(status=MOVED, moved=now())
        self.record(entry)
        gone, errors, moved = [], [], 0
        for info, path, _ in plan:
            relative = info.get('path')
            try:
                target, there = self.older_target(relative, info, recover=path is None)
                if path is not None:
                    full = self.root / target
                    if not full.resolve().is_relative_to(self.root.resolve()):
                        raise OSError('Older versions destination is outside the export folder')
                    os.makedirs(long_path(full.parent), exist_ok=True)
                    os.replace(long_path(path), long_path(full))
                    moved += 1
                elif not there:
                    target = None  # gone already, and not in the Older versions folder
            except OSError as error:
                errors.append('%s: %s' % (relative, error.strerror or type(error).__name__))
                continue
            gone.append((info, target))
        if errors and not gone:
            # Nothing could be moved: all files stay recorded for the next run.
            entry['move_error'] = errors[0]
            tally['errors'] += 1
            self.log('older version %s: could not move %s' % (entry.get('key'), '; '.join(errors)))
            self.record(entry)
            return
        taken = set(id(info) for info, _ in gone)
        entry.setdefault('moved_files', []).extend(
            dict(path=info.get('path'), moved_to=target, role=checks.file_role(info), bytes=info.get('bytes'),
                 sha256=info.get('sha256'))
            for info, target in gone)
        for info, _ in gone:
            self.remove_emptied_folders(info['path'])
        self.retire_older_bundles(entry, {info['path']: target for info, target in gone})
        entry['files'] = [info for info in entry.get('files') or [] if id(info) not in taken]
        if id(entry.get('thumbnail')) in taken:
            entry.pop('thumbnail')
        if id(entry.get('f3z')) in taken:
            entry.pop('f3z')
        entry.update(status=MOVED, moved=now())
        entry.pop('kept', None)
        entry.pop('long_path', None)
        if errors:
            entry['move_error'] = errors[0]
            tally['errors'] += 1
            self.log('older version %s: could not move %s' % (entry.get('key'), '; '.join(errors)))
        else:
            entry.pop('move_error', None)
        if moved:  # (files moved by a run that stopped before saving its record are not counted)
            tally['versions'] += 1
            tally['files'] += moved
        self.log('moved older version %s to %s (%s)' % (entry.get('key'), OLDER_FOLDER, plural(moved, 'file')))
        self.record(entry)

    def remove_version(self, entry, protected):
        """Delete one older version's recorded files (see tidy_older_versions)."""
        plan, tally = self.older_plan(entry, protected, REMOVED)
        if plan is None:
            return
        entry.update(status=REMOVED, removed=now())
        self.record(entry)
        gone, errors, removed = [], [], 0
        for info, path, _ in plan:
            if path is not None:
                try:
                    os.unlink(long_path(path))
                    removed += 1
                except FileNotFoundError:
                    pass
                except OSError as error:
                    errors.append('%s: %s' % (info.get('path'), error.strerror or type(error).__name__))
                    continue
            gone.append(info)
        if errors and not gone:
            # Nothing could be removed: all files stay recorded for the next run.
            entry['remove_error'] = errors[0]
            tally['errors'] += 1
            self.log('older version %s: could not remove %s' % (entry.get('key'), '; '.join(errors)))
            self.record(entry)
            return
        taken = set(id(info) for info in gone)
        entry.setdefault('removed_files', []).extend(
            dict(path=info.get('path'), role=checks.file_role(info), bytes=info.get('bytes')) for info in gone)
        for info in gone:
            self.remove_emptied_folders(info['path'])
        self.retire_older_bundles(entry, {info['path']: None for info in gone})
        entry['files'] = [info for info in entry.get('files') or [] if id(info) not in taken]
        if id(entry.get('thumbnail')) in taken:
            entry.pop('thumbnail')
        if id(entry.get('f3z')) in taken:
            entry.pop('f3z')
        entry.update(status=REMOVED, removed=now())
        entry.pop('kept', None)
        entry.pop('long_path', None)
        if errors:
            entry['remove_error'] = errors[0]
            tally['errors'] += 1
            self.log('older version %s: could not remove %s' % (entry.get('key'), '; '.join(errors)))
        else:
            entry.pop('remove_error', None)
        if removed:  # (files already gone, as after a run that stopped midway, are not counted)
            tally['versions'] += 1
            tally['files'] += removed
        self.log('removed older version %s (%s)' % (entry.get('key'), plural(removed, 'file')))
        self.record(entry)

    @staticmethod
    def links_without_versions(entry):
        """Whether a design entry records links but not the version each one uses (written
        before links recorded their version), or links to a design that was still being uploaded."""
        references = entry.get('references')
        return (entry.get('kind') == 'design' and bool(references)
                and any(isinstance(link, dict) and (link.get('version') is None or link.get('id') is None
                                                     or is_unfinished_upload(link['id'])) for link in references))

    def links(self, file, entry):
        """Record a design's links on its entry: references (the linked designs, by id and name),
        has_references, and references_out_of_date. Read from the cloud file in hand, never by
        opening anything; reading them never stops, fails, or skips an export (unknown is None).
        When Fusion raises on reading them, references_unreadable is true and
        references_error holds the first error's text; the design is exported all the same."""
        problems = []
        entry.update(reference_facts(file, problems))
        if hasattr(self.adapter, 'references'):
            try:
                entry['references'] = self.adapter.references(file)
            except Exception as error:
                entry['references'] = None
                problems.append(str(error) or type(error).__name__)
        if entry.get('references') and entry.get('has_references') is None:
            entry['has_references'] = True
        if problems:
            entry.update(references_unreadable=True, references_error=problems[0])
            self.log('could not read the links of ' + entry['key'] + ': ' + problems[0])

    def export_design(self, hub, project, folders, file, entry, key, owned=(), had_archive=False, place=None):
        """Write a design's .f3d and (when self.step) its STEP (two attempts); the Trouble that stops the
        run, or None. A STEP Fusion would not write leaves the .f3d done, with a warning. Without
        self.archive only the STEP is written (and must be: else the design failed), unless
        had_archive (its earlier record holds an .f3d, which is never left behind unrecorded).

        A design with links (see links()) that fails to open or export gets the plain reason
        link_reason() in error, and Fusion's own message in fusion_error: the usual cause is a
        linked design that was deleted, moved, or cannot be read. The export is attempted as
        for any design; only the reason differs.

        place() gives the stem of an earlier version (export_version), instead of destination().
        Its links are not recorded: an earlier version is no part of the link map."""
        phases = self.phases
        phases.start()
        begin = getattr(self.adapter, 'begin_step', None)
        if begin is not None:
            begin('references')
        if place is None:
            self.links(file, entry)
        else:
            entry['has_references'] = reference_facts(file)['has_references']
        phases.lap('references')
        self.design_archive = bool(self.archive or had_archive)
        before = list(entry['files'])
        for attempt in range(2):
            entry['attempts'] = attempt + 1
            began = self.clock()
            for fact in ('linked_occurrences', 'linked_copy', 'links_broken', 'step', 'step_error', 'step_note',
                         'step_includes_hidden', 'step_hidden_error', 'surface_bodies', 'mesh_bodies', 'archive',
                         'up_axis', 'up_axis_error'):
                entry.pop(fact, None)  # an earlier attempt's (or run's)
            try:
                if place is None:
                    stem, facts = self.destination(hub, project, folders, file, owned=owned)
                    entry.update(facts)
                else:
                    stem = place()
                written = self.export_checked(file, stem, entry)
                roles = [(path, design_role(path)) for path in written]
                archives = [path for path, role in roles if role == ROLE_ARCHIVE]
                steps = [path for path, role in roles if role == ROLE_STEP]
                linked = [path for path, role in roles if role == ROLE_LINKED]
                pictures = [path for path, role in roles if role == ROLE_THUMBNAIL]
                details = dict(getattr(self.adapter, 'details', None) or {})
                step_error = details.pop('step_error', None)
                if not self.design_archive:
                    details['archive'] = ARCHIVE_OFF
                # Quick checks now: a broken archive is retried; a STEP missing bodies is a warning
                # (an empty one of a design with no solid bodies only a note); a STEP Fusion would
                # not write (or wrote incomplete) leaves the .f3d standing.
                phases.lap('fusion')  # whatever the adapter did not time itself
                facts = checks.inline(archives)
                if steps:
                    try:
                        more = checks.inline(steps, details)
                    except checks.BadExport as error:
                        step_error = str(error)
                        for path in steps:
                            try:
                                os.unlink(long_path(path))
                            except OSError:
                                pass
                        steps = []
                    else:
                        facts['step_solids'] = more['step_solids']
                        facts['warnings'] += more['warnings']
                        if more.get('step_note'):
                            facts['step_note'] = more['step_note']
                elif self.step and step_error is None:
                    step_error = 'Fusion wrote no STEP file'
                if not self.design_archive:
                    if not steps:  # nothing to show for it: the design failed (tried again)
                        raise StepNotWritten('Fusion could not write the STEP file: %s' % step_error)
                    facts['archive'] = ARCHIVE_OFF
                paths = archives + steps + [p for p, role in roles if role in EXTRA_ROLES]
                if not self.step and not steps:
                    facts['step'] = STEP_OFF
                elif step_error is not None:
                    facts.update(step=STEP_FAILED, step_error=step_error)
                    facts['warnings'].append(STEP_FAILED_WARNING)
                    self.log('STEP not written ' + key + ': ' + step_error)
                linked = self.check_linked(linked, details)
                # Files get the design's date first, then are recorded with that time.
                self.set_times(paths + linked + pictures, file)
                entry['files'] = [dict(file_info(Path(path), self.root), role=design_role(path))
                                  for path in paths + linked]
                entry.pop('thumbnail', None)
                if pictures:
                    entry['thumbnail'] = dict(file_info(Path(pictures[0]), self.root), role=ROLE_THUMBNAIL)
                entry.update(details)
                entry.update(facts)
                entry.update(status='done', error=None)
                entry.pop('fusion_error', None)
                self.mark_long_path(entry)
                phases.lap('record')
                return self.alarm
            except DesignCanceled:
                raise
            except NonDesign as error:
                if self.error_callback:
                    self.error_callback(key, error)
                forget_frames(error)
                entry.update(status='skipped', error=str(error))
                entry.pop('fusion_error', None)
                return self.alarm
            except Exception as error:
                if self.error_callback:
                    self.error_callback(key, error)
                forget_frames(error)
                entry.update(status='failed', error=str(error), files=list(before))  # see keep_files
                entry.pop('fusion_error', None)
                self.design_failure = isinstance(error, DesignProblem)
                self.last_error = str(error)
                self.log('attempt failed ' + key + ': ' + str(error))
                if self.alarm is not None:
                    return self.alarm  # never tried again: the run stops
                trouble = self.trouble(error)
                if trouble is not None:
                    return trouble  # a second attempt cannot succeed either
                if entry.get('has_references') and not isinstance(error, (OpenInFusion, ValueError, StepNotWritten)):
                    entry.update(error=link_reason(len(entry.get('references') or [])), fusion_error=str(error))
                if self.clock() - began > NO_RETRY_SECONDS:
                    # Another attempt would block Fusion as long again; the next run tries again.
                    self.log('not retried in this run (the attempt took %d s) %s' % (self.clock() - began, key))
                    break
        return None

    def longest_suffix(self):
        """The longest suffix a design's stem gets in this run, for the path-length checks: the
        experimental copy's only while it is on, so the default layout is as before it existed."""
        if self.electronics:
            return ' schematic.pdf'
        return LINKED_SUFFIX if self.linked_copies else '.step'

    def export_checked(self, file, stem, entry):
        """adapter.export(file, stem), guarded: when the adapter removed links in memory
        (details['links_broken']), the cloud file’s version numbers plus its date (cloud_state, read
        before and after) must be the same; if not, the entry gets account_changed: true, the log
        an error, and self.alarm the Trouble that stops the run. Nothing is ever saved, so this
        should never happen; if it does, the run must not go on."""
        for name, value in (('phases', self.phases), ('linked_copies', self.linked_copies), ('step', self.step),
                            ('archive', getattr(self, 'design_archive', self.archive))):
            try:
                setattr(self.adapter, name, value)
            except AttributeError:
                pass
        kept = []
        if entry.get('files'):
            # Both resolved: a mapped drive, a link, or a short name makes the real path differ.
            real_root = self.root.resolve()
            for info in entry.get('files', []):
                try:
                    path = self.root / info['path']
                    if path.resolve().is_relative_to(real_root) and file_info(path, self.root)['sha256'] == info.get('sha256') and os.stat(long_path(path)).st_size == info.get('bytes'):
                        kept.append(str(path))
                except OSError:
                    pass
        self.adapter.keep_roles = {design_role(p) for p in kept}
        self.adapter.readable_details = self.readable_details
        self.adapter.design_formats = self.design_formats
        before = cloud_state(file)
        try:
            write = self.adapter.export_version if entry.get('kind') == VERSION else self.adapter.export
            return kept + write(file, stem)
        finally:
            details = getattr(self.adapter, 'details', None) or {}
            if details.get('links_broken'):
                after = cloud_state(file)
                if before is not None and after is not None and tuple(after) != tuple(before):
                    entry['account_changed'] = True
                    self.alarm = Trouble('account_changed', ACCOUNT_CHANGED)
                    self.log('ERROR account changed after removing links in memory %s: before %s, after %s'
                             % (entry.get('key'), json.dumps(list(before)), json.dumps(list(after))))
                    if self.error_callback:
                        self.error_callback(entry.get('key'), RuntimeError(ACCOUNT_CHANGED))

    def check_linked(self, linked, details):
        """The copy with linked parts, if it opens as an archive; a broken one is removed and the
        reason recorded (the design's own files stand)."""
        kept = []
        for path in linked:
            try:
                problems, _, _ = checks.archive_facts(path, full=False)
            except OSError as error:
                problems = ['archive is not a zip: ' + str(error)]
            broken = [problem for problem in problems if problem.startswith('archive is not a zip')]
            if not broken:
                kept.append(path)
                continue
            try:
                os.unlink(long_path(path))
            except OSError:
                pass
            copy = details.setdefault('linked_copy', {})
            copy.update(status='skipped', reason='The copy with linked parts was damaged: ' + broken[0])
        return kept

    def save_file(self, hub, project, folders, file, entry, entries, owned=()):
        """Save another file (PDF, upload) as Fusion hands it out, under its own name.
        Anything Fusion does not hand out is a skip with the reason (it is tried again on the next
        run); only a full disk or a lost output folder is a failure. Returns the Trouble that
        stops the run, or None."""
        entry['attempts'] = 1
        try:
            target, facts = self.file_destination(hub, project, folders, file, owned)
            entry.update(facts)
            path = Path(self.adapter.download(file, target))
            self.set_times([path], file)
            entry['files'] = [file_info(path, self.root)]
            entry.update(status='done', error=None)
            self.mark_long_path(entry)
            self.drop_replaced(entry, entries)
            return None
        except NotSaved as error:
            forget_frames(error)
            entry.update(status='skipped', error=str(error), files=[])
            return None
        except Exception as error:
            if self.error_callback:
                self.error_callback(entry['key'], error)
            forget_frames(error)
            self.log('saving failed ' + entry['key'] + ': ' + str(error))
            trouble = self.trouble(error)
            if trouble is not None:
                entry.update(status='failed', error=str(error), files=[])
                self.last_error = str(error)
                return trouble
            entry.update(status='skipped', error='Not saved: ' + str(error), files=[])
            return None


class NonDesign(Exception):
    """A file opened successfully but contains no Fusion Design product."""


class OpenInFusion(RuntimeError):
    """The design is open in Fusion in a way that stops its export (unsaved edits,
    another version); the message says what to do. Not a link problem."""


class DesignProblem(OpenInFusion):
    """One design is blocked by its own open document (unsaved changes, another version open),
    not by Fusion or the connection: it does not count toward FAILURES_IN_A_ROW."""


class DesignCanceled(Exception):
    """Stop at a safe boundary without recording a partial design."""


class StepNotWritten(RuntimeError):
    """Only the STEP was asked for and Fusion did not write it: the design has nothing to show
    for it and fails (a reason about the design itself, never about its links)."""


class NotSaved(Exception):
    """Fusion did not hand out another file (not a design); the message says why."""


class DrawingTimeout(NotSaved):
    """A drawing did not finish opening within fusion.DRAWING_OPEN_TIMEOUT."""


class ElectronicsTimeout(NotSaved):
    """An electronics file did not finish opening within fusion.ELECTRONICS_OPEN_TIMEOUT."""


class ElectronicsUnavailable(NotSaved):
    """This Fusion has no electronics API (it needs Fusion from May 2026 or later): recorded as
    unsupported, not as a failure."""

def drawings_last(items, electronics=False, defer=lambda item: False, last=lambda item: False):
    """items with the drawings after everything else and, when the Electronics option is on, the
    electronics files after those (the riskiest items last). Deferred designs keep their
    relative order and come before the drawings; all other items stream as before. The designs for
    which last(item) holds (they closed Fusion before) come after everything."""
    def group(item):
        try:
            if last(item):
                return closers
            if is_drawing(item[3]):
                return drawings
            if electronics and is_electronics(item[3]):
                return boards
            return delayed if defer(item) else None
        except Exception:
            return None  # cannot be read now: whoever takes the item finds out and reports it
    delayed, drawings, boards, closers = [], [], [], []
    for item in items:
        later = group(item)
        if later is None:
            yield item
        else:
            later.append(item)
    yield from delayed
    yield from drawings
    yield from boards
    yield from closers
