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
        record = dict(path=[path] if isinstance(path, str) and path else path, ids=problem.get('ids'),
                      error=str(problem.get('error') or ''))
        if problem.get('items'):
            record[ITEMS] = problem['items']
            if problem.get('waits_for'):
                record['waits_for'] = problem['waits_for']
        else:
            record[FOLDER] = True
        yield record
    for record in run.get('upload_gaps') or []:
        if isinstance(record, dict):
            yield record


class EarlierGaps:
    """The gaps of all runs in manifest so far. The walk tells which places it went through as a
    whole, with everything below them; only finish(), at the end of a run that was not cut off,
    takes their records away."""
    def __init__(self, manifest):
        self.records = {}
        runs = manifest.get('runs') or []
        records = valid_records(manifest.get('earlier_gaps'))
        if runs:
            records += valid_records(list(run_gaps(runs[-1])))
        names = None
        for record in records:
            path, ids = record['path'], record['ids']
            if len(path) > 1 and ids[1] is None:
                if names is None:
                    names = project_ids(manifest)
                ids[:2] = names.get(tuple(path[:2])) or ids[:2]
            self.add(record, path, ids)
        self.walked_keys, self.met, self.links_met = set(), set(), set()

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

    def walked(self, path, ids):
        """This run goes through the whole place, and everything below it."""
        self.walked_keys.update(place_keys(path, ids))

    def finish(self, cut_off):
        """At the end of the run: what it went through is its own to report now."""
        for key, record in list(self.records.items()):
            path, ids = record['path'], record['ids']
            if not cut_off and any(place_keys(path[:depth], ids[:depth])[0] in self.walked_keys
                                   for depth in {0, 1, 2, len(path)} if depth <= len(path)):
                del self.records[key]
                continue
            projects = set() if cut_off else {
                waited for waited in record.get('waits_for') or [] if waited.startswith(PROJECT)
                and ('id', 2, None, waited[len(PROJECT):]) in self.walked_keys}
            self.forget(key, ITEMS, self.met | projects)
            self.forget(key, UPLOADS, self.links_met)


def valid_records(records):
    """The records of a list that can be used, with path and ids of the same length."""
    found = []
    for record in records if isinstance(records, list) else []:
        if not isinstance(record, dict):
            continue
        path, ids = record.get('path'), record.get('ids')
        path = [str(name) for name in path] if isinstance(path, list) else []
        ids = [None if i is None else str(i) for i in ids] if isinstance(ids, list) else []
        good = dict(path=path, ids=(ids + [None] * len(path))[:len(path)])
        if record.get('error'):
            good['error'] = str(record['error'])
        if record.get(FOLDER):
            good[FOLDER] = True
        for part, field in WAITS.items():
            if type(record.get(part)) is int and record[part] > 0:
                good[part] = record[part]
                if record.get(field) and isinstance(record[field], list):
                    good[field] = [str(identity) for identity in record[field]]
        if any(good.get(part) for part in (FOLDER, ITEMS, UPLOADS)):
            found.append(good)
    return found


def earlier_gaps(manifest, last_run_too=False):
    """The records of a manifest's earlier_gaps; last_run_too: with the last run's own gaps, for a
    reader that is about something later than that run."""
    if last_run_too:
        return list(EarlierGaps(manifest).records.values())
    return valid_records(manifest.get('earlier_gaps'))


def gap_counts(records):
    """The counts of the job's result and of status, those above 0 only."""
    counts = dict(
        earlier_discovery_errors=sum(1 for record in records if record.get(FOLDER) or record.get(ITEMS)),
        earlier_unreadable_items=sum(record.get(ITEMS) or 0 for record in records),
        earlier_unfinished_uploads=sum(record.get(UPLOADS) or 0 for record in records))
    return {key: count for key, count in counts.items() if count}
