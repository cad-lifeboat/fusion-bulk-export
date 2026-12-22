"""What earlier runs could not read or left out, kept until a later run has looked there again.

A run records its own gaps in its runs[] record: discovery_errors (places and items that could not
be read) and upload_gaps (designs Fusion was still uploading). A later run may look somewhere else
(another project or folder), or be cut off before it gets there. The gaps of the places it did not
look at move to the manifest's top-level earlier_gaps: one record per folder, project, or hub.

A record: path (names of the hub, project, and folders), ids (their cloud ids, null where not
known), error, and what is missing there: folder (true: the place itself could not be listed), items
(how many of its items could not be read), and unfinished_uploads. waits_for and uploads_of name
the designs (or chosen projects) a record of a design list stands for: it goes when those were met,
as such a run never looks at a whole folder.

Places are matched by their ids; by name only where an id is not known (older manifests).
Standard library only (the command-line scripts use it too)."""
import json

FOLDER, ITEMS, UPLOADS = 'folder', 'items', 'unfinished_uploads'
WAITS = {ITEMS: 'waits_for', UPLOADS: 'uploads_of'}
PROJECT = 'project:'  # before a project's id in waits_for; the others are ids of designs


def place_keys(path, ids=None):
    """The keys a place can be recorded under, the best known one first."""
    path = tuple(str(name) for name in path)
    ids = [None if identity is None else str(identity) for identity in ids or ()][:len(path)]
    ids += [None] * (len(path) - len(ids))
    if not path:
        return [()]
    project = ids[1] if len(path) > 1 else None
    keys = []
    if ids[-1] is not None:
        keys.append(('id', min(len(path), 3), project if len(path) > 2 else None, ids[-1]))
    if len(path) > 2 and project is not None:
        keys.append(('names', project, path[2:]))
    keys.append(('names', path[:2], path[2:]))
    return keys


def project_ids(manifest):
    """{(hub name, project name): [hub id, project id]} from the exported items, for records of
    older versions, which hold names only. Names used by two projects are left out."""
    found = {}
    for entry in manifest.get('entries') or []:
        names = (entry.get('hub'), entry.get('project'))
        try:
            ids = json.loads(entry['key'])[:2]
        except (KeyError, TypeError, ValueError):
            continue
        if len(ids) == 2 and found.setdefault(names, ids) != ids:
            found[names] = None
    return {names: ids for names, ids in found.items() if ids}


def run_gaps(run):
    """The gaps a run found itself, in the form of earlier_gaps."""
    problems = run.get('discovery_errors')
    for problem in problems if isinstance(problems, list) else []:
        if not isinstance(problem, dict) or problem.get('deleted'):
            continue
        path = problem.get('path') or []
        record = dict(path=[path] if isinstance(path, str) else list(path), ids=problem.get('ids'),
                      error=str(problem.get('error') or ''))
        if problem.get('items'):
            record[ITEMS] = problem['items']
            if problem.get('waits_for'):
                record['waits_for'] = list(problem['waits_for'])
        else:
            record[FOLDER] = True
        yield record
    for record in run.get('upload_gaps') or []:
        if isinstance(record, dict):
            yield record


class EarlierGaps:
    """The gaps of all runs in manifest so far. The next run takes away what it looked at.

    turns(), folder_listed(), and children() are told how that run gets on; finish() decides what
    only a whole run can say (hubs, and places that are no longer in the account)."""
    def __init__(self, manifest):
        self.records = {}
        self.waiting = {}  # an id in waits_for or uploads_of -> the keys of the records that hold it
        runs = manifest.get('runs') or []
        records = [record for record in manifest.get('earlier_gaps') or [] if isinstance(record, dict)]
        if runs:
            records += run_gaps(runs[-1])
        names = None
        for record in records:
            path, ids = list(record.get('path') or []), list(record.get('ids') or [])
            ids = (ids + [None] * len(path))[:len(path)]
            if len(path) > 1 and ids[1] is None:
                if names is None:
                    names = project_ids(manifest)
                ids[:2] = names.get(tuple(path[:2])) or ids[:2]
            self.add(record, path, ids)
        self.above = set()  # every place above one of the records
        for record in self.records.values():
            for depth in range(2, len(record['path'])):
                self.above.add(place_keys(record['path'][:depth], record['ids'][:depth])[0])
        self.below = {}  # a place above -> (ids, names) of its folders, and whether it was chosen
        self.taken, self.listed, self.held = {}, {}, set()
        self.met_ids, self.projects = set(), set()
        self.reading, self.later = None, False

    def add(self, record, path, ids):
        key = place_keys(path, ids)[0]
        known = self.records.setdefault(key, dict(path=path, ids=ids))
        if record.get('error') and not known.get('error'):
            known['error'] = record['error']
        if record.get(FOLDER):
            known[FOLDER] = True
        for part, field in WAITS.items():
            count = record.get(part)
            if type(count) is not int or count < 1:
                continue
            waits = record.get(field)
            if part not in known:
                known[part] = count
                if waits:
                    known[field] = list(waits)
            elif waits and known.get(field):
                known[field] = list(dict.fromkeys(known[field] + list(waits)))
                known[part] = min(known[part] + count, len(known[field]))
            else:  # the same place twice: most likely the same items
                known[part] = max(known[part], count)
                known.pop(field, None)
            for identity in known.get(field) or []:
                self.waiting.setdefault(identity, set()).add(key)
        if not any(known.get(part) for part in (FOLDER, ITEMS, UPLOADS)):
            del self.records[key]

    def key_of(self, path, ids):
        """The key of the record of this place, or None."""
        return next((key for key in place_keys(path, ids) if key in self.records), None)

    def strip(self, key, part):
        """Take one part off a record, and the record away with its last part."""
        record = self.records[key]
        record.pop(part, None)
        record.pop(WAITS.get(part), None)
        if not any(record.get(other) for other in (FOLDER, ITEMS, UPLOADS)):
            del self.records[key]

    def noted(self, path, ids, part, waits=None):
        """This run found the same kind of gap at this place, and reports it as its own. With
        waits, its own stands for these ids only."""
        key = self.key_of(path, ids) if self.records else None
        if key is None:
            return
        if waits is not None:
            self.forget(key, part, waits)
        elif part == FOLDER:
            del self.records[key]  # nothing there could be read: that covers its items
        else:
            self.strip(key, part)

    def forget(self, key, part, identities):
        """These ids of a record's waits_for or uploads_of are dealt with."""
        record = self.records.get(key) or {}
        waits = record.get(WAITS[part])
        if waits is None:
            return
        left = [identity for identity in waits if identity not in identities]
        if left:
            record[WAITS[part]] = left
            record[part] = min(record[part], len(left))
        else:
            self.strip(key, part)

    def met(self, identity, linked=False):
        """This run dealt with the design (or project) with this id; linked: with the designs it
        links to as well, so that one still being uploaded was looked for again."""
        self.met_ids.add(identity)
        for key in self.waiting.get(identity) or ():
            self.forget(key, ITEMS, (identity,))
            if linked:
                self.forget(key, UPLOADS, (identity,))

    def looked(self, key, uploads_known=True):
        """This run looked at the whole place: what it found replaces the record. Without
        uploads_known it did not count the unfinished uploads there."""
        if uploads_known or not self.records[key].get(UPLOADS):
            del self.records[key]
        else:
            for part in (FOLDER, ITEMS):
                if key in self.records:
                    self.strip(key, part)

    def turns(self, items, linked=False):
        """The run's items. One had its turn when the run asks for the next: a run that is
        canceled, stopped, or at its limit before that keeps the gaps of the item's folder.
        self.reading: the id of the item; self.later: it is left for the next run."""
        for item in items:
            self.reading, self.later = None, False
            yield item
            if self.records:
                hub, project, folders = item[:3]
                key = self.key_of([hub.name, project.name] + list(folders),
                                  [hub.id, project.id] + list(getattr(folders, 'ids', None) or []))
                if key is not None:
                    self.taken[key] = self.taken.get(key, 0) + 1
                    if self.later:
                        self.held.add(key)
                    self.settle(key)
            if self.reading is not None and not self.later:
                self.met(self.reading, linked)

    def folder_listed(self, path, ids, count, uploads_known=True):
        """This run listed the place, chosen as a whole, and hands out count files of it."""
        key = self.key_of(path, ids) if self.records else None
        if key is not None:
            self.listed[key] = (count, uploads_known)
            self.settle(key)

    def settle(self, key):
        count, uploads_known = self.listed.get(key, (None, None))
        if count is not None and self.taken.get(key, 0) >= count and key not in self.held:
            self.looked(key, uploads_known)

    def children(self, path, ids, places, chosen):
        """The folders (with id and name) in this place, all of them. chosen: the place is chosen as
        a whole, not only passed on the way to a chosen folder."""
        if len(path) == 2 and ids[1] is not None:
            self.projects.add(str(ids[1]))
        for key in place_keys(path, ids):
            if key in self.above:
                self.below[key] = ({None if place.id is None else str(place.id) for place in places},
                                   {str(place.name) for place in places}, chosen)

    def finish(self, account, everything):
        """At the end of a run that was not cut off. account: see Account; everything: the run was
        not limited to chosen projects."""
        for waited in list(self.waiting):
            identity = waited[len(PROJECT):]
            if waited.startswith(PROJECT) and (
                    identity in self.projects or account.sure and account.lacks_project(identity)):
                self.met(waited)
        for key, record in list(self.records.items()):
            path = record['path']
            if self.gone(record, account, everything) or (everything and (
                    account.whole if not path else len(path) == 1 and account.hub(record) is not None)):
                del self.records[key]

    def gone(self, record, account, everything):
        """Whether the place is no longer in the account."""
        path, ids = record['path'], record['ids']
        if not path:
            return False
        if len(path) == 1:
            return account.whole and (everything or ids[0] is not None) and account.hub(record) is None
        if ids[1] is not None:
            if account.lacks_project(ids[1]):
                hub = account.hub(record)
                return account.sure or (hub is not None and hub[1] is not None)
        elif everything:  # by name: it may only have been renamed, but then this run looked at it
            hub = account.hub(record)
            if hub is None or hub[2] is not None and path[1] not in hub[2]:
                return account.whole or hub is not None
        for depth in range(2, len(path)):
            known = next((self.below[key] for key in place_keys(path[:depth], ids[:depth]) if key in self.below), None)
            if known is None:
                return False  # not looked at, or not all of it could be read
            present, names, chosen = known
            identity = ids[depth]
            by_name = identity is None or (identity not in present and None in present)
            if (path[depth] not in names) if by_name else (identity not in present):
                return chosen  # deleted, or moved to a place this run may not have looked at
        return False


class Account:
    """The hubs and projects of an account, as far as they could be listed. whole: every hub is
    here (not only chosen ones), and each could be read."""
    def __init__(self, whole=True):
        self.whole = whole
        self.hubs = {}  # hub id -> (its name, ids of its projects, their names); None: not known

    def add(self, hub, projects):
        """projects: Fusion's own objects, or None when they could not be listed."""
        try:
            identity, name = str(hub.id), str(hub.name)
        except Exception:
            self.whole = False
            return
        ids = names = None
        if projects is not None:
            try:
                ids = {str(project.id) for project in projects}
                names = {str(project.name) for project in projects}
            except Exception:
                pass  # one that cannot be read may be any project (its name: any name)
        self.hubs[identity] = (name, ids, names)

    @property
    def sure(self):
        """Whether a project that is not here is not in the account. No hub at all: signed out."""
        return self.whole and bool(self.hubs) and all(ids is not None for _, ids, _ in self.hubs.values())

    def lacks_project(self, identity):
        return not any(ids and identity in ids for _, ids, _ in self.hubs.values())

    def hub(self, record):
        """The hub of a record, or None."""
        identity, name = record['ids'][0], record['path'][0]
        if identity is not None:
            return self.hubs.get(identity)
        return next((hub for hub in self.hubs.values() if hub[0] == name), None)


def earlier_gaps(manifest, last_run_too=False):
    """The records of a manifest's earlier_gaps; last_run_too: with the last run's own gaps, for a
    reader that is about something later than that run."""
    if last_run_too:
        return list(EarlierGaps(manifest).records.values())
    return [record for record in manifest.get('earlier_gaps') or [] if isinstance(record, dict)]


def gap_counts(records):
    """The counts of the job's result and of status, those above 0 only."""
    counts = dict(
        earlier_discovery_errors=sum(1 for record in records if record.get(FOLDER) or record.get(ITEMS)),
        earlier_unreadable_items=sum(record.get(ITEMS) or 0 for record in records),
        earlier_unfinished_uploads=sum(record.get(UPLOADS) or 0 for record in records))
    return {key: count for key, count in counts.items() if count}
