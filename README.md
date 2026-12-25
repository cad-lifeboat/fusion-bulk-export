# Fusion Bulk Export

![Fusion Bulk Export: every design in your Fusion account, saved to your own disk](docs/hero.png)

Get all of your Fusion designs out, in one go.

- Saves every design in every hub, project, and folder you can access as a Fusion archive (`.f3d`) plus a `.step`, under their real names, in the same project and folder layout.
- Saves the other files too: PDFs, images, and uploaded files as they are.
- Makes a [report page](#the-report) of your designs with thumbnails: opens in any browser, offline, without Fusion.
- Resumable: run it again on the same folder and it skips what's already done.
- Everything stays on your computer. Nothing in your account is changed.

**Tested on real Fusion** (2706.1.17) on macOS and Windows 11 with real accounts, through the toolbar button and the command line: a whole account of 59 designs exported with no failures in under 3 minutes, every archive and STEP file checked; single folders, resuming, canceling, and long paths were checked too. Users have reported whole-account runs of 120, 959, and about 1,500 designs with no failures on 0.3 versions (see [Discussions](../../discussions)); we have not measured a run that large ourselves. If you hit a problem, please [open an issue](../../issues/new/choose); if it worked, [tell us how it went](../../discussions/new?category=show-and-tell).

## Quick start

You need Fusion installed and signed in, on macOS or Windows. Nothing else.

**Step 1: Download**
1. Open the [latest release](../../releases/latest).
2. Under **Assets**, click `FusionBulkExport-<version>.zip`.
3. Unzip it. You get a folder named `FusionBulkExport-<version>` with two installers, a `README.txt` and the add-in.

**Step 2: Install and switch it on (once)**
1. In the unzipped folder, double-click the installer for your computer:
   - **macOS:** `Install (macOS).command`. It is not signed, so the first time macOS (Gatekeeper) refuses to open it: right-click it, choose **Open**, then **Open** again. If there is no **Open** button, open **System Settings → Privacy & Security**, scroll down and click **Open Anyway**.
   - **Windows:** `Install (Windows).bat`. If SmartScreen warns you, click **More info**, then **Run anyway**.

   It copies the add-in into Fusion's add-ins folder and changes nothing else. You can delete the download afterward.
2. In Fusion press **Shift+S** (**Utilities → Add-Ins → Scripts and Add-Ins**). Find **FusionBulkExport** in the list: type its name in **Search**, or check **Add-ins** under **Type** on the left.
3. Check its **Run on Startup** box first, then switch **Run** on, so it is there every time Fusion starts. The window closes when you switch it on; that is normal.

If **FusionBulkExport** is not in the list, or you would rather not run the installer: move the `FusionBulkExport` folder from the download somewhere it can stay (Documents is fine), click the **+** at the top of the list and choose the add-in's folder, then check **Run on Startup** and switch **Run** on as above.

**Step 3: Export**
1. Open the **Utilities** tab and click the orange cube in the **ADD-INS** group (**Fusion Bulk Export**).
2. Check **Save to**. The first time it suggests `Documents/FusionExport`; **Browse…** picks another folder, and the dialog remembers your choice. If the folder already holds an export, the line under it says **Continues the export in this folder**.
3. Choose what to export:
   - **Everything**: every design in every hub and project you can see.
   - **Choose projects or folders**: a tree of your hubs, projects, and folders. Click a row to open it, check a box to include it. A checked folder includes everything inside it.
4. Leave **Also save other files (PDFs, uploads)** checked to save them too, or uncheck it for designs only. The choice is remembered.
5. Click **Export** and wait for the results at the end: the counts, the first failures, and the output folder, with **Open report** (`index.html`) and **Open folder**; **Close** closes it.

**Fusion can't be used while it exports.** Leave it open and signed in until the summary appears; the computer is kept awake meanwhile. **Cancel** is safe: what is finished stays finished. Run it again on the same folder to continue, to retry failures, or to pick up designs added later.

**If Fusion crashes or is closed during an export from the button, the export goes on by itself** when Fusion starts again (with **Run on Startup** checked). A small window says how far it got and goes on after 60 seconds, or at once with **Go on now**. It goes on only when the same Autodesk account is signed in. **Not now** leaves it until the next start of Fusion. It never goes on after **Cancel**, while another export or a job runs or waits, or when the output folder is gone. After three such starts in a row that saved nothing new, it waits for you and says why.

*The pictures below are illustrations drawn from made-up names, not screenshots of a real account.*

![The export dialog with the project tree (illustration)](docs/dialog.png)

![The progress dialog and, on the right, the results dialog (illustration)](docs/progress.png)

### The dialog

- The first line shows the version that is running.
- **Choose projects or folders** opens a tree. Type in the filter box to narrow the projects by name. The keyboard works too: arrow keys move and open, **Space** checks, **Enter** opens. An opened project or folder shows how many files it holds, and a project that already has files in the chosen folder is marked "N exported".
- A name too long for its row ends in "…": hover over the row to read it whole.
- A hub that cannot be read shows an error, and the other hubs stay in the tree. A chosen folder that was deleted is reported as missing; a new folder with the same name is never taken in its place.
- If a folder cannot be listed, the tree says so with a **Retry** button.
- The button is always there, also after an export from the command line. Only one export runs at a time.
- **Also save a STEP file for each design** is checked by default (remembered). Keep it: a STEP opens in almost any CAD program, while the `.f3d` opens only in Fusion. It costs time: in our tests a design took about twice as long with its STEP as without. Unchecked, each design is saved as `.f3d` only, and the dialog says so ("Without STEP you get only .f3d files, which open only in Fusion."). Exporting into the same folder later with it checked adds the missing STEP files.
- **Tool libraries** is checked by default (remembered), with the note "Your CAM tool libraries, one .json file each." Your own CAM tool libraries (Manufacture > Tool Library: Local, cloud, and hub ones; not Autodesk's sample libraries) are saved first, before any design, as one `.json` file each. See "Tool libraries" under [What you get](#what-you-get).
- **Also build .f3z for assemblies** is off by default (remembered), with the note "A single file with its inserted designs, beside the .f3d." Checked, each assembly also gets an `.f3z` beside its `.f3d`, built from the exported files. See "Assemblies as one file" under [What you get](#what-you-get).
- **Older versions of a design** says what happens to a design's older versions once its newest is saved: **Move to the Older versions folder** (the default), **Keep beside the newest** or **Delete** (remembered). A note under it explains the other two choices: "Older versions stay beside the newest." or "Older versions are deleted once the newest is saved." See "Older versions" under [What you get](#what-you-get) for exactly which files.
- **Newest designs first** is off by default (remembered). Checked, the export first lists everything you chose, then exports the designs changed most recently first, whatever their folder, project, or hub, and the other files after all designs. Use it when you may lose access before everything is saved. Listing a large account takes minutes, and no design is saved until it is done; **Cancel** works while it lists. Designs whose date cannot be read come after the dated ones. An assembly's linked designs keep their own place in the order, so an assembly can be saved before the designs it uses. Run it again to carry on in the same order.
- The dialog reads top to bottom: **Save to**, the STEP box, the other-files box, the tool-libraries box and its note, the .f3z box and its note, the older-versions choice, the newest-first box, the earlier-versions choice, the **Export** choice, then the tree, so every control is in view when it opens; the tree scrolls inside itself.
- On Windows the output folder's own path can be at most 200 characters (the files below it may be longer). A longer one is refused, with the reason under **Save to**; choose a shorter folder such as `C:\FusionExport`.
- While it exports, the progress text says which design (or "file N" for another file) it is on, before Fusion starts on it: if Fusion stalls, you can see on which item.
- If the run gets into trouble (5 designs failing in a row, a full disk, the output folder gone), it pauses, shows the reason and the last error, and asks "Try again now?": **OK** carries on, **Cancel** stops. Everything exported so far is kept either way.
- The results at the end, in a dialog with **Open report** and **Open folder** and one **Close** button: a headline (Finished, Canceled, or Stopped with the reason), the counts (rows that are zero are left out), up to three failures by name with "and N more in the report", "Run again to retry N failed items" when something failed, notes (files Fusion's export does not support, slow items, low disk space, long Windows paths), and the output folder, which can be selected. If a button gets no answer from Fusion within 2 seconds, the page shows the path with **Copy**. If Fusion cannot open the dialog at all, the same summary comes in a message with **OK** (with the paths of the folder and of `index.html`), and `results-fallback.log` beside the add-in says why.

### Big account? Go one project at a time

If you have hundreds or thousands of designs, start small:

1. Pick **Choose projects or folders** and check **one** project or folder.
2. Export it and look at the result: open `index.html` in the output folder, open a couple of the `.f3d` files in Fusion and check the counts in the summary.
3. Then do the next project, or the rest, into **the same output folder**. Finished designs are checked and skipped, so nothing is done twice.

What to expect: the export starts right away and works folder by folder: it lists a folder, exports what it finds, then moves on, so the first files appear within seconds. The progress dialog shows the project, folder, and design it is on, how long it has been running, the average time per design, and how many failed. So far a design has taken between 3 and 9 seconds depending on the account, so 1,000 designs is roughly one to two and a half hours. **Your time will vary**: large assemblies, many bodies, and heavy history take much longer than simple parts, and listing a large project is slow in Fusion itself, so treat these numbers as a rough guide and time your first project. Then run `python3 scripts/autorun.py status OUT` (replace OUT with your export folder) and read "Time per design (last run, N designs)" for the average seconds spent on each step. See **Slow export** below to interpret it.

Long runs can make Fusion use more and more memory. The export watches Fusion's own memory, not how full the computer is: only when Fusion itself holds at least 2 GB and over 70% of the computer's memory, or has grown by over 4 GB while the computer is short of memory, and that lasts (at least 5 items and 30 seconds, never before the 25th), does it stop itself and say "Stopped: Fusion is using a lot of memory": close Fusion, open it again, and run the export on the same folder, and it carries on where it stopped. The command line can do that by itself with `autorun.py export OUT --restart-fusion`, which closes and reopens Fusion when nothing else is open in it. When other programs use up the memory instead, the export goes on, and if the computer stays critically short of memory for a while (macOS's "critical" memory pressure, not its everyday "warning"; on Windows, little commit and physical memory left), the report notes that closing other programs may speed it up.

To switch this memory stop off, set `FUSION_BULK_EXPORT_MEMORY_GUARD=off` in the environment of `autorun.py` (or of Fusion), or add `"memory_guard": false` to the add-in's `settings.json` (`~/Library/Application Support/FusionBulkExport/` on macOS, `%APPDATA%\FusionBulkExport\` on Windows).

**Let your AI do it.** If you use an AI agent that can run commands on your computer, paste this into it:

```text
Back up my Autodesk Fusion designs to this computer with Fusion Bulk Export
(https://github.com/cad-lifeboat/fusion-bulk-export). Download the repository and follow its AGENTS.md.
- Start with an inventory and tell me only the counts (hubs, projects, designs).
- If I have hundreds of designs or more, go one project at a time into the same output folder,
  and check each one before the next.
- Never print or repeat my project or design names, never upload, change, or delete anything in my
  Fusion account, and ask me before deleting anything on disk.
- Tell me when you need me to sign in or click something in Fusion.
```

It only needs you for signing in and, the first time, switching the add-in on in Fusion.

## What you get

```
FusionExport/
  My Hub/Robot Arm/Brackets/Base plate v3.f3d     the full design: history, sketches, everything
  My Hub/Robot Arm/Brackets/Base plate v3.step    geometry for any other CAD program
  My Hub/Robot Arm/Brackets/Base plate v3.png     the design's thumbnail
  My Hub/Robot Arm/Arm assembly v7.f3d            an assembly: its own bodies and its links to the linked designs
  My Hub/Robot Arm/Brackets/Datasheet.pdf         another file, under its own name
  Older versions/My Hub/Robot Arm/Brackets/Base plate v2.f3d   an older version, moved here once v3 was saved
  Tool libraries/Local/Mills.json                 a CAM tool library, ready to import into Fusion again
  Tool libraries/Local/Shop/Lathe.json            one in a library folder, under the same folder
  Older versions/Tool libraries/Local/Mills (2026-11-20).json   a tool library's previous copy, once it changed
  index.html                                      the report: browse your designs and their thumbnails
  index.csv                                       the same as a table
  Drawings to save by hand.html                   drawings and electronics not saved by the export, to save yourself
  Saved by hand/                                  where you save them
  manifest.json                                   every item, its status, and checksums
  export.log
  export.lock                                     only while an export runs into this folder
```

### The report

![The report, index.html, listing designs with their thumbnails (illustration)](docs/report.png)

Open `index.html` in the export folder to browse your designs in any browser, without Fusion and offline: each is listed with its status, project, hub, folder, and links to its files, with its thumbnail beside its name (when Fusion had one ready). Failures come first, then the other designs by status, hub, project, folder, and name; other files, tool libraries, and the rest have their own sections when there are any. Click **Pictures** above the list to see your designs as a grid of large thumbnails instead, grouped by hub, project, and folder, each with its file links; the page remembers your choice. Every export and `autorun.py bundle` writes it again; it holds your names, so [keep it private](#keep-it-private).

### The files

- **`.f3d`** opens in Fusion with **Upload** or **File → Open → Open from my computer**.
- **Tool libraries:** each of your own CAM tool libraries (Manufacture > Tool Library) is saved once per export, at its start, before any design (they take a second or two, so a long export that stops still has them), as `Tool libraries/<location>/<folders>/<library>.json`: the location is `Local`, `Cloud`, `Hub`, or `External`, then the library's folders. The file holds the library exactly as Fusion hands it to add-ins (its `toJson()`: the tools under `"data"`). It is the same format as Fusion's own **Export** as `.json` (that file differs only in small details: an empty `"tool-block"` entry on each tool and the last digits of a few numbers), and Fusion reads it back with every tool. Autodesk's own sample libraries (Fusion's built-in ones, the online samples, and the network location, which shows the same samples) are left out. An empty library is saved too. To use one again: in Fusion open **Manufacture > Tool Library**, right-click a library folder (such as **Local**) > **Import**, and pick the `.json` file. Sample libraries are also skipped when a location uses Autodesk's built-in sample URL scheme. The export only reads the libraries; nothing in Fusion is changed.
  - On the next export a library whose contents did not change is "already up to date" and not written again. A changed one replaces its file, and its previous copy is handled by **Older versions of a design**: moved to `Older versions/Tool libraries/...` with its export date in its name (`Mills (2026-11-20).json`; " (2)" if that name is taken), kept beside the new one under that dated name (**Keep**), or deleted (**Delete**). Only a copy that still matches its record is moved or deleted; a file you changed yourself is never written over or moved: the new copy then gets a name of its own (`Mills~1a2b.json`). A library you deleted in Fusion keeps its file in the export.
  - If this Fusion cannot hand out its tool libraries (an older Fusion without the CAM API), the designs are exported all the same and the summary says "Tool libraries were not exported." with the reason. A library Fusion will not read is listed as failed in the report, with the reason; the others are saved.
  - `manifest.json` lists them under `tool_libraries`: location, the URL's scheme only (the URL itself is not kept, including in error messages), folder, name, path, tool count, bytes, SHA-256, export date, status, and error, and in `older` what happened to its previous copies. The summary says "Exported 3 tool libraries (412 tools).", `index.html` has a **Tool libraries** section, `index.csv` a `tool_library` row for each (with `location` and `tools` columns), and `status` and `check` count them.
- **`.step`** holds the design's solid bodies, without history: the hidden ones too when Fusion allows it (the add-in asks Fusion's STEP export to include hidden bodies and components; it never shows or hides anything in the design), otherwise only the visible ones. Almost any CAD program opens it, while the `.f3d` opens only in Fusion, and for an assembly the `.step` is the file that holds the geometry of all its linked parts. It is on by default; keep it unless you only ever need Fusion. Without it (the dialog's STEP box unchecked, or `--no-step`) each design is saved as `.f3d` only: the report shows "STEP not requested" on those rows and the summary says "STEP files were not requested for this export." Exporting into the same folder with STEP on again exports those designs to add their STEP files; exporting with it off into a folder that has them changes and deletes nothing.
- If Fusion cannot write a design's STEP, its `.f3d` is still saved, with the warning "Saved, but Fusion could not write its STEP file" (counted under warnings); the next export into the folder tries the STEP again.
- **Names are the real ones**, in any language. Only characters Windows or macOS cannot store are replaced, and a name is cut at 100 characters (64 on Windows). A short `~1a2b` suffix is added when two items in one folder would get the same name, and to a folder that stands for several (next point). There is no limit on how deep the folders go.
- **Long paths on Windows:** Explorer and many programs cannot open, copy, or unzip a file whose full path is 260 characters or more. A file that would get such a path is saved in one folder instead of many, `<hub>/<project>/<last folder>~1a2b`, with shorter names if needed. `index.html`, `index.csv`, and `manifest.json` still give its full Fusion folder and name. Files saved with a longer path by an earlier version are moved on the next export. Only in a very long output folder can a path still be too long; the summary and `index.html` then say how many, and a short one such as `C:\FusionExport` avoids it. The output folder itself may be at most 200 characters on Windows; a longer one is refused (in the dialog and on the command line) with that reason.
- Exported files carry the design's modified date, so sorting by date means something.
- **Other files** (PDFs, images, uploaded STEP files, and so on) are saved as they are, under their own names. A newer version of such a file replaces the older one.
- **Drawings** are saved as `<drawing> v<N>.dxf`, `.dwg` and `.pdf` (and its picture as `.png`) beside where the drawing sits in your folders, after the designs and other files of each export. The DXF keeps Fusion's drawing layers (such as Visible, BORDER, and TITLEBLOCK). The dialog's **Drawings (DXF, DWG, and PDF)** box is unchecked by default (remembered once you check it); `--drawings` and `--drawing-formats dxf,pdf` on the command line. Fusion may show an Autodesk error report after a drawing; your files are complete; you can close it. Drawings left out are listed as skipped ("Drawing export is switched off"), not as failures. Fusion can take minutes to open a drawing: the progress text says so, and the export waits until the drawing is fully open before saving it. If Fusion closes while it works on a drawing, the next export skips that drawing ("Fusion closed" in the report) instead of trying it again; check **Retry drawings that closed Fusion** (shown only then) or pass `--retry-drawings` to try it once more. If Fusion stops responding while exporting a drawing, save your work if you can, quit Fusion (Force Quit if it will not close) and export again; that drawing is skipped next time. On the command line, `autorun.py` notices when Fusion has been stuck opening one drawing for 15 minutes: it says so and stops with exit status 78. A Fusion too old for DXF or DWG export still saves the PDF. `index.html` lists drawings in their own **Drawings** table and as pictures in the Pictures view.
- **More formats for each design** (off by default): IGES (`.igs`), SAT, SMT, STL, 3MF, OBJ, and USD (`.usdz`), each saved beside the design's `.f3d` and STEP under the same name. Pick them in the dialog's **Also save designs as** drop-down (remembered), with `--formats iges,stl` on the command line or `"design_formats": ["iges", "stl"]` in a job. Choosing one later adds just that file to designs already exported. STL is binary, one file per design, at medium refinement; an OBJ comes with its `.mtl` material file. A format Fusion would not write is named in the report with the reason, and the design's other files stand; it is tried again whenever the design is exported again (a newer version), not on every run. **Which formats your Fusion writes depends on its license:** on Fusion for personal use, SMT, STL, 3MF, and OBJ are written; IGES and SAT are refused ("Your Fusion license doesn't include IGES export."), and USD was not written in our tests (the report says "Fusion wrote no USD file" for each design).
- **A details page for each design** (off by default): `<name> v<N>.details.html`, a page any browser opens without a network, and the same as `.details.json` for programs. They list the design's parameters with their expressions, its timeline, its components with part number, material, and how often each is used, the size and mass of its bodies, its joints, and the designs inserted into it. They are a record to read, not a copy to rebuild the design from: that is the `.f3d`. Check **Details page (parameters, parts)** in the dialog's **Also save designs as** drop-down (remembered), or use `--details` on the command line or `"details": true` in a job. Switching it on later opens each design again to add them. Reading stops after 15 seconds per design; anything missing is named on the page under **Left out**.
- **Drawings and electronics to save by hand:** whatever the export has not saved itself (left out, failed, or one Fusion closed on) is listed in `Drawings to save by hand.html` in the export folder: hub, project, folder, version, date, a link that opens it in your browser when Fusion hands one out, and the folder and file name to save it under. Open it in Fusion, choose File > Export, and save it under `Saved by hand` as named there, such as `Sheet v3.pdf` (PDF, DWG, or DXF for a drawing; a board, schematic, or library has ` board`, ` schematic`, or ` library` after its name). The next export marks what it finds, says "31 of 200 drawings saved by hand", and marks one "changed since" when there is a newer version. It only looks at the file names; those files are never opened, changed, moved, or deleted. The page works without a network and holds your names, so keep it private.
- **Electronics** (boards, schematics, and libraries) are saved only when you check the dialog's **Electronics (EAGLE, PDF, and STEP)** box (unchecked by default, remembered once you check it) or pass `--electronics` (`"electronics": true` in a job). A board is saved as `<name> v<N>.brd` (EAGLE), `<name> v<N> board.pdf` and `<name> v<N>.step` (the 3D board); a schematic as `<name> v<N>.sch` (EAGLE) and `<name> v<N> schematic.pdf`; a library as `<name> v<N>.lbr` (EAGLE). A design's board and schematic share a name, and these endings keep their files apart. They come after the designs and drawings, each opened alone in a Fusion tab, saved only from Fusion's own export, and closed again without saving; Fusion gets a few seconds to settle between files. A project (`.fprj`) only holds its schematic and board, which are separate files saved on their own, so nothing is written for it and the report says so. If a PDF or STEP cannot be written, the report names it and the EAGLE file stands; the EAGLE file itself failing marks the file as failed, and the run goes on. If Fusion closes while it works on one, the next export skips it ("Fusion closed" in the report); check **Retry electronics that closed Fusion** (shown only then) or pass `--retry-electronics`. **Fusion's electronics API is a preview and needs Fusion from May 2026 or later**; on an older Fusion each file is listed as "Electronics files need Fusion from May 2026 or later." and counted as **can't be exported by an add-in**, apart from failures and skips. With the box unchecked they are listed as "Electronics file not exported: turn on the Electronics option to export it." and counted the same way. Tested on macOS with Fusion 2707. `index.html` lists them in their own **Electronics** table.
- Only each design's current version is exported, unless you ask for earlier ones (see "Earlier versions in your account"). A newer version of a design gets its own files (`v4`), and by default the files of the version exported before (`v3`) are then moved into the **Older versions** folder. Nothing the export saved is ever deleted unless you pick **Delete**.
- **Earlier versions in your account** (off by default): Fusion keeps the earlier versions of a design. The dialog's **Earlier versions in your account** drop-down (remembered), `--cloud-versions` with a number or `all` on the command line, or `"cloud_versions"` in a job (a number, or `"all"`) exports them too: the N newest before the current one, or all. They come last, once every design has its current version, newest first, and go into `Older versions` under the same folder path (`Older versions/My Hub/Robot Arm/Brackets/Base plate v2.f3d`), as `.f3d` and, when STEP is on, `.step`. Each one is opened in Fusion like a design of its own, so many versions take many times longer. One that Fusion cannot open is listed as failed, and the rest goes on. **Older versions of a design** (below) never moves or deletes them. With this on, **Delete** there moves the files instead, so that no saved version is deleted before its copy from your account is there.
- **Older versions:** once a design's newest version is saved and checked, the files this export wrote for its older versions (their `.f3d`, `.step`, `.png`, and any experimental copy) are handled as the dialog's **Older versions of a design** says (remembered; `--older-versions move|keep|delete` on the command line; `"older_versions"` in a job):
  - **Move to the Older versions folder** (the default): they are moved, not copied, into `Older versions` at the top of the export folder, under the same folder path (`Older versions/My Hub/Robot Arm/Brackets/Base plate v2.f3d`). If a file of that name is already there, the moved one gets " (2)", " (3)"… before its extension; nothing there is ever replaced. Later exports never look inside that folder: nothing in it is exported, checked, listed as a design or moved again.
  - **Keep beside the newest**: they stay where they are (`v4` beside `v3`).
  - **Delete**: they are deleted from the folder, which cannot be undone.
  - Saved older `.f3z` copies follow these same rules. A move interrupted partway through finishes moving on the next run, even if you select Delete.

  Move and Delete also tidy a folder that already holds older versions: run once over the same projects; designs already up to date are not exported again. What is moved or deleted: only files `manifest.json` records for an older version of the same design, and only when the newest version is complete with no STEP failure (if Fusion could not write the new STEP, the old version stays). What never is: a file the manifest does not list (your own files, even ones named like an export), another design's files, anything outside the export folder, anything already in `Older versions`, a file changed since it was exported (size and checksum must still match; that version stays where it is and the report says "kept: changed since it was exported"), and anything in your Fusion account. The older versions stay in `manifest.json`: moved ones as `"status": "moved"` with the date and, in `moved_files`, where each file went (`moved_to`); deleted ones as `"status": "removed"` with the date and `removed_files`. The summary says "Moved N older versions (M files) to Older versions." or "Deleted N older versions (M files).", `index.html` lists them under a collapsed **Older versions moved to the Older versions folder** or **Deleted older versions**, `index.csv` has a `moved` or `removed` row for each, `status` counts them, and `check` counts them without calling them problems. A file that cannot be moved or deleted (in use, say) stays recorded where it was, the report says why, and the next export tries again. Links between designs (`references[].path`) always point at the linked design's newest exported `.f3d`, never at a moved or deleted one.
- **Linked designs (assemblies):** an assembly's `.f3d` is the assembly exactly as it is in Fusion: it holds its own bodies and its links to the designs it uses, not their geometry. Each linked design is exported as its own `.f3d` in the same export, so nothing is lost, and the assembly's `.step` holds the full geometry, linked parts included. `manifest.json` maps every link to its exported file: each design's `references` lists the linked designs, each with the `path` of its exported `.f3d` in this folder (or `null` when it is not exported here), and each file has a `role` (`archive`, `step`; the thumbnail `thumbnail`). Re-linking after import is manual. Fusion's API cannot write a `.f3z`; the option below builds an .f3z-style bundle beside each assembly from the exported files. Every export says how many such assemblies the folder holds: "3 assemblies use designs inserted from other designs. Their .f3d holds only links to them; the full geometry is in their .step, and every inserted design is in this folder too. To build an .f3z beside each, run the export again with "Also build .f3z for assemblies" checked, or: python3 scripts/autorun.py bundle <folder>." (in the summary, `status` and, as a note, `check`). `index.html` lists them under **Assemblies with inserted designs**, each with links to its folder and files and to every inserted design's own `.f3d` (or "not in this export"); `index.csv` has their paths in the `inserted_designs` column, and `export.log` one line per assembly.
- **Assemblies as one file (.f3z), optional:** check **Also build .f3z for assemblies** (off by default, remembered; the note under it says "A single file with its inserted designs, beside the .f3d."), pass `--f3z` to `export`, or run `python3 scripts/autorun.py bundle <folder>` on a folder already exported (no Fusion needed). At the end of the export, each assembly gets `<assembly> v<N>.f3z` beside its `.f3d`: an .f3z-style bundle built from the exported `.f3d` files. It holds the assembly's `.f3d` and the `.f3d` of every design inserted into it (and theirs, for nested assemblies; a design inserted twice is in it once), each copied byte for byte, plus `Manifest.json` (which one is the assembly) and `DesignDescription.json` (the links between them, with each design's cloud ids), laid out as Fusion's own `.f3z`. The `.f3d` files Fusion wrote are never changed, moved or replaced. It is not the same file as Fusion's own File > Export `.f3z`, which re-saves each design inside it and may differ; the links' neutronRole is included only when the Python that builds it can read the compression Fusion uses inside the `.f3d` (Python 3.14 or newer, so the `bundle` command on such a Python, not the add-in inside Fusion; a later `bundle` on such a Python adds them). An inserted design is matched by its cloud id and the version the assembly uses (recorded from this version on; for an older folder, the newest exported, unless the assembly's links are out of date). When something is missing (an inserted design not in the export, a `.f3d` changed since it was exported, another file with the `.f3z`'s name) no `.f3z` is built and the report says why. `manifest.json` records each `.f3z` on its assembly's entry as `f3z` (role `f3z_bundle`, path, size, SHA-256, members) or `f3z_not_built` (the reason); it is built again when one of its designs changes, and the previous one follows **Older versions of a design** (moved to `Older versions` as `<assembly> v<N> (<date>).f3z`, kept beside under that name, or replaced; one changed since it was built is never written over), listed in `f3z_older`. The summary says "Built N .f3z files beside them." and "M could not be built; the report says why."; `index.html` links each `.f3z` (F3Z) beside its assembly under **Assemblies with inserted designs**, `index.csv` has its path (or why not) in the new `f3z` column, and `check` checks each one (size, SHA-256, every member readable).
- **Files or folders Fusion cannot read:** when Fusion cannot read one file or folder in a listing, only that one is left out; everything else is exported. The summary, `index.html`, `status`, and `check` say how many were left out and that the export is not complete. What was saved of them before stays as it is, and the next export tries them again. If you then export another project into the same folder, they stay listed as "From an earlier export" until a later export has looked at that place again.
- **Broken or out-of-date links:** if a design with links fails, the reason reads "A linked design is missing or cannot be opened (N links)", with Fusion's own message beside it in `index.html` and `index.csv`; open it in Fusion and fix its links. A design whose links point to older versions of other designs is exported as it is, with a note (not a failure), counted in the summary, `index.html` and `status`. `inventory.json` marks designs with links (`has_references`, `references_out_of_date`), so you can fix them first. If Fusion cannot read a design's links at all, the design is still exported, with the warning "Links to other designs could not be read; the design itself was exported".
- Names that collide after cleaning, Unicode normalization, or case folding get stable suffixes independent of listing order; recorded export names are kept. Leading dots become underscores so files stay visible. Windows path limits count UTF-16 units.
- If you rename or move a design or folder in Fusion, files already exported stay where they are; new exports use the new names.
- **Export folders from version 0.2 or older** keep their short names with a `~hash`: what is already there is not exported again or renamed, and new items go in readable folders beside them, so such a folder holds both layouts. `index.html` says so: "Older exports keep their old folder names; new items go in readable folders".
- **Slow export:** run `python3 scripts/autorun.py status OUT` (replace OUT with your export folder). Its "Time per design (last run, N designs): X s: opening ..., STEP ..., .f3d ..., and other ..." line shows average seconds per design for the last run. Use it to see which step dominates; share only counts and seconds, never names or log text. Opening means Fusion downloading and opening a design, which can take longer for large assemblies. STEP means Fusion's STEP writer working on complex geometry. .f3d means writing the native design archive. Other formats are extra exports: drop unneeded extra formats to speed up, keeping STEP for full assembly geometry. Other covers closing and remaining work. Fusion handles its events between steps, so a short "Not Responding" during one step is normal.
- **Slow items:** an item Fusion takes more than a minute on (a design locked in another team, a large assembly) is listed under "Slow items" in `index.html`, with `slow_seconds` in `index.csv`. The appended CSV columns `export_seconds` and `slowest_step` give each design's recorded total seconds and the key of its longest step from `step_seconds` (for example, `open` or `step`). Ties use alphabetical order. These cells are empty when the manifest has no timing data, as for faster designs and older exports, and for other item types. Text starting with `=`, `+`, `-`, or `@` is prefixed with an apostrophe so spreadsheets treat it as text. A design whose failed attempt took more than two minutes is not tried a second time in that run (the next run tries again).
- `manifest.json.recovery` is a copy of the last good `manifest.json`. If `manifest.json` is ever damaged, the next run keeps the damaged file as `manifest.json.damaged-…` and carries on from the copy and `manifest.journal`.
- While an export runs, the folder also holds `manifest.journal` (a quick record of each finished item), a `.staging` folder (Fusion writes there first) and `export.lock` (one export at a time per folder). All are tidied up when the run ends. A second export into the same folder, from another Fusion or the command line, is refused with "Another export is using this folder".

The counts, in the summary, in `index.html` and from `autorun.py status`:
- **exported now**: designs written in this run;
- **already up to date**: designs exported before and checked, so left alone;
- **other files saved**: PDFs and uploads saved in this run;
- **other files already up to date**: other files saved before and checked;
- **skipped**: not saved, with the reason (other files when you chose designs only, or a file Fusion would not hand out);
- **can't be exported by an add-in (electronics)**: file types an add-in cannot export (electronics while the Electronics box is unchecked, or on a Fusion from before May 2026); not failures, and not something you left out (status `unsupported` in `index.csv`);
- **failed**: tried and did not work; designs get up to two attempts per run and are tried again next time.

A design whose STEP has no bodies, or fewer solids than expected (every distinct solid body of the design when hidden bodies were included, else the distinct visible ones), is exported with a **warning**. Other differences in the count (a STEP may write a part used twice once or twice) are only recorded. The `.f3d` is still the complete copy; the warning is in the summary and in the report.

- **Hidden bodies:** when your Fusion cannot include hidden bodies in a STEP, a design with some is exported with the warning "Its STEP leaves out 3 hidden bodies; they are in the .f3d." (or "All its 3 bodies are hidden, so its STEP is empty; they are in the .f3d."), and the summary, `index.html` and `status` add one note saying how many designs that applies to. Show the bodies in Fusion and export the STEP by hand if you need them in it.
- **No solid bodies:** a design with only sketches, surfaces, or meshes has no solid bodies to write to STEP. That is not a problem and not a warning: its row in the report has the note "No solid bodies (sketches only): its STEP is empty." (or "No solid bodies (surfaces only): its STEP has no solids." or "No solid bodies (meshes only): its STEP has no solids."), and it is not counted under warnings. Folders exported by earlier versions read the same way.

<a id="keep-it-private"></a>`manifest.json`, `index.html`, `index.csv`, `Drawings to save by hand.html`, and the logs contain your project and design names. Keep them private, and don't attach them to issues.

## If something goes wrong

- **A design shows as failed:** run the export again on the same folder. Failed designs are retried, and finished ones are checked and skipped. `index.html` lists failures first, with the reason and what to do.
- **"Open in Fusion with unsaved changes":** save or close that design, then run again. A design you have open without changes is exported as it is and left open.
- **"A linked design is missing or cannot be opened":** open the design in Fusion, fix or remove the broken link, then run again.
- **"Another export is using this folder":** another Fusion or a command-line job is exporting into it. Wait for it to finish, or choose another folder.
- **Many designs fail in a row, or the disk is full:** the export stops itself after 5 designs fail one after another (offline or signed out, usually) or when the disk is full or the output folder is gone. From the button it pauses and asks "Try again now?": **OK** carries on, **Cancel** stops. Fix the cause, then run again: it carries on where it stopped. It also warns when less than 1 GB is free.
- **Cancel:** finished designs are kept, so run again to continue.
- **Fusion crashed or was closed mid-export:** an export from the button goes on by itself when Fusion starts again (see above); otherwise run it again on the same folder. The lock and the half-written files the stopped run left behind are cleared by themselves. The design it was working on is tried again after everything else. If Fusion closes on it again, later runs leave it out, count it as failed, and say why in `index.html`, until it has a new version or you check **Retry designs and drawings that closed Fusion** (`--retry-drawings`).
- **Something unexpected:** the dialog says so and saves the details to `errors.log` in the add-in's folder, ready to copy. The details hold no paths or project and design names, so they are safe to paste into an issue; read them once before posting all the same.
- Still stuck? [Open an issue](../../issues/new/choose) with the counts and error messages, with any design names replaced by `X`.
- **Tell us how it went.** If it worked, or mostly worked, [post your numbers](../../discussions/new?category=show-and-tell) (Fusion version, how many designs, how long). Ideas and questions go in [Discussions](../../discussions); issues are for things that are broken.

## Questions

**Is there a Linux version?** It is not needed: this is an add-in that runs inside Fusion, and Fusion itself runs only on Windows and macOS. If you run Fusion on Linux through Wine, the Windows installer may work, but it has not been tested; please tell us in [Discussions](../../discussions) if you try.

**Why is my assembly's .f3d almost empty?** An assembly's `.f3d` holds its own bodies and the links to its parts, not the parts themselves, so another program sees just the assembly's own bodies (sometimes a single screw). Each linked design is exported as its own `.f3d` in the same export, and the assembly's `.step` contains the full geometry, linked parts included. `manifest.json` maps every link to its exported file (`references`, each with its `path`). The summary at the end of every export counts these assemblies, and `index.html` lists them under **Assemblies with inserted designs**, each with links to the `.f3d` of every design inserted into it. Fusion gives add-ins no way to write a bundled archive (`.f3z`), so the export can build one itself: check **Also build .f3z for assemblies** (or run `python3 scripts/autorun.py bundle <folder>`) for an .f3z-style bundle beside each assembly, made from the exported `.f3d` files without changing them (see "Assemblies as one file" above).

**Which way is up?** A Fusion design is Z-up or Y-up, depending on a preference set when it was made, and its `.f3d` and `.step` keep its own coordinates. Each design's entry in `manifest.json` says which (`up_axis`: `"z"`, `"y"`, or `null` when unknown), `index.csv` has an `up_axis` column, and `index.html` marks Y-up designs "Y up".

**Why not just export by hand?** For a few designs, File → Export in Fusion is fine. This is for when you have dozens or thousands: it keeps your project and folder layout, saves STEP files too, and can stop and pick up where it left off.

## How resuming works

Running again on the same folder skips a finished item only if its files are still there
unchanged: same size and modified time, or, if the time differs, the same checksum. Missing
or changed files are made again. A failed design gets up to two tries per run; a stop condition or an attempt taking over two minutes prevents an immediate retry. Each finished item
is recorded straight away in `manifest.journal`, and `manifest.json` is rewritten every 50
items or 30 seconds and at the end, so stopping or a crash loses at most the item in
progress. Only one export at a time can use a folder (`export.lock`).

## Checking an export

`python3 scripts/autorun.py check <folder>` checks every exported item again, without Fusion:
- every file is still there, with the checksum it had when it was exported (the tool libraries' `.json` files too: size and SHA-256; a missing one is a problem);
- the `.f3d` is a readable archive with Fusion's design data, every part of it readable;
- the `.step` has a valid start and end;
- the STEP is not missing bodies: it is not empty, and holds at least as many solids as the
  distinct solid bodies expected (all of them when hidden bodies were included, else the
  visible ones).

It prints counts only. A STEP missing bodies is printed as a NOTE, not a failure: Fusion's
STEP translator occasionally drops a body, and the `.f3d` is the complete copy. Hidden bodies a
STEP left out because Fusion could not include them are a NOTE too (`hidden_left_out`), and a
design with no solid bodies at all is not flagged (`no_solid_bodies`). Other
differences in the count are only counted (`solids_noted`). `--names` shows design names.
`python3 scripts/verify-export.py <folder>` is the same command: both run the same code and
print the same problems and exit status for the same folder (each takes `--strict`, which
treats a STEP missing bodies as a failure, though never hidden bodies Fusion could not
include, and `--names`). They also look at the drawing files, the electronics files (an EAGLE `.brd`, `.sch` or `.lbr` must be whole XML with an `eagle` root; a STEP and a PDF are checked as usual) and the extra design formats. On
Python before 3.14, archive parts compressed with Zstandard are counted as not CRC-checked.

## Command line (for AI agents and scripts)

You don't need this for a big account: the button streams and shows its progress. The
command line is for AI agents and scripts that run the export without clicks. It needs a
download of this repository and Python 3.9 or newer (`python3` on macOS, `py` on Windows).

```sh
python3 scripts/autorun.py inventory ~/FusionExport                     # counts only; opens nothing
python3 scripts/autorun.py export ~/FusionExport --project PROJECT_ID    # one project
python3 scripts/autorun.py export ~/FusionExport --folder PROJECT_ID:Parts/Brackets    # one folder, by names
python3 scripts/autorun.py export ~/FusionExport --folder PROJECT_ID:id=FOLDER_ID      # one folder, by id
python3 scripts/autorun.py export ~/FusionExport                         # everything; rerun to resume
python3 scripts/autorun.py export ~/FusionExport --tool-libraries-only   # only the CAM tool libraries (quick)
python3 scripts/autorun.py export ~/FusionExport --f3z                   # also an .f3z beside each assembly
python3 scripts/autorun.py export ~/FusionExport --recent-first          # the most recently changed designs first
python3 scripts/autorun.py bundle ~/FusionExport                         # build those .f3z for a folder already exported, no Fusion
python3 scripts/autorun.py status ~/FusionExport                         # how far it got, counts only
python3 scripts/autorun.py check ~/FusionExport                          # check every exported file
python3 scripts/autorun.py stop ~/FusionExport                           # pause between export steps
```

- Project ids, and each file's folder ids, are in `inventory.json`. A folder id also works for a folder whose name contains `/`.
- `--designs-only` leaves the other files out. `--no-step` saves each design as `.f3d` only, without its STEP (by default both). `--older-versions move|keep|delete` says what happens to the files the export wrote for each design's older versions once its newest is saved, as the dialog's choice: `move` (the default) into the `Older versions` folder, `keep` beside the newest, `delete` (cannot be undone). `--cloud-versions N` (or `all`) also exports the N newest earlier versions of each design from your account, after everything else (off by default; they count toward `--limit`). `--limit N` stops after exporting N designs in this run, for a small trial: designs already up to date, versions exported again (such as one whose STEP Fusion refuses), and other files do not count, and the other files in every folder visited up to then (the rest of the folder where the Nth design was exported included) are still saved. `--recent-first` lists everything first, then exports the designs changed most recently first, and the other files after all designs (the job key `"recent_first": true`); with `--limit N` it exports the N most recently changed designs not yet exported, and leaves the other files for the next run. `--no-tool-libraries` leaves the CAM tool libraries out (by default they are saved first); `--tool-libraries-only` saves only them, no designs, or other files (it cannot be combined with `--project`, `--folder`, `--limit`, `--designs-only`, `--f3z`, `--recent-first`, or `--cloud-versions`). In a job the key is `"tool_libraries"`: `true` (the default), `false`, or `"only"`. `--f3z` also builds an .f3z beside each assembly's `.f3d` at the end (the job key `"f3z_bundles": true`); `bundle OUT [--older-versions move|keep|delete]` does that for a folder already exported, without Fusion, and writes `index.html` again (counts only on screen; it refuses while an export uses the folder). `--drawings` also exports drawings (off by default); `--drawing-formats dxf,pdf` chooses formats. `--electronics` also exports boards, schematics, and libraries (off by default); `--retry-drawings` and `--retry-electronics` try again the ones that closed Fusion (`--retry-drawings` also designs).
- `status` prints counts only: the last result, the manifest including items still only in `manifest.journal`, warnings, link problems, out-of-date links, and how many assemblies use designs inserted from other designs.
- Relative output paths use the current folder; a leading `~` expands to home. OUT cannot be an existing file. From another current folder, invoke the absolute path to `scripts/autorun.py` with `python3` (or `py` on Windows).
- The output folder can be anywhere. On Windows its own path can be at most 200 characters (the files below it may be longer); a longer one is refused in one line.
- If Fusion is closed, the command opens it. The add-in must be switched on in Fusion once (Step 2 above); until it is, the command says what to click and keeps waiting.
- The command installs the add-in from its own checkout only when none is installed or the installed one is older (by version). It never downgrades, keeps an installed add-in of the same version, and replaces nothing while an export runs; one line says which add-in it used. To replace the installed add-in on purpose, run `python3 scripts/install.py`.
- If someone is exporting with the button, the command answers that Fusion is busy and exits; run it again later. The answer is written beside the add-in, never into the running export's folder.
- If you stop the command (Ctrl-C) or it times out before Fusion started the job, it withdraws the job and says so in one line, so Fusion does not run it later by itself. A job Fusion already started carries on; use `stop` to pause it.
- `diagnostics <folder>` records which export functions your Fusion build has, for bug reports. `reset` only clears job files left behind by an earlier version.

## For other programs

Another program on the same computer (an importer, a backup tool) can ask the running add-in to
export, without the command line: it writes a small job file into `~/.cad-export/jobs`
(`%USERPROFILE%\.cad-export\jobs` on Windows), and the add-in runs it in Fusion, one job at a
time, and keeps a status file beside it with the progress and the result. A job can ask for
everything, some hubs, projects, or folders, or a list of designs by id (with the designs they
link to); for `.f3d`, STEP, or both formats; and can be canceled. While Fusion runs with the add-in on,
`~/.cad-export/agents/fusion-bulk-export.json` says so, and how far an export started with the button is
(counts, steps, and times, never names). The add-in still only reads from your
Fusion account, and a job can only ask for its own export, into a folder.

- [docs/job-protocol.md](docs/job-protocol.md): the agent, job, and status files, and how to
  install the latest compatible release (each release also has `FusionBulkExport-X.Y.Z.zip.sha256` and
  `FusionBulkExport-release.json`).
- [docs/manifest-schema.md](docs/manifest-schema.md): how to read an export folder's
  `manifest.json` (`schema_id` `cad-export-manifest/1`), with a JSON Schema in
  [docs/manifest-schema.json](docs/manifest-schema.json).
- [docs/inventory-schema.md](docs/inventory-schema.md): how to read `inventory.json` (every hub,
  project, and design with ids and versions, from an inventory; `schema_id`
  `cad-export-inventory/1`), with a JSON Schema in
  [docs/inventory-schema.json](docs/inventory-schema.json).

## Developers

- Tests: `python3 -m unittest discover -s tests` (a simulated Fusion API; no Fusion needed) and `node tests/tree_logic_test.js`. CI runs them on macOS, Windows, and Linux.
- Install a checkout into Fusion: `python3 scripts/install.py` (`python3 scripts/install.py --uninstall` removes it). It replaces whatever is installed and writes `install-stamp.json` (version and a hash of the files; the release zip carries the same one), which the command line compares with its checkout.
- The results dialog can be switched off (`DIALOG_ENABLED` in `fusion_bulk_export/results.py`); the summary is then a plain message. Its page is written for each run into the add-in's app-data folder (beside `settings.json`) and deleted when the dialog closes or at the next start.
- Release zip: `python3 scripts/package.py` writes `dist/FusionBulkExport-<version>.zip`. `python3 scripts/release.py prepare X.Y.Z` sets the version and gathers the changelog fragments with existing Unreleased notes into a version section. It runs the tests and builds the zip with its `.sha256` and `FusionBulkExport-release.json`; it prints the publishing commands without running them.
- After `prepare`: review the diff and release notes. Commit the manifest, changelog, and fragment deletions. Create the annotated `vX.Y.Z` tag. Push the commit and tag. Create the GitHub release with the generated notes. Upload all three assets: `FusionBulkExport-X.Y.Z.zip`, its `.zip.sha256`, and `FusionBulkExport-release.json`. The printed `gh release create` command creates the release and uploads them together. Verify the published downloads with `python3 scripts/release.py review vX.Y.Z`. It reads the release listing and downloads, prints one line per check, and exits 1 if an asset is missing, a download fails, or the checksum, release JSON, zip layout, or manifest version is wrong. It never publishes or changes a release.
- Pictures: `python3 docs/cards.py` regenerates the banner and social preview, `python3 docs/screens.py` the dialog illustrations (both need `cairosvg` for PNGs; without it they write SVG only).

MIT licensed; see [LICENSE](LICENSE). See also [SECURITY.md](SECURITY.md) and [CONTRIBUTING.md](CONTRIBUTING.md).

---

Not affiliated with or endorsed by Autodesk. Fusion is a trademark of Autodesk, Inc.

