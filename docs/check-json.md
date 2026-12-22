# JSON check

Run `python3 scripts/autorun.py check OUT --json` for one JSON object on stdout.
The [JSON Schema](check-json.schema.json) uses draft 2020-12. Every key is always
present and every value is a nonnegative integer. The text report is not printed, and
no names, paths, or error messages are included. `--json` cannot be combined with `--names`.
`--strict` works as in the text check.

What an export could not read is not a problem with a file: it changes neither these counts nor the
exit code. The text report says so in lines that start with "Not complete", for the last export and
for earlier ones; for the numbers read discovery_errors and the earlier_ counts of
[status-json.md](status-json.md).

## Which one to use

Use check to know whether the exported files are still there and unchanged: it
reads the files again on disk. Use status ([status-json.md](status-json.md)) for
progress and the outcome of a run: it reads only the manifest and opens no files.

- files_checked: .f3d files, readable STEP files, and readable files in other formats.
- missing: files that are not there any more.
- changed: files that differ from what was exported.
- archives_bad: archives that do not open or are damaged.
- step_header_bad: STEP files without a valid header.
- step_ending_bad: STEP files without their ending.
- notes: notes, which are not failures (a STEP missing bodies, unless `--strict`).
- items_with_problem: items with any problem, including those counted above.
- exit_code: the exit status of the command (0 for no problems; 1 for problems or nothing
  to check; 130 when interrupted).

A folder with no export record, or one whose record cannot be read, prints all zeros
with exit_code 1.
