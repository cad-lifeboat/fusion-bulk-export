"""Counts in words: "1 design", "8 designs", never "design(s)". Standard library only (the
command-line scripts use it too)."""

# Plurals that are not the word plus "s".
IRREGULAR = {'entry': 'entries', 'library': 'libraries', 'copy': 'copies', 'body': 'bodies', 'assembly': 'assemblies', 'is': 'are', 'has': 'have', 'was': 'were', 'this': 'these',
             'it': 'them', 'its': 'their', 'uses': 'use', 'holds': 'hold', 'takes': 'take', 'needs': 'need'}


def form(count, word, many=None):
    """word for one, its plural for any other count: many, else IRREGULAR, else word + "s".
    In a phrase ("whole project", "STEP file") the last word changes."""
    if count == 1:
        return word
    if many is not None:
        return many
    head, _, last = word.rpartition(' ')
    last = IRREGULAR.get(last, last + 's')
    return head + ' ' + last if head else last


def plural(count, word, many=None):
    """"1 design", "8 designs", "0 designs" (see form())."""
    return '%d %s' % (count, form(count, word, many))


def uploads_left_out(count):
    """The one line about designs Fusion had not finished uploading (dialog, report, status, jobs)."""
    return ('%s %s still being uploaded by Fusion and %s left out. Run the export again when Fusion has finished.'
            % (plural(count, 'design'), form(count, 'was'), form(count, 'was')))


def versions_unlisted_line(count):
    """The one line about designs with earlier versions the account did not hand out (dialog, report,
    status, jobs)."""
    return 'Earlier versions of %s could not be listed; run again to retry.' % plural(count, 'design')


def earlier_line(counts):
    """The one line about what earlier exports missed (report, status, check, jobs), from the
    earlier_... counts of gaps.gap_counts(); None without any."""
    places, items, uploads = (counts.get(key) or 0 for key in (
        'earlier_discovery_errors', 'earlier_unreadable_items', 'earlier_unfinished_uploads'))
    parts = []
    if places:
        parts.append('%s could not be read in full%s' % (
            plural(places, 'place'), ' (%s left out)' % plural(items, 'item') if items else ''))
    if uploads:
        parts.append('%s %s still being uploaded' % (plural(uploads, 'design'), form(uploads, 'was')))
    if not parts:
        return None
    return ('From an earlier export, not looked at again since: %s. Export those projects or folders again; '
            'the report lists them.' % join_list(parts))


def uploads_waiting(count):
    return 'Waiting for Fusion to finish uploading %s.' % plural(count, 'design')


def join_list(items, conjunction='and'):
    """Join English list items with a serial comma; accept iterables too."""
    items = list(items)
    if len(items) < 2:
        return ''.join(items)
    if len(items) == 2:
        return (' ' + conjunction + ' ').join(items)
    return ', '.join(items[:-1]) + ', ' + conjunction + ' ' + items[-1]


STEP_LABELS = (('open', 'opening'), ('step', 'STEP'), ('f3d', '.f3d'), ('formats', 'other formats'))


def step_line(run):
    """Where a run's design time went, per design on average ("Time per design: 4.2 s: opening
    1.1 s, STEP 2.4 s, .f3d 0.1 s, other 0.6 s"), from runs[]'s step_seconds; None without it."""
    seconds, designs = run.get('step_seconds') or {}, run.get('step_designs') or 0
    if not designs or not seconds:
        return None
    total = sum(seconds.values()) / designs
    parts = ['%s %.1f s' % (label, seconds[name] / designs) for name, label in STEP_LABELS
             if seconds.get(name, 0) / designs >= 0.05]
    known = sum(seconds.get(name, 0) for name, _ in STEP_LABELS) / designs
    parts.append('other %.1f s' % (total - known))
    return 'Time per design (last run, %s): %.1f s: %s' % (plural(designs, 'design'), total, join_list(parts))


def stall_line(run):
    """The run's longest Fusion pause and count over 5 s; None without measurements."""
    if 'stall_max_seconds' not in run:
        return None
    return 'Fusion paused at most %.1f s; %d times over 5 s (Not Responding)' % (
        run['stall_max_seconds'], run.get('stalls_over_5s', 0))


PHASE_LABELS = dict(STEP_LABELS, references='reading links', link_tree='mapping links',
                    inspect='inspecting', close='closing', thumbnail='thumbnail',
                    fusion='other Fusion work', record='checking files')


def slow_steps(entry):
    """Largest measured steps first, with stable ordering for ties."""
    return sorted(((PHASE_LABELS.get(name, name), seconds)
                   for name, seconds in (entry.get('step_seconds') or {}).items() if seconds > 0),
                  key=lambda part: (-part[1], part[0]))


def slow_designs_line(entries):
    """Count slow designs and the most common largest measured step; no private names."""
    designs = [e for e in entries if e.get('slow_seconds') and (e.get('kind') or 'design') == 'design']
    if not designs:
        return None
    counts = {}
    for entry in designs:
        steps = slow_steps(entry)
        if steps:
            label = steps[0][0]
            counts[label] = counts.get(label, 0) + 1
    line = 'Slow designs: %d' % len(designs)
    if counts:
        leaders = sorted(counts, key=lambda label: (-counts[label], label))
        line += '; mostly ' + join_list([label for label in leaders if counts[label] == counts[leaders[0]]])
    return line


LIVE_STEPS = {'references': 'reading links', 'link_tree': 'reading linked designs',
              'open': 'opening', 'inspect': 'inspecting the design',
              'f3d': 'writing the .f3d', 'step': 'writing the STEP',
              'formats': 'writing other formats', 'close': 'closing',
              'thumbnail': 'saving the thumbnail'}


def live_step(step, seconds):
    """A fixed label and elapsed time, with no account names."""
    if step not in LIVE_STEPS:
        return None
    seconds = max(0, int(seconds))
    elapsed = ('%d min %d s' % divmod(seconds, 60)) if seconds >= 60 else '%d s' % seconds
    return '%s, %s' % (LIVE_STEPS[step], elapsed)


def slow_progress(state):
    """Measured work so far; the dialog can only show this between Fusion calls."""
    if state.get('design_elapsed', 0) <= 120:
        return None
    seconds = dict(state.get('step_seconds') or {})
    step = state.get('step')
    seconds[step] = seconds.get(step, 0) + state.get('step_elapsed', 0)
    if not seconds or max(seconds.values()) <= 0:
        return None
    largest = max(seconds, key=seconds.get)
    elapsed = max(0, int(seconds[largest]))
    elapsed = ('%d min %d s' % divmod(elapsed, 60)) if elapsed >= 60 else '%d s' % elapsed
    if largest == step:
        return 'This design is slow: still %s after %s.' % (LIVE_STEPS[step], elapsed)
    return 'This design is slow: %s took %s. Still working: %s.' % (
        PHASE_LABELS.get(largest, 'other work'), elapsed, LIVE_STEPS[step])


def minutes_left(remaining, samples, seconds_per_design):
    """A deliberately rough estimate for the designs still to export, from this run's own rate:
    whole minutes (steps of 5 over 30), or None when it would say too little."""
    if remaining is None or remaining <= 0 or samples < 10 or not seconds_per_design:
        return None
    minutes = remaining * seconds_per_design / 60
    step = 5 if minutes > 30 else 1
    return max(step, int(minutes / step + 0.5) * step)


def time_left(minutes):
    """The text for minutes_left(), or None."""
    if not minutes:
        return None
    if minutes < 60:
        return 'Time left: about %s' % plural(minutes, 'minute')
    return 'Time left: about %d h %02d min' % divmod(minutes, 60)
