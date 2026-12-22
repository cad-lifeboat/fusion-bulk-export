# Changelog

## Unreleased

## 0.8.0

- `check` says how many files are missing.
- Show moved and renamed design counts, retry advice, and error types in status and the report.
- On macOS, resuming an export keeps the same file names when the file system returns decomposed Unicode names.
- A chosen folder that disappears before export now gets one line in the report. The remaining selections still export.
- Docs: `--older-versions delete` records deleted files and the deletion time in the manifest; an interrupted deletion checks the remaining files again before resuming.
- Follow unchanged designs moved between folders or projects without exporting them again.
- `AUTORUN_TIMEOUT_SECONDS` that is zero, negative, or not a number is refused in one line. A result that arrives at the deadline is used, a job Fusion has not taken is withdrawn on timeout, and a clock that jumps backwards no longer stretches the wait.
- Follow design name changes without exporting again, and update assembly links to the renamed files. Failed renames are retried on the next run.
- `status --json` keeps warnings on stderr and prints one JSON object even when a manifest cannot be read; its schema rejects negative numbers.
- `status` and `check` no longer print names from a tool library error, an .f3z error, an unusual status in the manifest, or the last inventory line.
- `inventory` writes a progress line every three seconds while listing a large project, and its result counts the folders it could not read (`discovery_errors`).
- `check` accepts a STEP file whose first line breaks before its semicolon (`ISO-10303-21` then `;`).
- A long name shortened to fit (for example "Console..." beside a long extension) no longer becomes a reserved Windows name such as `CON`.
- Diagnostics no longer copy the error text when Fusion refuses to list its text commands (it can name a design); they give the error type.
- Job protocol: an unknown field name with a line break or other control character is escaped in the refusal, so it stays one line.
- An `.f3z` is no longer built from a damaged `.f3d` (one that is not a ZIP archive); `index.html` gives that reason.
- After the computer's clock moves back, `status` no longer shows an old "Fusion has been busy" line as current.
- Docs checked against the code again: the export lock rules (process identity, clock skew), up to two tries per failed design, what `--restart-fusion` does for a stuck file, and others. `fusion-busy.json` and `manifest.json.recovery` can no longer be taken as a hub folder name.
- `autorun.py` notices Fusion closing even when it left a half-written result (before, it kept waiting), and a timeout says what to do next: check `status`, then run the same command again.
- `autorun.py` says "Repairing the installed add-in" (not "none was installed") when the installed add-in has lost its manifest, and keeps an installed add-in whose version is newer even when only its label differs from this checkout. Its line is printed after the copy succeeds.
- When an older `manifest.json` is put back over a newer one (from a backup or a sync tool), the export uses the newer recovery copy beside it, so finished files are not exported twice. The manifest gains a `checkpoint` number for this.
- Moving an older version into `Older versions` no longer takes over a file already there with the same contents (one you copied there, say); it gets a numbered name instead.
- `status` and `check` now say when Fusion crashed or was closed mid-export: "Export was interrupted. Run the same export command again to carry on." `check` also reads the manifest's recovery copy when the manifest itself is damaged, instead of failing.
- `release.py review vX.Y.Z` checks the published release downloads, checksums, metadata, zip layout, and manifest version without publishing anything.
- Docs: schemas for the agent file, job status, and autorun result, checked by tests against what the add-in writes. The manifest schema now allows a null STEP solid count, a folder path given as segments, and the `cancelled` spelling from 0.4.2, as the add-in already writes them.
- Clean up older versions after folder or project moves, and finish design renames after interrupted moves.
- Renaming or moving an exported design makes assemblies’ .f3z bundles stale; `bundle` rebuilds them from the new paths.
- Finish an interrupted design rename before moving or deleting its older version, so no renamed files are left behind.
- `AGENTS.md` now tells agents that `check OUT --json` gives the same counts as one JSON object.
- Agent guidance covers moved and renamed designs, retrying blocked moves, older versions, stale bundles, and missing-file counts.
- `bundle --json` prints the .f3z counts (built, already up to date, not built, and why as fixed codes) as one JSON object with no names or paths; see `docs/bundle-json.md`.
- A design, folder, or project renamed only in letter case (or Unicode form) is now followed on a disk that ignores both, without a "~" suffix, without deleting the file, and without exporting it again.
- Changelog notes now use separate files so parallel changes can merge without changelog conflicts; release preparation gathers them automatically.
- `check --json` prints the check counts (files checked, missing, changed, damaged archives, STEP header failures, STEP ending failures, notes) as one JSON object with no names or paths; see `docs/check-json.md`.
- Status builds failure details only for failed items, reducing work in large backups.
- Error details in `errors.log` and the copyable text now also hide a name written directly before a slash or backslash (such as `Some Name/part.f3d`), and a path with an apostrophe in a name.
- A folder is no longer skipped when Fusion fails to list it once. The export and the inventory now ask again for up to 8 seconds before reporting the folder as unreadable.
- Briefly retry locked files when following design moves or name changes; files still locked are retried on the next run.
- The progress window and `status` now say which step is slow when a design takes over 2 minutes. The window also says, before each step, that Fusion can show Not Responding while the export is still working.
- Developers: `scripts/slow_tests.py` lists the 25 slowest tests and includes test discovery in the total.
- Large inventories write their project checkpoints faster.
- On Windows, files deep in many folders are now saved where Explorer can open, copy, and unzip them: a path that would be too long for Windows gets one short folder instead of many, and `index.html` still shows the full Fusion folder. Files an earlier version saved with such a path are moved on the next export.
- Fix the status JSON schema and notes so they match what `status --json` writes for moves, renames, and move errors.

## 0.7.3

- The installers in the download no longer lose the add-in that was there when copying fails, and refuse to install while an export runs. On Windows, an add-ins folder that cannot be written made the installer hang for days; it now says so within seconds.
- Five more messages end with what to do next (folder list, output that is a file, add-in start failure, nothing to bundle, add-in not found); their details stay.
- `status` and `check` say in words what they counted ("1 design exported now", "Unreadable folders: 2", "Files checked: ...") instead of field names and raw JSON. Stop codes, the totals line at the end of `check`, `--json`, and exit codes are unchanged.
- When Fusion has spent 15 minutes on one step (opening, exporting, or closing a design, listing folders, reading links), `status` and the export say so, and that large designs can take this long. Fusion is never interrupted.
- A system command that hangs (process list, Fusion start, ending Fusion) gives up after 30 seconds and says what to do, instead of waiting forever. So does a wait for another export's folder lock, after 10 seconds.
- The `stop` message and the `account_changed` job message now say what the docs say: the export pauses between export steps, and a changed design's version history should be checked before the job is sent again.
- Designs open in Fusion with unsaved changes, or with another version open, no longer count toward the five failures in a row that pause an export.
- A check that fails (a process list, a heartbeat being written, a locked file) no longer counts as "gone". Before, it could let a second export start in the same folder, let an installer replace an add-in that was exporting, end a drawing helper whose Fusion still ran, or drop the record of earlier exports. Now the check is repeated briefly, and if it keeps failing the command says so and stops.
- `autorun.py` and `install.py` say in one line what to do when the add-ins folder cannot be written, instead of showing an error trace. An installed add-in without a readable version is kept; `install.py` replaces it.
- Docs: `stop` pauses between export steps, not only between designs; after `account_changed` a job must not simply be sent again; corrected path and memory limits.
- `autorun.py bundle` shows in a terminal how many assemblies are done. Ctrl-C ends it with one line, keeps the finished `.f3z` files, and leaves no unfinished file behind.
- `autorun.py check` shows in a terminal that it is still working, with the number of items checked so far. Ctrl-C ends it with one line instead of an error.
- In `index.csv`, a name that starts with a line break can no longer run as a formula in a spreadsheet. Names that start with `=`, `+`, `-`, or `@` already could not.

## 0.7.2

- `autorun.py export` with a `--folder` that does not exist now says so before it exports anything. With `--limit`, or when its whole project was chosen too, it was left out without a word.
- An export that runs longer than 12 hours keeps its output folder to itself. Until now a second export could start in the same folder after that time.
- `autorun.py status` no longer fails after an export in which a tool library location could not be read.
- `autorun.py status` puts what to do next first, counts the folder in plain words, and says each thing once.
- The summary and the report now say when the export of tool libraries was canceled partway: the saved ones are kept, and running the export again gets the rest.
- `autorun.py check` groups problems by kind, each with a count and one next step. It shows up to five examples per kind; `--names` lists every one.

## 0.7.1

- On Windows, trying a partly exported design again keeps its finished files even when their paths are longer than 260 characters.
- Trying a partly exported design again also keeps its finished files when the output folder is on a mapped network drive or reached through a link. They were exported again before.
- On Windows, the add-in no longer shares its system-call settings with other add-ins in Fusion.
- The report puts recovery steps before timings and notes, explains failed items, unreadable folders, and warnings, and shows each stop reason and its next step once.
- On Windows, the check whether a crashed export still holds the output folder no longer cuts off process handles, which could have given a wrong answer.
- Saving new versions of other files (PDFs, uploads) over an earlier export is much faster in large exports: in a synthetic export with 20,000 of them, the add-in's own work for this went from 110 s to under 1 s.
- `autorun.py status` shows the step Fusion is in only while an export is running, and `status --json` has it as a fixed number with its seconds.
- The progress dialog and `autorun.py status` show about how long the rest of the designs will take, once 10 have been exported and when the number of designs is known from an inventory. Designs saved by an earlier run are not counted.

## 0.7.0

- Large exports rerun much faster: the add-in's own checking of 5,000 unchanged designs takes 6 s instead of 80 s in a synthetic test.
- The progress dialog and `autorun.py status` show the step Fusion is in for the current design (opening, `.f3d`, STEP) and for how long.
- Cancel and `autorun.py stop` take effect between the steps of a design, not only between designs. A design stopped partway leaves no files and is exported from the start on the next run.
- On a rerun, designs that were slow or failed last time are exported after the others.
- The report and `autorun.py status` show how long Fusion paused and what slow designs spent their time on. `index.csv` has the export seconds and the slowest step of each design.
- A disk that fills up while a thumbnail, the manifest, or the report is written stops the export with the disk-full reason, and the next run carries on from the finished designs.
- A damaged journal no longer loses the finished exports after the damage; the log says how many records were ignored.
- Commands keep running when a name holds characters that a Windows console or redirected output cannot show.
- Very long names with accents or emoji stay within the file system's limit when two designs share a name.
- The report works better with a screen reader and a keyboard: named tables, column headers, labels on file links, and visible focus.
- `autorun.py check` uses only a few MB of memory, also on very large exports.
- For scripts and agents: `autorun.py status --json` prints counts only, with a JSON Schema; run flags are 0 or 1.
- Documentation: every result field and run flag is described, and the uninstall command is clearer. Release ZIP files are built the same way every time.

## 0.6.2

- Measure Fusion pauses during exports in the manifest, export log, and status command, including pauses over 5 s that may show Not Responding.
- Explain how to use the per-design timing in status to diagnose slow exports and short "Not Responding" pauses in the README and agent guide.
- Reduce progress dialog redraws during export while still handling Fusion events on every progress and cancellation check.
- Autorun and job results include `seconds_per_step`: average seconds per design for each export step, rounded to one decimal, when designs were exported.
- The HTML report shows the last run’s average time per design, with time for each export step.

## 0.6.1

- Use serial commas in the interface, command output, and documentation. Share one English list helper and check shipped text in CI.
- Fusion stays responsive during long exports: it handles its own events between each step of a design (opening, .f3d, STEP, other formats, closing), so "Not Responding" lasts one step at most instead of a whole design.
- A design's links to other designs are read from the cloud once per run instead of twice.
- Where the time goes: `export.log` has a "timing" line per design (seconds for opening, .f3d, STEP, other formats, closing, and the rest), the manifest's `runs[]` holds the totals (`step_seconds`, `step_designs`), and `autorun.py status` prints the average per design. No names are shown.

## 0.6.0

- Electronics (boards, schematics and libraries) can be exported, off by default: check the dialog's "Electronics (EAGLE, PDF and STEP)" box, or pass `--electronics` (`electronics: true` in a job). A board is saved as an EAGLE `.brd`, a `.pdf` and a `.step` (the 3D board), a schematic as an EAGLE `.sch` and a `.pdf`, and a library as an EAGLE `.lbr`, under the same naming (`<name> v<N>`) as other items; the PDFs are `<name> v<N> board.pdf` and `<name> v<N> schematic.pdf`, so a design's board and schematic (which share a name) never need a `~` suffix. A project (`.fprj`) writes nothing: its schematic and board are separate files and are saved on their own; the report says so. Fusion's electronics API is a preview and needs Fusion from May 2026 or later; on an older Fusion the files are listed as not supported with that reason. Tested on macOS with Fusion 2707.

- Electronics get the same care as drawings: they come after the designs and drawings, each file is opened alone in a Fusion tab, waited for within a bound (5 minutes), closed without saving, and Fusion gets a few seconds to settle before the next one. A file that fails is recorded with the reason and the run goes on; a PDF or STEP that cannot be written is named in the report and the EAGLE file stands. After 3 files in a row time out, or one that will not close, the rest are skipped for that run. A file that closed Fusion is skipped on later runs until "Retry electronics that closed Fusion" (`--retry-electronics`), and `autorun.py` notices one stuck opening for over 15 minutes, as for a drawing, and says "one electronics file" instead of "one drawing".

- With the option off, electronics are still listed as not supported, and the reason now says to turn on the Electronics option. Run counts have `electronics` and `electronics_up_to_date`; the report, `index.csv`, `autorun.py status`, the summary and the job status show them, and `index.html` has an Electronics table. `autorun.py check` and `verify-export.py` also check the new files: an EAGLE `.brd`, `.sch` or `.lbr` must be whole XML with an `eagle` root, and the `.step` and `.pdf` are checked as usual.

- Job protocol: a job file can set `electronics` and `retry_electronics`; the agent file lists `electronics` in `features`. The job status `counts` now also carry `drawings`, `drawings_up_to_date`, `electronics` and `electronics_up_to_date` once one was exported.

- Fixed: the documents a drawing pulled open (linked designs) were left open after it, because the cleanup was handed the wrong kind of list and closed nothing.

- The dialog's folder tree is 10 units shorter at its minimum (250), so the new box fits and every control is still in view on a 1080-point screen.

## 0.5.0

- Drawings are exported again, as DXF (with Fusion's drawing layers), DWG and PDF, off by default, for every Fusion license: check the "Drawings (DXF, DWG and PDF)" box, or pass `--drawings` (`drawings: true` in a job). Why off: Fusion may show an Autodesk error report after a drawing; your files are complete; you can close it. Drawings left out are listed as skipped ("Drawing export is switched off") and the summary says "N drawings not exported (drawing export is off)"; they are not failures. `--no-drawings` is still accepted; `--drawing-formats` picks formats. The summary names the formats the run chose, such as "(DXF, PDF)". Each drawing is opened in a Fusion tab of its own and saved only once Fusion has fully opened it (the old crash came from exporting too early; Fusion never finishes opening a hidden drawing), then closed again, drawings come after the designs, and a drawing that closed Fusion is skipped on later runs until "Retry drawings that closed Fusion" (`--retry-drawings`). The report lists drawings in their own table and in the Pictures view.

- More formats for each design, all off by default: IGES, SAT, SMT, STL, 3MF, OBJ and USD, chosen in the dialog's "Also save designs as" drop-down, with `--formats` or the job's `design_formats`. A format chosen later is added to designs already exported without saving them again; one Fusion would not write is named in the report with the reason and tried again when the design is next exported, not on every run (on Fusion for personal use, IGES and SAT are refused by the license, asked once per run, and USD reads "Fusion wrote no USD file"). An OBJ comes with its `.mtl` material file, named to match. The drawings note in the dialog is now the Drawings box's tooltip.

- `index.html` can show the designs as pictures: a **List** | **Pictures** toggle switches to a grid of thumbnails grouped by hub, project and folder, with each design's file links. The list stays the default, the choice is remembered, and without JavaScript the page shows the list only.

- A drawing can no longer hold up a run: the wait for one to open counts from the moment Fusion is asked (10 minutes at most), then it is closed without saving, recorded as failed with a plain reason, and the next item is exported. After 3 drawings in a row time out, or one that will not close, Fusion is taken as stuck: the rest of the drawings are skipped (tried again next run), the other items carry on, and the summary says so in one line.

- Fusion can get stuck for good inside one drawing's open after its drawing helper crashed; no timeout inside Fusion catches that. `scripts/autorun.py export` now notices a drawing in progress for over 15 minutes (the add-in records when it starts one in `manifest.journal`; its heartbeat thread keeps running), says "Fusion has been stuck opening one drawing for 15 minutes." and stops with exit status 78, asking the person to save their work if they can, quit Fusion (Force Quit if needed) and run the same command again. On unattended test machines `--restart-fusion` quits Fusion itself and carries on (a Fusion that will not quit is ended only with `--restart-fusion=force`), and it now also ends the drawing helper a Fusion that was ended or crashed leaves running. The next run records that drawing as "Fusion closed" and skips it unless `--retry-drawings`. The dialog's drawings tooltip and the README say what to do when Fusion stops responding.

- Job protocol: a job file can now set `drawings`, `drawing_formats`, `retry_drawings` and `design_formats`, checked as in `autorun.json`; before, they were refused as an unknown field. The agent file lists `drawings` and `design_formats` in `features`.

- Drawings and extra formats are now easy to find in the reports. `index.csv` has five new columns at the end (`dxf`, `dwg`, `pdf`, `extra_formats`, `format_problems`), so a drawing row lists its files and a design row lists its STL, 3MF, OBJ and MTL files and any format that was not saved, and you can filter on them. `autorun.py status` adds a drawings line (exported, up to date, crashed Fusion, skipped) and a count of designs with a format problem, without names. `index.html` shows a format problem as a warning, and a drawing that closed Fusion says how to try it again.

- `scripts/autorun.py check` now looks at the extra design formats too: an STL (binary size matches its triangle count, or ASCII ending in `endsolid`), a 3MF (opens as a zip with `3D/3dmodel.model`), an OBJ (has vertices; a named `.mtl` is beside it), an IGES (80-column lines, ending in a terminate line), and a SAT or SMT (not empty; a SAT starts with a version line). An empty or cut-off file is a problem. The totals line has two new counts, `formats_ok` and `formats_bad`.

- "Check this folder" (`autorun.py check`, `verify-export.py`) now looks at the start and end of each drawing file, so an empty or cut-off one fails: DXF must start with a `0` / `SECTION` pair and end with `EOF`, DWG must start with `AC10`, PDF must start with `%PDF-` and have `%%EOF` in its last 1 KB. Problems are counted without file names, as for STEP files.

- `scripts/verify-export.py` and `autorun.py check` now run the same code and print the same problems, totals and exit status for the same folder, including drawing files, extra design formats (an OBJ missing its `.mtl`, a cut-off STL), `.f3z` bundles, and a missing or unreadable manifest (before, `verify-export.py` ended with a traceback). `autorun.py check` also takes `--strict`; both list only items with a problem or note.

- An OBJ's `.mtl` material file is now placed before the OBJ, and the `mtllib` line is rewritten to the final name (after any shortening or `~` suffix) even when the line uses a tab or the name has spaces or non-ASCII characters. Tests now cover every new file type (drawings, extra formats, `.mtl`) against the Windows long-path rules and name collisions.

## 0.4.5

- Avoid existing file aliases that differ only in case or Unicode normalization, and escape Windows superscript-digit device names.

- Harden job readers with bounded reads, duplicate-key rejection, BOM support and file identity checks; unsafe job files receive failed statuses, and output paths with parent steps are refused.

- Report wording: retry hints name failed items with singular and plural counts, empty sections describe their own list, and slow-item notes no longer promise a successful export.
- `scripts/autorun.py`: an OUT that is an existing file is refused in one line by every command (`stop` crashed with a traceback), and each command's `--help` explains OUT (relative to the current folder, `~` expanded) and its exit codes.

- Keeping the computer awake now covers the whole export (tool libraries, clean-up and .f3z bundles too), is released however the export ends, is shared by overlapping exports on Windows, and a platform that refuses it leaves only a note in export.log.
- Retry missing, empty or locked staged output briefly without delaying readable files; accept changed extension case or an added suffix. Keep replacement on resume and use unique short temporary names for cross-volume copies.

- Job protocol 1 rejects job file ids ending in a newline, preserves queue order for epoch timestamps, and refreshes the heartbeat at the 10-second boundary; the protocol docs clarify status creation without hard links and request metadata handling.

- AGENTS.md: the Windows limit on OUT is stated one way (200 UTF-16 units) instead of two that contradicted each other, `check` says what it skips and when it exits 1, an `account_changed` stop says not to rerun, and the quoted `status` link messages match the real output; a test now checks each quoted message against the code.
- Up-axis detection no longer reports "unknown" for a design whose view vectors are very large or very small numbers.
- The project picker keeps readable hubs visible when another hub fails, and never substitutes a same-named folder for a missing folder ID.
- STEP export still tries hidden-body option setters when their getters raise; STEP-only hidden-body warnings no longer claim a `.f3d` was saved.
- Open designs: check every open copy for unsaved changes or another version, and keep unrelated windows opened by the person during export.

- `status`, the end-of-run summary and index.html now give the same counts and notes for the same folder: the slow-item count is the folder's (not just the last run's) in the summary, index.html shows the summary's headline, warnings and notes, and `status` counts link and account warnings once and shows stop, cancel and discovery-error lines even before a result file exists.
- Network drives and synced folders (OneDrive, Dropbox, iCloud Drive): UNC and mixed-separator paths work, a file a sync client holds for a moment is retried, an online-only placeholder or a file replaced while it was being checked is exported again instead of being trusted, and a dropped network connection stops the export cleanly (resume by rerunning).
- Release packaging excludes local files by selecting only add-in source and assets; the macOS installer uses a private staging folder instead of deleting an existing staging folder.

- Protect CSV report cells beginning with formula characters with an apostrophe, including names, paths and error text.
- `.f3z` bundles: an assembly whose nested links cannot be read is reported "not built" instead of getting a partial bundle; a bundle is rebuilt when a linked design's file went missing or changed size, or the links between its designs changed; link loops and a design linked to another version of itself keep every link; members over 4 GB are written as Zip64 correctly.
- The memory guard no longer stops an export early after the computer's clock jumps backwards (it starts counting again), and `--restart-fusion` never restarts Fusion more than 20 times, even when asked for more. AGENTS.md now states the guard's 2 GB minimum and names the force option correctly (`--restart-fusion=force`).
- Tool libraries: an error message that carried a library's URL (which can hold account ids) is no longer written to `manifest.json` or the report; Autodesk's sample libraries are also skipped when another location lists them; a saved library file you edited is never written over, even when its size and time still match the record.
- Older versions: a file already in `Older versions`, or one reached through a link that leads outside the export folder, is never moved or deleted; a file two older versions share is kept while either still needs it; `.f3z` copies kept beside an assembly follow the same rules; a move cut short by a crash is finished as a move even if the next run asks to delete.
- A damaged remembered output folder (not text, or with a null character) no longer breaks the export dialog: it suggests the first-use folder and keeps the other choices. A choice that cannot be saved (an encoding error) no longer stops the dialog either.
- Two designs or folders whose names become the same once cleaned (case, accents, removed characters) now get the same files every run, whatever order Fusion lists them in, and a design keeps its `~tag` name when it gets a new version. A name starting with a dot no longer makes a hidden file. The Windows limit on the output folder's path counts the way Windows does (UTF-16).
- Export checks accept STEP files with a UTF-8 BOM and long trailing whitespace, hide private paths in diagnostics unless `--names` is given, and consistently accept an empty manifest.
- Inventory keeps files in deeply nested folders and responds to cancellation between files and folders, including empty folders.

## 0.4.4

- `scripts/autorun.py` and `scripts/install.py`: an add-in update cut short (Ctrl-C, crash, files Fusion holds open on Windows) keeps or restores the working add-in and is repaired on the next run; a second terminal running `export` at the same time is told to wait instead of racing the first.
- `scripts/autorun.py export` exits 1 when the export stopped by itself (not only for a memory stop, which stays 75), and no longer crashes on a result file read while it is being written. A protocol job whose request file was removed is now finished (`canceled`, or `failed` if Fusion went away mid-job) instead of staying queued or running.
- A damaged `manifest.json` no longer stops the export: it is kept as `manifest.json.damaged-…` and the run carries on from `manifest.json.recovery` (a copy of the last good one) and the journal. Two exports finding the same abandoned `export.lock` at once can no longer both take it, a lock whose process id now belongs to another program counts as abandoned, and saving the manifest retries when another program (a virus scanner, a sync tool) briefly holds it on Windows.
- Resuming after a crash keeps every complete entry of a journal whose last write was cut short, and a saved file replaced by another of the same size and time is exported again.
- `docs/job-protocol.md`: a requester may install the latest compatible release (same `protocol`, Fusion meeting any `min_fusion`, with a fallback to an older or built-in one), not only a pinned one. Compatibility is said only through `protocol`: a release that would break an existing requester raises it.

## 0.4.3

- A job's `<id>.status.json` now says `canceled` for `state` and `reason` (still protocol 1; the agent file lists the feature `canceled`). Readers should accept `cancelled` too, as written by 0.4.2 and earlier. `manifest.json` `runs[]` and `autorun-result.json` also carry `canceled`, with `cancelled` still written beside it.

## 0.4.2

- The add-in's manifest has a stable `id` (`07e296c8-3640-4485-9e8b-19407bbf8eb6`), the same in every release from now on, so add-in stores and installers can tell it apart from other add-ins. Updating from 0.4.1 keeps the add-in's place in Fusion's list and its Run on Startup setting (checked on real Fusion).
- American spelling throughout ("Canceled", "color", checkboxes are "checked"); job protocol values unchanged.

## 0.4.1

- **Which way is up.** Each exported design's `manifest.json` entry records `"up_axis": "z"` or `"y"`, read from the design's own Top and Front named views when it is exported (the Top view looks down -Z and the Front view's up is +Z, or -Y and +Y; both must agree). When they are missing, disagree or cannot be read it is `null`, with `up_axis_error` saying why; `null` or absent means unknown. Nothing in the design or the view is changed. `index.csv` has a new last column `up_axis`, and `index.html` says "Y up" beside a Y-up design. Designs already up to date keep their entry (no `up_axis`) until they are exported again. See [docs/manifest-schema.md](docs/manifest-schema.md#up-axis).

## 0.4.0

- `inventory.json` now starts with `schema_id: "cad-export-inventory/1"`; its layout is documented in `docs/inventory-schema.md`. `export.lock` is created with its contents in one step, so two exports starting at the same instant can no longer both take a folder.
- **Other programs can ask the running add-in to export (job protocol 1).** While Fusion runs with the add-in switched on, it keeps `~/.cad-export/agents/fusion-bulk-export.json` (`%USERPROFILE%\.cad-export` on Windows) up to date (version, Fusion's version, whether an export is running; rewritten about every 10 s, removed when the add-in stops) and watches `~/.cad-export/jobs` for job files another program on the same computer writes. Each job is claimed (so only one Fusion takes it), checked at once (an unknown field or a wrong value fails it with the reason), queued, and run one at a time in the order requested, by the same code as a command-line job, never while another export runs (it waits) and never into a folder another export is using (it fails at once with `folder_busy`). Its `<id>.status.json` says queued, running (with progress by item, and counts), done, failed (with a reason code) or canceled, with the paths of `manifest.json` and `autorun-result.json`; messages hold counts only, never names. A `<id>.cancel` file cancels a queued job, or stops a running one between items. A job left running when Fusion closed or crashed is marked interrupted at the next start. A job can ask for everything, some hubs, projects or folders (by id), or a list of designs by id, each exported at its current version into its usual folder, with the designs they link to (`include_references`, on by default); `formats` `["f3d", "step"]`, `["f3d"]` or `["step"]`; `.f3z` bundles, older versions, tool libraries (off by default for a design list); and `action: "inventory"`. The add-in still only reads from the Fusion account, and a job file is never changed. See [docs/job-protocol.md](docs/job-protocol.md).
- **STEP only.** A design can be exported as its STEP file (and thumbnail) without its `.f3d`: a job's `formats: ["step"]`, or `"archive": false` in a command-line job file. Its manifest entry says `"archive": "off"` and records the STEP only; `index.html` and `index.csv` say ".f3d not requested", the summary notes it, and `check` checks the STEP and counts the design as STEP only. A STEP Fusion will not write fails such a design. A design exported earlier with its `.f3d` stays up to date; a later export that asks for the `.f3d` adds it.
- `manifest.json` now names its documented format and writer on every save: `"schema_id": "cad-export-manifest/1"` and `"exporter": {"name": "fusion-bulk-export", "version": ...}` (see [docs/manifest-schema.md](docs/manifest-schema.md), with a JSON Schema). Folders written before read as before; a folder naming a format this version does not know is refused in one line (`check`, `bundle`, export) instead of being guessed at.
- Releases also carry `FusionBulkExport-X.Y.Z.zip.sha256` and `FusionBulkExport-release.json` (version, zip URL, SHA-256, protocol), built by `scripts/release.py prepare`.

## 0.3.5

- **Every export now says which designs are assemblies with designs inserted from other designs.** Their `.f3d` holds only links to those designs, so another program opening that one file sees just the assembly's own bodies. The summary (results window, `export` and `status` on the command line) says, with the count only: "3 assemblies use designs inserted from other designs. Their .f3d holds only links to them; the full geometry is in their .step, and every inserted design is in this folder too. To build an .f3z beside each, run the export again with "Also build .f3z for assemblies" checked, or: python3 scripts/autorun.py bundle <folder>." (when some inserted designs are not in the export, it says how many; without STEP files it does not mention them). It counts every design in the folder whose newest exported version inserts at least one other design, each once, including designs already up to date from earlier runs, and it works from the `references` already recorded in `manifest.json`, so folders from earlier versions need no new export. `index.html` has a new section **Assemblies with inserted designs** naming each one with a link to its folder and files and, for each inserted design, a link to its exported `.f3d` (or "not in this export"); `index.csv` has a new `inserted_designs` column (the inserted designs' `.f3d` paths, separated by "; "); `export.log` has one line per assembly with its name and how many designs are inserted into it; `check` prints the count as a note, never as a problem.
- **Optional: an .f3z beside each assembly, built from the exported files.** A new box **Also build .f3z for assemblies** (off by default, remembered; note "A single file with its inserted designs, beside the .f3d."), `--f3z` on `export` (job key `"f3z_bundles"`), and a new command `python3 scripts/autorun.py bundle <folder>` for a folder already exported (no Fusion; `--older-versions move|keep|delete`). Each assembly gets `<assembly> v<N>.f3z` beside its `.f3d`: an .f3z-style bundle (a Deflate zip laid out as Fusion's own: `Manifest.json`, one UUID-named `.f3d` per distinct design, `DesignDescription.json` with the link graph and each design's lineage and version URNs) holding the assembly's `.f3d` and those of the designs inserted into it, nested ones too, each copied byte for byte. The `.f3d` files Fusion wrote are never changed, moved or replaced. It is not Fusion's own File > Export `.f3z` (that one re-saves each design and may differ). Inserted designs are matched by cloud id and the version the assembly uses: each link in `references` now records its `version`. The links' neutronRole is read from the assembly's `Manifest.dat` when the Python building it reads Zstandard (3.14 or newer; not Fusion's own), else left out and added by a later `bundle` on such a Python. Not built, with the reason in the report, when an inserted design (that version) is not in the export, a `.f3d` changed since it was exported, links are out of date with no versions recorded, or another file has the name. Recorded on the assembly's entry as `f3z` (role `f3z_bundle`, path, size, SHA-256, members) or `f3z_not_built`; rebuilt when one of its designs changes, the previous one following **Older versions of a design** (`f3z_older`); one changed since it was built is never written over; an assembly's older version moved or deleted takes its `.f3z` along. The assemblies note now ends "To build an .f3z beside each, run the export again with "Also build .f3z for assemblies" checked, or: python3 scripts/autorun.py bundle <folder>." or, once built, "Built 3 .f3z files beside them." and "1 could not be built; the report says why."; `index.html` links each `.f3z` (F3Z) beside its assembly, `index.csv` has a new last column `f3z`, `check` checks each one, and `status` shows the last run's `.f3z` counts. The dialog's first size is 800 high (was 740).
- A folder exported by an earlier version records which version of each inserted design an assembly uses on its next export, for assemblies already up to date too (read from Fusion's file list, nothing is opened or exported again), so an `.f3z` can then be built for every assembly.

## 0.3.4

- **CAM tool libraries are exported too.** Each of your own tool libraries (Manufacture > Tool Library: Local, cloud, hub and external ones; Autodesk's sample libraries are skipped) is saved once per export, at its start, before any design, as `Tool libraries/<location>/<folders>/<library>.json`, the library as Fusion hands it to add-ins (`ToolLibrary.toJson()`), ready to import in Fusion again (Tool Library > right-click a library folder > Import). The dialog has a new box **Tool libraries** (on by default, remembered) with the note "Your CAM tool libraries, one .json file each."; the command line has `--no-tool-libraries` and `--tool-libraries-only` (only the libraries, no designs: quick); a job takes `"tool_libraries": true | false | "only"`. Unchanged libraries are "up to date" and not written again; a changed one replaces its file and its previous copy follows **Older versions of a design** (moved to `Older versions/Tool libraries/...` as `Mills (2026-11-20).json`, kept beside under that name, or deleted), only while that copy is unchanged since export. A library gone from Fusion keeps its file. `manifest.json` has a new top-level `tool_libraries` list (location, URL scheme only, path, tool count, bytes, SHA-256, export date, status and error); the summary says "Exported 3 tool libraries (412 tools).", `index.html` has a Tool libraries section, `index.csv` a `tool_library` row each (new `location` and `tools` columns), and `status` and `check` cover them (`check` verifies size and SHA-256; a missing file is a problem). A Fusion without the CAM API, or one that fails reading the libraries, gives a warning in the summary; the designs are exported all the same. Nothing in Fusion is ever changed. A hub named "Tool libraries" gets a "~1a2b" suffix on its folder. The dialog's first size is 740 high (was 700) for the new row and its note.

## 0.3.3

- **Behavior change for re-runs: older versions are now moved into an `Older versions` folder by default.** When a design got a new version since the last export, re-exporting used to leave the old version's files beside the new ones (`v3` beside `v4`). Now, once the newest version is saved and checked (complete, no STEP failure), the files this export recorded for the older versions are moved (not copied) into `Older versions` at the top of the export folder, under the same folder path; a name already taken there gets " (2)", " (3)"… before its extension. This also happens on a run where the newest is already up to date, so the first re-run tidies an existing folder. The new dialog choice **Older versions of a design** (remembered; `--older-versions move|keep|delete`; `"older_versions"` in a job) offers **Move to the Older versions folder** (the default), **Keep beside the newest** (the old behavior) and **Delete**. Nothing the export saved is ever deleted unless you pick Delete. Only files `manifest.json` lists for an older version of the same design, inside the folder and unchanged since export (size and SHA-256), are moved or deleted; a changed one keeps its version where it is ("kept: changed since it was exported"), and files you added yourself are never touched. Older versions stay in the manifest as `"status": "moved"` (with `moved_files`, each with `moved_to`) or `"status": "removed"`, with the date; the summary says "Moved N older versions (M files) to Older versions." or "Deleted N older versions (M files).", `index.html` lists them under collapsed sections, `index.csv` has `moved` and `removed` rows, `status` counts them and `check` does not count them as problems. Later exports, `check`, the report and the link map never look inside `Older versions`; links (`references[].path`) point at the linked design's newest exported `.f3d`. A hub named "Older versions" gets a "~1a2b" suffix on its folder.
- Designs the export opens are closed again afterward in every case, so a long run no longer leaves some of them open in Fusion (a linked design opened under another version than one already open, one Fusion opened a moment late, or one it showed instead of keeping hidden). Documents that were open before the export are never closed. `export.log` and `manifest.json` record how many documents were open at the start and end of a run.
- STEP files include hidden bodies and hidden components when Fusion allows it: the add-in sets the STEP export's `isIncludingInvisibleBodies` and `isIncludingInvisibleComponents` when that Fusion has them (only the export options change; nothing in the design is shown or hidden). Each design's manifest entry records `step_includes_hidden` (`true`; `false` when this Fusion has neither; `null` when only one exists or setting failed, with `step_hidden_error`). In a real run, 24 of 491 designs had an empty STEP only because all their bodies were hidden.
- The STEP check compares against the right number: every distinct solid body of the design when hidden bodies were included ("STEP has 40 solids, fewer than the 96 distinct ones in the design"), else the visible ones as before. The tolerance is unchanged.
- A design with no solid bodies at all (sketches, surfaces or meshes only) is no longer a warning: its empty STEP is expected. Its row in `index.html` and `index.csv` (new `note` column) has the note "No solid bodies (sketches only): its STEP is empty." (or "surfaces only", "meshes only"), the warnings count in the results window, `index.html` and `status` leaves it out, and `check` does not flag it (`no_solid_bodies` in its counts). The manifest records `step_note`, and `surface_bodies` and `mesh_bodies` for such designs.
- When Fusion cannot include hidden bodies, the warning says so in plain words: "Its STEP leaves out 3 hidden bodies; they are in the .f3d." or, when that leaves the STEP empty, "All its 3 bodies are hidden, so its STEP is empty; they are in the .f3d." The summary, `index.html` and `status` add one note when that happened ("2 designs have a STEP file without their hidden bodies: ..."); `check` prints it as a NOTE (`hidden_left_out`), never a problem, also with `--strict`.
- Folders exported by earlier versions read the same way: their recorded STEP warnings are worked out again from the recorded counts, so sketch-only designs stop counting as warnings without exporting again.
- Counts of solids read as plain English ("STEP has 1 solid, ...").

## 0.3.2

- The STEP file is an option, on by default: the dialog's "Also save a STEP file for each design" (remembered; unchecked, a note says "Without STEP you get only .f3d files, which open only in Fusion."), `--no-step` on the command line, `"step": false` in a job. Without it each design is saved as `.f3d` only; its manifest entry records `"step": "off"`, `index.html` and `index.csv` show "STEP not requested", the summary, report and `status` say "STEP files were not requested for this export.", and `check` treats it as intended. Exporting into the same folder with STEP on again adds every missing STEP (those designs are exported again); with it off, a folder that has STEP files keeps them and nothing is exported again.
- A STEP that Fusion cannot write no longer throws the design away: its `.f3d` is kept, with the warning "Saved, but Fusion could not write its STEP file" (counted under warnings, `"step": "failed"` with the reason in the manifest), and the next export tries the STEP again. Before, the design counted as failed and its `.f3d` was discarded (or, for an incomplete STEP, left on disk unrecorded).
- `manifest.json` maps every link to its exported file: each of a design's `references` has the `path` of that linked design's exported `.f3d` in the folder (null when it is not exported there), filled in at the end of every run, so a design exported after the assembly that links to it is found too. Each file of an entry has a `role` (`archive`, `step`; the thumbnail `thumbnail`). Older folders are read as before.
- README: "Why is my assembly's .f3d almost empty?" in Questions (the assembly's `.f3d` holds its own bodies and its links; each linked design has its own `.f3d` in the export, and the assembly's `.step` has the full geometry).
- The low-memory note no longer shows on nearly every export on an 8 GB Mac: macOS's everyday "warning" memory pressure no longer counts, only a lasting "critical" one (the memory stop rule is unchanged).
- The dialog no longer makes Fusion log "maximumHeight: 3 : invalid argument value" twice each time it opens (the tree's "no maximum" is now given only when the tree is made; its height is unchanged).
- Command line: a job rejected at once (an output folder Fusion cannot use) prints just the one rejection line ("Waiting for ..." appears only after 5 s), and an empty output folder the command had just created for it is removed again. `--restart-fusion`'s help is one short sentence.
- README: a short Questions section (Linux, exporting by hand).
- Long runs: when Fusion itself uses too much memory, the export stops itself cleanly ("Stopped: Fusion is using a lot of memory"; close Fusion, open it again and export to the same folder to carry on). It judges Fusion's own memory, not how full the computer is: it stops only when Fusion holds over 70% of the computer's memory, or has grown by over 4 GB in the run while the computer is under memory pressure (macOS's own pressure level; on Windows, little commit and physical memory left), and only when that holds for 5 designs in a row over at least 30 seconds, never before the 25th item and never while Fusion holds under 2 GB. When other programs use up the memory, it goes on, and only when the computer stays critically short of memory for a while (macOS's critical pressure level, not the warning level an 8 GB Mac reports almost all the time with Fusion open; on Windows, little commit and physical memory left) do the report, the results window and `status` say "This computer was low on memory during the export; closing other programs may speed it up." Switch it off with `FUSION_BULK_EXPORT_MEMORY_GUARD=off` or `"memory_guard": false` in `settings.json`.
- The report (`index.html`) and `status` show how much memory Fusion used ("Fusion memory: 1.4 GB ..."; in `status`, over every run into the folder); `export.log` and `autorun-result.json` record it over the run (a line at design 25, then every 100).
- The add-in lets go of everything of Fusion's after each design, also after a failed one, and runs Python's garbage collector after each item.
- Command line: `export --restart-fusion` (opt-in) finishes a long job by itself: after a memory stop it quits Fusion politely (only when nothing but an empty "Untitled" is open in it), opens it again and carries on; after a crash it opens Fusion again. At most `--max-restarts` times (20), never more than once per 50 designs (a memory stop sooner than that ends the command with 75 and one line saying a restart would not help); `--restart-fusion=force` also ends a Fusion that will not quit within 60 s.
- Counts read as plain English everywhere: "1 design", "8 designs", never "design(s)" (results window, message box, report, `status`, `check`, progress, the tree's "chosen" line, inventory log lines).
- Drawings and electronics are explained without jargon: "Drawing not exported: Fusion's drawing export crashes when an add-in runs it." with "To keep a copy, open the drawing in Fusion and use File > Export (PDF)."; "Electronics file (.fbrd) not exported: Fusion offers no export for it to add-ins."; the summary says "7 files can't be exported by an add-in (drawings, electronics). They are not failures; the report lists them."
- Network drives: an output folder on a mapped drive (such as `X:\Backups`) keeps its drive letter everywhere; the summary's "Report:" path used to show the `\\server\share` path behind it. Output folders given as a network path (`\\server\share\...`) work too: Fusion writes to the computer's temporary folder and each file is then copied into place whole.
- The results window now shows after long runs: it used to be replaced by a plain message box when Fusion took more than 5 seconds to open it (seen after a two-hour run). The add-in now waits while Fusion is busy and shows the box only when Fusion has been free for a while and still has not opened the window; the box now also says that nothing is lost.
- Command line: exit status 75 when the export stopped for memory, 76 when a restarted Fusion did not start the add-in, 77 when Fusion closed or crashed during the export (it used to wait until its time-out); `export --help` lists them all.
- Command line: a job whose output folder Fusion cannot reach or create (a network drive connected only in the terminal's session) is answered at once with one line and exit status 1; it used to be taken silently while the command waited up to 24 hours. If Fusion takes a job and no result appears within 60 s while it is idle, the command stops with a plain line.
- Command line: the installed add-in is judged by its files, not its install stamp, and the line says so plainly ("installed copy differs from this checkout; kept the installed one; run scripts/install.py to replace it"); the same files under an old version label are named as such. The Windows installer now copies every file (it kept an old manifest whose size had not changed).
- CI: the macOS test jobs run on pinned images (macos-15, and macos-15-intel for Python 3.9) instead of the queue-starved macos-latest.

Not included yet:

- Saving an assembly with its linked parts included in one `.f3d` is being tested; the copies it made could not be opened in Fusion, so it is not part of this release.

## 0.3.1

- Install steps match Fusion's current Scripts and Add-Ins window: no Add-Ins tab; check Run on Startup before switching Run on.
- README: timing is given as a range (3 to 9 seconds per design so far), from more accounts.

## 0.3.0

Tested on real Fusion 2706.1.17 on macOS and Windows 11 before release: the dialog and tree, small and whole-account exports (59 designs), resume from a folder made by 0.2, cancel and continue, long output paths, the results dialog and the command line. Not yet exercised on real Fusion: runs of hundreds of designs with this version, the pause after repeated failures, and a design whose links Fusion cannot read (covered by automated tests only).

### What you get
- Readable names: files and folders keep their real names, in any language, with only the characters Windows or macOS cannot store replaced. Designs are saved as `<name> v<version>.f3d` and `.step`. A short `~1a2b` suffix is added only when two items in one folder would get the same name, and same-named sibling folders stay apart.
- Export folders made by earlier versions keep working: what is already there keeps its short name and is not exported again; new items go in readable folders beside them, and the report says so ("Older exports keep their old folder names; new items go in readable folders").
- Other files are saved too: PDFs, images and uploaded files as they are, under their own names.
- Drawings and electronics are **not supported**: exporting a drawing's PDF through Fusion's API crashed Fusion itself in testing (on Windows and macOS), so drawings are never opened. They are listed with "Fusion cannot export drawings safely through its API (use File > Export in Fusion)"; electronics and other Fusion-only types with the reason the API cannot export them. Both count as "N not supported by Fusion's export (electronics, drawings)": a neutral line of their own in the summary, `index.html`, `index.csv` (status `unsupported`) and `status`, apart from failures and from what you chose to skip.
- Linked designs: when a design with links fails, the reason reads "A linked design is missing or cannot be opened (N links)" instead of Fusion's raw error, which is kept beside it in the report. Designs whose links point to older versions are exported as they are and noted (not a failure) in the summary, `index.html`, `index.csv` and `status`. `inventory.json` marks designs with links and out-of-date links. When Fusion cannot read a design's links at all (it answers with an error), the design is still exported, with a warning: "Links to other designs could not be read; the design itself was exported". Before, such a design failed at once on both tries.
- On Windows, names are cut at 64 characters so typical layouts stay under 260-character paths; a file whose full path is still longer is saved, and the summary and `index.html` say how many there are (Explorer may not open them; a shorter output folder avoids it). The output folder itself may be at most 200 characters on Windows: a longer one is refused with that reason in the dialog and on the command line.
- Each design's thumbnail is saved beside it as `<name> v<version>.png`.
- Exported files carry the design's modified date.
- A report in the output folder: `index.html` lists every item with its status and links to its files, failures first with the reason and what to do; `index.csv` has the same as a table.
- Separate counts: exported now, already up to date (designs), other files saved, other files already up to date, skipped, not supported, failed. A re-run no longer looks as if nothing happened.
- Each STEP is checked as it is written: a broken file is tried again, and a STEP with no bodies, or fewer solids than the distinct bodies Fusion showed, is exported with a warning, shown at the end and in the report. Other differences in the count (a STEP may write a part used twice once or twice) are only recorded.
- Slow items: an item Fusion takes more than a minute on (a design locked in another team can block it for minutes) is listed under "Slow items" in `index.html` (`slow_seconds` in `index.csv`), and the summary says how many. A design whose failed attempt took more than two minutes is not tried a second time in that run.

### The dialog
- Shows the version that is running.
- **Save to** row with **Browse…**, remembered between runs (first suggestion: `Documents/FusionExport`). The line under it says when the folder already holds an export ("Continues the export in this folder").
- **Also save other files (PDFs, uploads)**, on by default and remembered.
- The tree: a filter box for project names, keyboard use (arrows, Space, Enter), a file count beside each opened project or folder, projects already in the chosen folder marked as exported, a loading row while a folder opens, and an error with **Retry** when a folder cannot be listed instead of a silent "No folders".
- The progress bar moves within a project, and the text shows the time so far, the average time per design and how many failed. Other files show as "file N". The item is named before Fusion starts on it, so a stall shows where (`export.log` gets an "exporting" line first too).
- The export dialog: the tree spans the whole width of the dialog and comes last, after **Save to**, the other-files box and the **Export** choice, so every control is in view at first (the dialog opens 520 x 600, which fits a screen 1080 points high); its height is set explicitly and no longer depends on what the page shows (a test build showed it as a thin strip on macOS); its scrollbars follow the light or dark theme. Long names end in "…" with the full name on hover; **Save to** and **Browse…** sit on one row, with the folder below (a very long path is shortened in the middle, the full path on hover).
- A results dialog at the end, with **Open report** and **Open folder** on its page and one **Close** button: a one-line headline (Finished, Canceled, or Stopped with the reason), the counts with zero rows left out, up to three failures by name with "and N more in the report", "Run again to retry the N failed" when something failed, notes (not supported files, slow items, low disk space, long Windows paths) and the output folder. The page is written with the results already in it, so it never waits for Fusion to pass them on; if a button gets no answer within 2 seconds, the page shows the path with **Copy**. Only if Fusion cannot open the dialog at all does the same summary come in a message with OK, and `results-fallback.log` beside the add-in says why.
- Expected problems (a folder that cannot be used, a damaged manifest, a full disk, Fusion signed out) are explained in a sentence or two with what to do. Anything unexpected is saved to `errors.log` beside the add-in, and the dialog shows the details ready to copy into an issue. Those details leave out paths and project and design names.
- On a Fusion too old for the tree, the dialog still opens and offers Everything.

### Reliability on big accounts
- The export stops itself after 5 designs fail in a row (offline or signed out) or when the disk is full or the output folder is gone, instead of failing everything that is left. From the button it pauses with the reason and the last error and asks "Try again now?" (OK carries on, Cancel stops).
- One export at a time per output folder: `export.lock` is held while a run uses it, and a second export into the same folder (another Fusion, or a command-line job) is told "Another export is using this folder".
- Warns when less than 1 GB is free, and keeps the computer awake while it runs.
- Designs that an assembly opens alongside it are closed again afterward, so a long run no longer fills Fusion with open documents. Designs you had open, and new unsaved documents, are never touched.
- After a crash of Fusion mid-export, the next run clears the stale `export.lock` (its process is gone) and the half-written `.staging` by itself.
- Finished items are recorded in a small journal file, and the manifest is rewritten only every 50 items or 30 seconds, instead of after every design.
- Resuming compares each file's size and modified time instead of reading every file again.
- No limit on how deep folders go (on Windows the output folder's own path may be at most 200 characters). Fusion writes to a short temporary path first and the add-in moves the file into place, because Fusion stops responding when handed a very long path on Windows.

### Command line
- `autorun.py check OUT` checks every exported file again without Fusion; `verify-export.py` now runs the same checks.
- `--designs-only` leaves out the other files. `--drawings` is still accepted for one release but does nothing: it prints one line saying drawing export was removed because it can crash Fusion.
- `--limit N` stops after exporting N designs in this run; designs already up to date and other files do not count, and the other files of every folder visited up to then (the rest of the folder where the limit was reached included) are still saved.
- `--folder PROJECT_ID:id=FOLDER_ID` chooses a folder by its id (listed in `inventory.json`), which also works for names with `/` in them.
- `status` prints the new counts, when a run stopped itself and why, low disk space, link problems and out-of-date links, and includes items still only in the journal.
- Stopping the command (Ctrl-C) or a timeout before Fusion started the job withdraws the job, and the command says so in one line (no traceback), so Fusion does not run it later by itself. An output folder that cannot be created is one plain line too.
- The toolbar button and command-line jobs work side by side: the button stays after a command-line export, and a job sent while someone exports with the button gets a "busy" answer instead of waiting. The answer is written beside the add-in, never into the running export's folder.
- The command installs the add-in from its checkout only when none is installed or the installed one is older by version: it never downgrades, keeps one of the same version, replaces nothing while an export runs, and says in one line which add-in it used.
- The command no longer edits the add-in's settings to make Fusion start it: if the add-in is not running, it says how to switch it on.
- `reset` is no longer needed; it only clears job files left by an earlier version.

### Install
- macOS: `Install (macOS).command` is not signed; the first time, right-click it and choose Open (or System Settings → Privacy & Security → Open Anyway). The README and the download's `README.txt` say so.
- The download is one folder, `FusionBulkExport-<version>`, with `Install (macOS).command`, `Install (Windows).bat` and a `README.txt`. The installers copy the add-in into Fusion's add-ins folder, so the green "+" step is no longer needed: switch it on in Fusion and check Run on Startup.
- `scripts/install.py` does the same from a download of the repository (`--uninstall` removes it).
- Every installation carries `install-stamp.json` (its version and a hash of its files); `install.py`, both zip installers and the command line put the same one in place.

### Under the hood
- Removed a developer test from the add-in that could upload files: nothing in the download can upload, save or delete anything in your account, and a test checks the zip for it.
- Tests run on macOS, Windows and Linux for every change, with a privacy scan.
- `scripts/release.py prepare X.Y.Z` sets the version, moves these notes under it, runs the tests and builds the zip.
- `SECURITY.md` and `CONTRIBUTING.md`; the bug form asks for `errors.log`, which is safe to paste.

## 0.2.3

- Exports stream: each folder is listed and its designs exported before moving on, so the first files appear within seconds, even on large accounts (no long "Discovering designs…" wait).
- The progress dialog shows the project number, folder and design it is on, including while it is listing.
- README: a copy-paste prompt for AI agents, a note that timing varies with design complexity.

## 0.2.2

- Clearer quick start: download, add to Fusion, export, step by step.
- Big accounts: the README, AGENTS.md and the dialog itself suggest exporting one project or folder at a time into the same output folder, with timing to expect.
- Windows: the final dialog shows the output folder with backslashes.

## 0.2.1

- Large accounts: the inventory logs progress per project, saves `inventory.json` as it goes and stops between projects when a `STOP` file appears; `--limit` stops listing as soon as it has enough designs.
- Tested on Windows 11: inventory of a large account and a small trial export.

## 0.2.0

- Tested on real Fusion through the toolbar button (Everything, 59/59) and the launcher (one folder); the Export button stays grayed out until something is chosen; the dialog opens wide enough for names, and the button sits on the toolbar.
- Choose what to export in a tree of hubs, projects and folders (folders load as you open them; tri-state checks; a project's own files count only when the project itself is checked); `--project` and `--folder` do the same for the unattended launcher.
- Download the add-in as one zip from the release page; README starts with a three-step quick start.
- First real-Fusion run (2706.1.17, macOS): 59 of 59 designs exported and checked.
- A design already open in Fusion is exported from the open copy (unless it has unsaved changes or is another version).
- The manifest records each design's solid-body counts; `verify-export.py` compares them with the STEP (differences are notes; `--strict` makes them failures).
- Archives are always `.f3d`: Fusion's API cannot write `.f3z` (asked for one, it silently writes `.f3d`). Each design's referenced designs are listed in the manifest under `references`, and an export that reports success without writing its file is now a failure.
- Fixed: the add-in failed to load inside Fusion (its own folder is not on Python's path).
- `autorun.py diagnostics` records the export-related API of the running Fusion build.
- Unattended export on macOS and Windows (`scripts/autorun.py`): inventory, per-project trial, resumable full run, status, stop; the add-in keeps watching for new jobs in the same Fusion session.
- AGENTS.md: step-by-step guidance for an AI coding agent running the backup for you.
- Projects or folders that cannot be read are logged and skipped instead of ending the run.
- `scripts/verify-export.py` checks archives and STEP files in an export folder.

## 0.1.0

- First release: export every design in your hubs as .f3z (when it references other designs) or .f3d, plus a STEP of the same version; keeps the project and folder tree; resumable with a manifest.
