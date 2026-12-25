# Guidance for AI coding agents

You are helping a person back up **their own** Fusion account to **their own computer**
(macOS or Windows). This tool exports every design they can access as `.f3d` plus a
`.step` under its real name, in the hub/project/folder layout, and saves their other files
(PDFs, uploads) beside them. Drawings are exported after the designs, as DXF, DWG, and PDF
(off by default; see `--drawings`). Electronics (boards, schematics, libraries) are exported as
EAGLE files, PDF, and STEP only with `--electronics` (off by default); otherwise they are listed as
not supported and never opened. Links
between designs are mapped in the manifest (`references`, each with the `path` of the
linked design's exported `.f3d`, or null). Fusion's API cannot write `.f3z` bundles; on
request the tool builds an .f3z-style bundle beside each assembly from the exported `.f3d`
files (never changing them). It only reads from the account. Work on the person's machine, in a terminal, with them nearby.

## Rules

- **Only the signed-in person's own account.** Do not run it for an account that is not
  theirs, and do not sign in for them.
- **Never upload, change, or delete anything in the account.** The export only reads.
- **Names are private.** `manifest.json` (and its `.recovery` and `.damaged-…` copies), `manifest.journal`, `index.html`, `index.csv`,
  `Drawings to save by hand.html`, the `Saved by hand` folder, `export-resume.json`,
  `inventory.json`, `export.log`, `autorun.log` and `autorun-result.json` contain hub,
  project and design names, and so does the output folder's own layout. Error text in
  those files can carry names too (the add-in's own `errors.log` leaves paths and names out,
  but check it before quoting it). Never paste any of it into chat transcripts, issues, pull requests,
  pastebins or anything that leaves the machine. Report counts, sizes, and error *types*
  only; `scripts/autorun.py status` and `scripts/autorun.py check` (without `--names`)
  print counts only.
- Ask before deleting anything on disk, including a previous export folder.

## What needs the person

- Installing Fusion and signing in (their credentials, never yours).
- Once: switching the add-in on in Fusion. **Shift+S** (Utilities > Add-Ins > Scripts and
  Add-Ins), find **FusionBulkExport** in the list (Search, or check **Add-ins** under
  **Type**), check its **Run on Startup** box first, then switch **Run** on. The window
  closes when it is switched on; that is normal. Fusion keeps that setting itself; you
  cannot set it.
- Closing a Fusion dialog that blocks the export, or saving a design that is open with
  unsaved changes.
- Operating-system prompts (file access, firewall, the unsigned installer on macOS).

## Steps

Below, `python3` means `py` on Windows and `OUT` is the output folder.

1. **Prerequisites.** Fusion installed and signed in. Python 3.9+: `python3 --version`
   on macOS; on Windows `py --version` (else `winget install Python.Python.3.12`).
2. **Get the code.** `git clone` this repository, or download and unzip it. Work from
   its root folder.
3. **Pick OUT**, an absolute path: `~/FusionExport` on macOS, `C:\FusionExport` on
   Windows. Relative OUT paths use the current folder; a leading `~` expands to home; OUT cannot be a file.
   On Windows OUT may be at most 200 characters. Use the same OUT for every run.
4. **Inventory** (opens no design): `python3 scripts/autorun.py inventory OUT`. It prints
   hub, project, file, and design counts; tell the person the counts only. If it says the
   add-in has not started, ask the person to switch it on (above); the command keeps
   waiting and carries on by itself. On a large account the inventory takes minutes.
5. **Check disk space.** Compare free space (`df -h ~`, or `Get-PSDrive C` on Windows)
   with the design count: budget roughly 5–20 MB per design, more for large assemblies.
   If it looks tight, tell the person before going further.
6. **Trial on one small project.** Read project ids and file counts from
   `OUT/inventory.json` locally (do not echo names) and pick a project with a few designs:
   `python3 scripts/autorun.py export OUT --project PROJECT_ID`.
   If one project holds nearly everything, add `--limit 3` instead: it stops after
   exporting 3 designs in this run (designs already up to date, versions exported again, and
   other files do not count; the other files of the folders it visited, the rest of the last one included,
   are still saved); the full run reuses what it exported.
   The command prints one line saying which add-in it uses: it installs this checkout's
   only when none is installed or the installed one is older, never downgrades, and
   replaces nothing while an export runs. An installation cut short is repaired on the next run.
   Only one terminal at a time can run `export`: a second one says so and stops; run it again
   once the first has finished. Do not work around that; tell the person if the
   line says an installed add-in is kept and they expected this checkout's.
7. **Check it:** `python3 scripts/autorun.py check OUT`. Expect exit 0: every file is there
   unchanged, every archive opens, every STEP has a valid header and ending (including a UTF-8 BOM
   and trailing whitespace). Moved or deleted older versions are not checked. Check diagnostics omit
   private paths unless `--names` is given. NOTE lines (a STEP missing bodies) are not failures;
   failed exports make this command exit 1.
   `check OUT --json` gives the same counts as one JSON object (`docs/check-json.md`), useful for reporting counts.
   Check reports a missing-files count; report the count only. Run the export again to restore missing files.
8. **The rest.**
   - **Hundreds of designs or more: one project at a time.** Tell the person, then run
     `export OUT --project ID` per project into the same OUT, and `check OUT` after each.
     About 3 to 9 seconds per design so far; complex designs take much longer.
     Time the first project, then read the "Time per design (last run, N designs)"
     line from `python3 scripts/autorun.py status OUT` to see which step dominates
     (see **Slow export** below).
   - **Over about 500 designs: add `--restart-fusion`**, after telling the person it will
     close and reopen Fusion by itself (only when no saved design or unsaved document is
     open in it; they must not work in Fusion meanwhile, and Run on Startup must be on).
     Long runs can make Fusion use more memory; when Fusion itself holds too much for a
     while (at least 2 GB and over 70% of the computer's memory, or over 4 GB more than at the
     start while the computer is short of memory, for at least 5 items and 30 s, never before the 25th) the
     export stops itself (exit 75) and this flag restarts Fusion and carries on, at most 20
     times, never more than once per 50 designs: a memory stop sooner than that ends the
     command with 75 and a line saying a restart would not help (other programs, or Fusion
     itself, keep memory high: tell the person). If memory stops look wrong, rerun with
     `FUSION_BULK_EXPORT_MEMORY_GUARD=off` set. Do not use `--restart-fusion=force` unless the
     person agrees: it ends a Fusion that will not quit within 60 s, losing anything unsaved in it.
   - Otherwise: `python3 scripts/autorun.py export OUT`.
   - The person may lose access before everything is saved: add `--recent-first`. It lists the whole
     selection first (minutes on a large account; `autorun.log` shows the item count, and `stop`
     works), then exports the designs changed most recently first, across folders, projects, and
     hubs, and the other files after all designs. Rerun the same command to carry on in that order.
     With `--limit N` it exports the N most recently changed designs not yet exported and no other files.
   - Only part of the account: `--project ID` for whole projects, `--folder ID:Folder/Sub`
     or `--folder ID:id=FOLDER_ID` (ids from `folder_ids` in `inventory.json`) for single
     folders with their subfolders; both repeat. `--designs-only` leaves out the other files.
     The person's own CAM tool libraries are saved first, one `.json` each in `OUT/Tool libraries`
     (Autodesk's samples are skipped); `--no-tool-libraries` leaves them out, and
     `--tool-libraries-only` saves only them (no designs: quick, for someone who only wants their tools).
     Do not pass `--no-step` unless the person asks for it: without the `.step` an assembly's
     full geometry and anything readable outside Fusion are missing.
     By default the files of designs' older versions (only those the export wrote, and only
     unchanged ones) are moved into `OUT/Older versions` once the newest version is saved; tell
     the person so. After a design moves or is renamed, older versions still follow this
     policy, even if they remain under the old folder or project. Do not move or delete
     them by hand. `--older-versions keep` leaves them beside the newest. Do not pass
     `--older-versions delete` unless the person asks for it: it deletes them, which cannot be
     undone.
     Deleted files stay listed in the manifest with the deletion time. An interrupted deletion
     resumes on the next run, checking the remaining files again before deleting them.
     `--f3z` also builds an `.f3z` beside each assembly's `.f3d` at the end, from the exported
     files (pass it when the person wants one file per assembly; it is not Fusion's own File >
     Export `.f3z`). For a folder already exported: `python3 scripts/autorun.py bundle OUT`
     (no Fusion; Python 3.14 or newer also adds the links' neutronRole). The `.f3d` files are
     never changed.
     `--cloud-versions N` (or `all`) also exports the N newest earlier versions of each design that
     are still in the account, into `Older versions`, once every design has its current version. Off
     by default; pass it only when the person asks, and tell them each version takes as long as a
     design. First run without it, so everything current is safe; then the same command with it.
     With it, `--older-versions delete` moves the files instead of deleting them.
     Report `status`'s "Earlier versions" lines as counts only.
     Drawings are off by default. `--drawings` exports them after the designs, as DXF, DWG,
    and PDF. Fusion may show an Autodesk error report after a drawing; tell the person their
     files are complete and they can close it. Each drawing opens in a Fusion tab
     while it is exported and closes again. `--no-drawings` is still accepted;
     `--drawing-formats dxf,pdf` picks formats. A drawing
     that closed Fusion is recorded as crashed and skipped on later runs until
     `--retry-drawings`.
     Electronics are off by default too. `--electronics` exports each board as an EAGLE `.brd`,
     a `.pdf` and a `.step` (the 3D board), each schematic as `.sch` and `.pdf`, and each library
     as `.lbr`, after the drawings. It needs Fusion from May 2026 or later (a preview API); on an
     older Fusion they are listed as not supported. Each file opens in a Fusion tab while it is
     exported and closes again. A file that closed Fusion is recorded as crashed and skipped on
     later runs until `--retry-electronics`.
     `--formats iges,sat,smt,stl,3mf,obj,usd` also saves each design in those formats
     (all off by default; pass it only when the person asks). `--details` also saves each
     design's parameters, timeline, components, and joints as `.details.html` and `.details.json`
     (off by default; these hold names, like the reports: never quote them).
   - Renamed or moved designs: rerun the export into the same OUT. Unchanged designs
     follow their new name, folder, or project on disk without exporting again.
     Report the status line "Moved this run: N; renamed: N" as counts only.
     Moved designs also count as already up to date.
   - Progress: `python3 scripts/autorun.py status OUT` (counts only, including items still
     only in `manifest.journal`). Pause:
     `python3 scripts/autorun.py stop OUT` pauses between export steps; resume by running the same export again.
   - Fusion cannot be used during an export and must stay signed in. The add-in keeps the
     computer awake.
9. **Finish:** run `export` once more to retry any failures, then `check OUT`, then tell
   the person the counts (exported, already up to date (designs), other files saved, other
   files already up to date, skipped, not supported, failed, total size, slow items, tool libraries, and any link notes from `status`, including how many assemblies use designs inserted from other designs and how many .f3z were built or could not be), that `OUT/index.html` lists everything with reasons for any
   failure, and where OUT is. If `status` has a "saved by hand" line, tell them the counts and
   that `OUT/Drawings to save by hand.html` says how to save the rest (never open a drawing
   yourself; the files under `OUT/Saved by hand` are theirs, so never change or delete them). Report the pause line from `status` too (counts and seconds only).

## Troubleshooting

- **"Fusion has not started the add-in"**: ask the person to switch it on (above). The job
  waiting in `autorun.json` then starts; your command is still waiting and reports it.
- **"Fusion is busy"**: the person is exporting with the button. Only one export runs at a
  time; wait until their export has ended (its summary message appears), then run the same
  command again. The busy answer never touches the running export's folder.
- **The command keeps waiting although the add-in is on**: another program on this computer
  may have asked the add-in for an export (job protocol, `docs/job-protocol.md`):
  `~/.cad-export/agents/fusion-bulk-export.json` then shows `"busy": "job"`. Your job starts
  when that one has ended. Never delete or edit files in `~/.cad-export`: they belong to that
  program.
- **"The add-in failed to start"** plus a traceback: the Run switch springs back off.
  Report the error type (not paths with the person's name in them) and stop.
- **"Stopped by itself"** in `status`: the code says why. `failing` means 5 designs in a
  row failed (offline or signed out?): check sign-in, then rerun. `disk_full`: free space
  or pick a folder on a bigger disk, then rerun with the same OUT. `output_missing` or
  `output_unwritable`: the folder went away or cannot be written. `memory`: Fusion is using
  a lot of memory (exit 75); restart Fusion and rerun, or rerun with `--restart-fusion`.
  `account_changed`: do not rerun; check the design's version history in Fusion and
  report the problem without sharing private logs.
  A "Note: This computer was low on memory" line is not a stop: other programs held the
  memory; tell the person closing them may speed the export up.
- **"Fusion took the job but wrote no result"** or **"The add-in rejected the job: Fusion
  cannot use the output folder"**: Fusion cannot reach OUT (a network drive mapped only in
  your terminal's session, or a folder it may not create). Use a local folder, or have the
  person connect the drive in their own session.
- **Exit status** of `export`: 0 done (failed designs are counted, not an error: rerun to retry them); 1 the job failed, was refused, or stopped by itself (`failing`, `disk_full`, `output_missing`, `output_unwritable`, `account_changed`); 75 stopped for
  memory (restart Fusion, rerun); 76 `--restart-fusion` reopened Fusion but the add-in did
  not start (ask the person to check Run on Startup); 77 Fusion closed or crashed before the
  export finished (open it, rerun); 78 Fusion stuck opening one drawing or electronics file for 15 minutes (the person
  saves their work if they can and quits Fusion, Force Quit if needed; rerun); 130 interrupted. Rerunning carries on, except that an `account_changed` stop needs investigation first.
- **A design failed because it is open with unsaved changes, or another version is
  open**: have the person save or close it in Fusion, then rerun the export.
  Unchanged open designs are reused without closing their windows; all open copies are checked.
- **Timeout or Ctrl-C**: if Fusion had not started the job yet, the command withdraws it
  and says so ("The job was not started by Fusion and has been withdrawn"); run the command
  again. If the job was running, the add-in may still be working: check `status`; rerun the
  same command to keep waiting. Raise `AUTORUN_TIMEOUT_SECONDS` for very large accounts.
- **"Another export is using this folder"**: `export.lock` in OUT belongs to a running
  export (another Fusion, or a job). Wait for it; do not delete the lock while it runs.
- **Folders that could not be read** (counted in `status` as `discovery_errors`): a
  project or folder the account cannot open (permissions, deleted, offline). They are
  skipped; report how many, not which. A folder with single files Fusion could not read
  counts too; `unreadable_items` ("Unreadable items: N") says how many were left out. Then the
  export is not complete: run it again to try them, and report the counts.
- **"From an earlier export, not looked at again since: ..."**: an earlier run missed these (folders or
  items it could not read, or unfinished uploads), and no later run has looked at them again: another
  project was exported since, or the run was cut off. They are not in the last run's own counts
  (`status --json`: `earlier_discovery_errors`, `earlier_unreadable_items`, `earlier_unfinished_uploads`).
  Export those projects or folders again; `OUT/index.html` lists them for the person. Report the counts.
- **"N designs were still being uploaded by Fusion and were left out."**: the person saved them
  just before the export. It waits up to 60 seconds in all, then leaves them out. Report the
  count, and run the same export again when Fusion has finished uploading.
- **Not supported** ("N files can't be exported by an add-in (electronics)"):
  electronics while `--electronics` is off (or on a Fusion from before May 2026) and other
  Fusion-only types that an add-in cannot export (safely).
  They are neither failures nor skips; report the count, and tell the person they can export
  such files by hand in Fusion (File > Export) if they need them, or rerun with `--electronics`.
- **A drawing or electronics file shown as "Fusion closed" (crashed)**: Fusion closed while
  exporting it, so later runs skip it. Restart Fusion, then rerun with `--retry-drawings` (or
  `--retry-electronics`) to try it again, or tell the person to export it by hand in Fusion
  (File > Export).
- **A design that closed Fusion** (counted as failed; `OUT/index.html` says why): the next run takes it after
  everything else, because the person or a power cut may have closed Fusion. If Fusion closes on it again,
  later runs leave it out until it has a new version. Report the count; the person can export it by hand
  in Fusion, or rerun with `--retry-drawings` to try such designs again.
- **"Fusion has been stuck opening one drawing for 15 minutes."** (exit 78; the same with "one electronics file" when it was an electronics file): Fusion's own
  main thread is blocked inside a drawing open and nothing in the add-in can end that. The
  command stops cleanly: have the person save their work if they can and quit Fusion (Force Quit
  if it will not close), then rerun the same command; that drawing is recorded as "Fusion closed"
  and skipped (add `--retry-drawings` to try it again). Without `--restart-fusion`, do not quit
  or end Fusion for them. With that flag, the command
  tries to quit Fusion and carry on past the stuck file; the 50-design minimum does not apply
  to this stop. From the dialog (no command line) nothing watches: save your work, quit Fusion, and export again.
- **"Your Fusion license doesn't include X export."**: the person's Fusion license refuses
  that format (reported once per run). Not a failure; leave X out of `--formats`.
- **"Fusion wrote no X file"**: Fusion accepted the format but wrote nothing for that design.
  Report the count; it is tried again the next time the design is exported.
- **Skipped items**: other files left out with `--designs-only`, or a file Fusion would not
  hand out, with a reason. Report the count.
- **Slow export**: run `python3 scripts/autorun.py status OUT` and read
  "Time per design (last run, N designs): X s: opening ..., STEP ..., .f3d ..., and other ...".
  When the last run averaged over 60 seconds per design, status adds one hint for the
  largest step and what helps. Follow that hint.
  Report which step dominates, with counts and seconds only, never names or log text.
  Report the "Fusion paused at most X s; N times over 5 s (Not Responding)" line too,
  with counts and seconds only.
  These are averages per design for the last run. Opening is Fusion downloading and opening
  the design; large assemblies can take longer. STEP is Fusion's STEP writer working on
  complex geometry. .f3d is Fusion writing the native design archive. Other formats are
  extra exports: drop unneeded extra formats to speed up, keeping STEP unless the person
  asks otherwise. Other covers closing and remaining work. Fusion handles its events
  between steps, so a short "Not Responding" during one step is normal.
- **Slow items** (`status`: "Slow: N items took Fusion over a minute each"): Fusion took over a minute on each (a design
  locked in another team can block it for minutes). Not a failure; report the count.
- **An export from the button that Fusion's crash or closing cut off** goes on by itself at the
  next start of Fusion, after a 60 s window the person can answer with **Not now**; never while a
  job waits or runs. Your command may then find Fusion busy: wait, as below.
- **Fusion crashed or was closed mid-export**: restart Fusion and rerun the same command;
  the stale `export.lock` and `.staging` are cleared by themselves. Do not delete them by
  hand while an export may be running.
- **"Links: N designs failed with a linked design missing or not opening (see the report)"** in `status`: those designs
  link to a design that was deleted, moved, or cannot be read. The person fixes the links in
  Fusion, then reruns. **"Note: N designs with out-of-date links (exported as they are, not a failure)"** is a note, not a failure.
  `inventory.json` has `has_references` and `references_out_of_date` per design.
  **"Warning: N designs whose links to other designs could not be read; they were exported all the same"** is a warning: Fusion raised on reading
  them, and the design was exported anyway; report the count.
- **Windows paths 260 characters or more**: Explorer cannot open these, so a file that would
  get such a path is saved in one folder for all its folders, `<hub>/<project>/<last folder>~1a2b`;
  `OUT/index.html` and the manifest's `path` give its full Fusion folder. If the result still says
  that items have such a path, OUT is too long: a shorter one (such as `C:\FusionExport`) avoids it.
  OUT itself may be at most 200 characters on Windows; a longer one is refused in one line.
- **"N designs could not be moved or renamed (a file in the way or in use); the next run tries again"**:
  report the count only. Have the person close programs using those files and check for
  a file blocking the destination locally, then rerun the same export. Ask before deleting
  anything; do not overwrite a blocking file.
- **Stale .f3z after a linked design moved or was renamed**: the links in the manifest
  follow the exported files, but an existing bundle can be stale. Run
  `python3 scripts/autorun.py bundle OUT` again (no Fusion). Report counts only.
- **Two hub folders in an old OUT**: resuming a folder from version 0.2 keeps the old
  `~hash` folders and puts new items in readable folders beside them. That is expected.
- **An assembly's `.f3d` looks nearly empty** (one screw) in the person's other tool: that
  `.f3d` holds the assembly's own bodies and its links. Point them to the assembly's `.step`
  (full geometry) and to the linked designs' own `.f3d` files in the same OUT
  (`manifest.json` `references[].path` maps each link to its file). `OUT/index.html` lists
  every such assembly under "Assemblies with inserted designs" with links to those files; for
  one file per assembly, run `python3 scripts/autorun.py bundle OUT` (no Fusion) or export
  again with `--f3z`. An `.f3z` "not built" has its reason in `OUT/index.html`; report the count.
- **Warnings** (a STEP with no bodies, or fewer solids than the distinct bodies Fusion showed): the
  `.f3d` archive is still the complete copy; report the count.

For parsing progress, use `python3 scripts/autorun.py status OUT --json`. It prints one JSON object with numeric facts only; see `docs/status-json.md`. Exit codes match text status.
