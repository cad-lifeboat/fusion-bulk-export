"""manifest.journal: one JSON line per finished item, so manifest.json need not be rewritten
after every design.

The exporter appends each finished entry here (flushed and synced at once) and rewrites the
full manifest.json only now and then. If Fusion or the computer stops mid-run, the next run
replays the journal over manifest.json, saves, and empties the journal. Replaying twice is
harmless: an entry replaces the one with the same key.

Before Fusion is asked to open a design it also appends a note: the entry the design gets if
Fusion closes now ("opening" instead of "entry"). The design's own entry follows when it ends; a
note that is still the last line means that Fusion closed, or the computer stopped, in the middle.
"""
import json
import os
import time

from .names import long_path


class Journal:
    def __init__(self, path):
        self.path = path
        self.opened = None  # set by read(): the entry of a note that nothing followed

    def append(self, entry):
        record = dict(entry=entry)
        if entry.get('kind') == 'drawing' and entry.get('status') == 'crashed':
            # started: when Fusion was asked to open it; scripts/autorun.py reads it to tell a drawing
            # that blocks Fusion for good (no deadline inside Fusion can catch that).
            record.update(event='drawing-start', key=entry['key'], started=time.time())
        elif entry.get('kind') == 'electronics' and entry.get('status') == 'crashed':
            record.update(event='electronics-start', key=entry['key'], started=time.time())
        self.write(record)

    def note(self, entry):
        """Say, before Fusion is asked, what becomes of a design if Fusion closes now. Returns where
        the note begins, for cut()."""
        return self.write(dict(event='opening', opening=entry))

    def write(self, record):
        line = json.dumps(record, ensure_ascii=False, separators=(',', ':'))
        with open(long_path(self.path), 'a+b') as stream:
            # Separate a previous torn record before appending a complete one.
            stream.seek(0, os.SEEK_END)
            if stream.tell():
                stream.seek(-1, os.SEEK_END)
                if stream.read(1) != b'\n':
                    stream.write(b'\n')
            start = stream.seek(0, os.SEEK_END)
            stream.write((line + '\n').encode('utf-8'))
            stream.flush()
            os.fsync(stream.fileno())
        return start

    def cut(self, start):
        """Remove the note that begins at start, the last line: its design ended in another way than
        with an entry. Works on a full disk too. Best effort: a note left behind only makes the
        next run take that design last."""
        try:
            with open(long_path(self.path), 'r+b') as stream:
                stream.truncate(start)
                os.fsync(stream.fileno())
        except OSError:
            pass

    def read(self, log=None):
        """Entries in the order written; self.opened is then the entry of a note at the very end,
        or None. A line cut short by a crash is ignored."""
        self.opened = None
        try:
            with open(long_path(self.path), 'rb') as stream:
                text = stream.read()
        except FileNotFoundError:
            return []
        entries = []
        damaged = 0
        for line in text.split(b'\n'):
            if not line:
                continue
            try:
                record = json.loads(line.decode('utf-8'))
            except (ValueError, RecursionError):
                damaged += 1
                continue
            if isinstance(record, dict) and isinstance(record.get('entry'), dict) and isinstance(record['entry'].get('key'), str):
                entries.append(record['entry'])
                self.opened = None
            elif (isinstance(record, dict) and isinstance(record.get('opening'), dict)
                    and isinstance(record['opening'].get('key'), str)):
                self.opened = record['opening']
            else:
                damaged += 1
        if damaged and log is not None:
            log('Journal recovery: ignored %d damaged records.' % damaged)
        return entries

    def clear(self):
        """Called after manifest.json has been saved with everything in the journal."""
        try:
            os.unlink(long_path(self.path))
        except FileNotFoundError:
            pass


def replay(manifest, entries):
    """Apply journal entries to manifest['entries'] (the same key is replaced). Returns how many."""
    positions = {entry['key']: index for index, entry in enumerate(manifest['entries'])}
    # A design's cloud id and version survive a move to another project, while its
    # manifest key changes. Replace that earlier record too during crash recovery.
    designs = {(entry.get('id'), entry.get('version')): entry['key']
               for entry in manifest['entries'] if entry.get('kind') == 'design'}
    for entry in entries:
        if entry.get('kind') == 'design':
            identity = (entry.get('id'), entry.get('version'))
            previous = designs.get(identity)
            if previous is not None and previous != entry['key'] and previous in positions:
                manifest['entries'][positions.pop(previous)] = None
            designs[identity] = entry['key']
        if entry['key'] in positions:
            manifest['entries'][positions.pop(entry['key'])] = None
        manifest['entries'].append(entry)
        positions[entry['key']] = len(manifest['entries']) - 1
    manifest['entries'] = [entry for entry in manifest['entries'] if entry is not None]
    return len(entries)
