# JSON status

Run `python3 scripts/autorun.py status OUT --json` for one JSON object on stdout.
The [JSON Schema](status-json.schema.json) uses draft 2020-12 and describes the
allowed fixed keys and numeric values. Exit codes match text status. Values are numbers or objects of numbers; flags use
0 and 1. Names, paths, and error messages are omitted. All numbers are finite and nonnegative. Missing facts are omitted.
An empty or inventory-only folder has only stop_requested and report_available.
If status cannot read a damaged manifest, it still prints one JSON object with
the facts read so far, writes the warning to stderr, and exits with code 1.

## Which one to use

Use status for progress and the outcome of a run: it reads only the manifest and
opens no files on disk. Use `check` ([check-json.md](check-json.md)) to know
whether the exported files are still there and unchanged: it reads them again on disk.

counts holds result run counts, falling back to the last manifest run.
counts.moved counts designs moved this run (relocated without exporting again; they also count in up_to_date).
move_errors counts design entries with relocate_error or rename_error, once per entry,
including older versions; error text is omitted.
counts.versions and counts.versions_up_to_date count earlier versions from the account; groups.versions
counts their entries.
renamed counts up-to-date designs whose exported files followed a changed name;
these designs also count in up_to_date, with no export.
groups counts manifest entries by kind and status, including journal entries.
bytes totals completed files. drawing_run and electronics_run hold exported,
up_to_date, crashed, and skipped counts. The top-level moved and removed hold older
version counts (versions, files, kept, errors); tool_libraries and memory hold numeric
run facts. These are not counts.moved, which counts designs. folder_tool_libraries counts completed libraries and tools. tool_libraries_warning flags a library warning.

stopped flags a stop. stop_reason flags known reasons (memory, account_changed,
failing, disk_full, output_missing, and output_unwritable); unknown reasons set
only stopped. discovery_errors counts the folders that could not be read, in full or in part;
unreadable_items counts the single items left out of them. The run is not complete when
discovery_errors is above 0. canceled, discovery_errors, errors, found, low_memory, low_space,
free_bytes, step, and archive describe the run when available.
unfinished_uploads, present when nonzero, counts designs left out because Fusion was still uploading them.
versions_unlisted, present when nonzero, counts designs with earlier versions that could not be listed (all of
them, or some); run the export again to retry.

These counts are the last run's own. What an earlier run missed, at places no later run has looked at
again, is counted apart, each present when nonzero: earlier_discovery_errors (places not read, in
full or in part), earlier_unreadable_items (items left out of them), and earlier_unfinished_uploads. The
folder is not complete while any is there. After an inventory, or a job that failed before it began to
export, they include what the last export missed.

timing contains designs, total_seconds, and seconds_per_step rounded to one decimal.
pauses contains stall_max_seconds and stalls_over_5s. slow, warnings,
format_problems, unsupported, and hidden_bodies_left_out count folder notes.
links_failed, links_unreadable, and links_out_of_date count link notes.
assemblies, assemblies_without_step, and inserted_designs_missing describe inserted
designs. f3z counts built, stale, not_built, missing, and recorded bundles.
saved_by_hand is present when the folder has drawings or electronics files the
export has not saved itself: for drawing and electronics, total, saved (the
current version is under Saved by hand), and changed (only an older one is).

The text report path and free-form last progress line are omitted. Consumers
should tolerate additional fields.

current_step is present only for valid progress from a live export lock. It holds
code and elapsed whole seconds. Codes are fixed: 1 reading links, 2 reading linked
designs, 3 opening, 4 inspecting, 5 writing .f3d, 6 writing STEP, 7 writing other
formats, 8 closing, and 9 saving the thumbnail. Invalid timestamps (including a
clock moving behind the step start) and progress predating the lock are omitted.
current_step.minutes_left, when present, is a rough estimate for the designs still to export.

`fusion_call_seconds`, when present, is the elapsed seconds of a Fusion API call
that has lasted at least 15 minutes, from a watcher update less than 30 seconds old.
Updates dated 10 seconds or more in the future are omitted, as are unreadable
update times. A smaller clock difference is tolerated.
The text status includes its kind; no private names are read from this record.

`move_plan` journals destination facts and source/target paths before moving;
`relocate_error` records only the error type, and pending moves are retried next run.
These fields do not add manifest entries or completed-file bytes. Until the move
finishes, `files` still records the source paths; a check may report a missing
source after a partial move. The next export finishes the plan and updates the
recorded paths. Reports and bundles use those recorded paths, not planned targets.
The plan contains private names and paths and must not be copied into status output.
`move_error` is separate: it describes a failure to archive an older version's
files under `Older versions`, not a relocation of the current design.
