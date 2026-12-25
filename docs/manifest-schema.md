# manifest.json: the export folder's schema (`cad-export-manifest/1`)

Status: draft for review. Describes `manifest.json` as written by version 0.3.4 and later of
Fusion Bulk Export, for other programs that read an export folder. A machine-readable JSON Schema
(draft 2020-12) is in [`manifest-schema.json`](manifest-schema.json).

`manifest.json` holds hub, project, and design names. It stays on the person's computer; a program
reading it must not send it, or anything quoted from it, anywhere else.

## Identification and versioning

```json
{
  "schema": 2,
  "schema_id": "cad-export-manifest/1",
  "exporter": {"name": "fusion-bulk-export", "version": "0.3.5"},
  "runs": [...],
  "entries": [...],
  "tool_libraries": [...]
}
```

- `schema` (integer, always present): the exporter's own format number. `2` today; folders from
  version 0.2 (`1`) are read and rewritten as `2` on the next run.
- `schema_id` (string): the documented schema this file follows. `"cad-export-manifest/1"`.
- `exporter` (object): `name` is always `"fusion-bulk-export"`; `version` is the add-in version
  (or command-line tool version) that last wrote the file, or null if release metadata is unavailable.

`schema_id` and `exporter` are written on every save from the release after 0.3.5. A reader
must accept a file without them (older folders): `schema: 2` without `schema_id` reads as
`cad-export-manifest/1`.

Rules:
- **Additive changes keep `/1`**: a new optional field, a new value of `role`, a new key in
  `runs[]`. Readers must ignore fields they do not know, and treat an unknown `role` or
  `status` as "not for me" rather than as an error.
- **Breaking changes go to `/2`**: removing or renaming a field documented as stable below,
  changing its type or meaning, changing the path rules. The integer `schema` goes up at the same
  time. A reader that sees a `schema_id` it does not know (`cad-export-manifest/2`) must stop and
  say so, not guess.
- Fields marked **internal** below are the exporter's own bookkeeping. They are listed so a
  reader is not surprised by them, but additions within `/1` must remain optional; changing a documented type or removing a field requires a new schema id.

## File format

- UTF-8, no byte-order mark, JSON (RFC 8259), indented by two spaces. Non-ASCII text is written
  as is (not `\u` escaped). Names are exactly as Fusion gives them.
- Written atomically: the full file goes to `manifest.json.tmp`, is flushed to disk, then renamed
  over `manifest.json`. A reader never sees a half-written `manifest.json`.
- During a run `manifest.json` is rewritten every 50 finished items or 30 seconds and at the end.
  Items finished since the last rewrite are only in `manifest.journal` (see
  [Reading during a run](#reading-during-a-run)).
- `checkpoint` (optional integer, internal): increases with each full save. If
  `manifest.json.recovery` has a larger checkpoint number, read that copy before replaying
  the journal. This recovers a manifest replaced by an older backup. Missing numbers mean zero.
- Times: `runs[].started`, `runs[].finished`, `moved`, `removed`, `f3z.built`,
  `tool_libraries[].exported` are ISO 8601 with a UTC offset (`2026-11-23T10:15:02.123456+00:00`).
  An entry's `date` is different: see [entries](#entries).

## Path rules (guaranteed)

Every path in the manifest (`files[].path`, `thumbnail.path`, `f3z.path`, `moved_files[].moved_to`,
`references[].path`, `tool_libraries[].path`, ...):
- is **relative to the export folder** (the folder holding `manifest.json`), never absolute;
- uses **forward slashes** (`/`) on every operating system;
- **never contains a `..` segment** and never starts with `/` or a drive letter;
- names a file inside the export folder (the exporter refuses to treat any other path as its own).

These hold for everything the exporter writes. A manifest can still be edited by hand, so a reader
must reject any path that breaks them rather than follow it.

Within one folder the exporter never gives two items names that differ only in letter case or
Unicode normalization (macOS and Windows treat those as the same file). On Windows, a file
whose full path would be too long for Explorer is saved as `<hub>/<project>/<last folder>~1a2b/<name>`,
with names cut if needed: read an item's Fusion folder from its `hub`, `project`, and `path` fields,
never from its file's path. In a very long export folder a path can still be 260 characters or longer
(`long_path: true` on its entry); on Windows open it with the `\\?\` prefix.

The top of the export folder holds the hub folders, plus these reserved names that are never a
hub: `Older versions/`, `Tool libraries/`, `manifest.json`, `manifest.journal`, `index.html`,
`index.csv`, `inventory.json`, `export.log`, `autorun.log`, `autorun-result.json`,
`export.lock`, `.staging/`, `STOP`, `manifest.json.tmp`, `diagnostics.json`, `.write-check`, `progress.json`.
The watcher also writes `fusion-busy.json` after a Fusion call lasts 15 minutes.

## Top level

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `schema` | integer | yes | `2` (see above). |
| `schema_id` | string | yes | `"cad-export-manifest/1"` (new; may be absent). |
| `exporter` | object | yes | `{"name", "version"}` (new; may be absent). |
| `entries` | array | yes | One object per item (a version of a design, or another file). |
| `tool_libraries` | array | yes | CAM tool libraries saved; absent if never exported. |
| `earlier_gaps` | array | yes | What earlier runs missed and no later run has looked at again: see [earlier_gaps](#earlier_gaps). Absent when there is nothing. |
| `runs` | array | partly | One object per run into this folder, oldest first. |
| `older_layout` | boolean | yes | `true`: the folder was started by version 0.2, and its old entries keep shortened folder names with a `~hash`. |

## entries

One object per item the export has dealt with. The same design appears once per **version** it
exported (`v3`, then `v4`); older versions stay in the list with status `done` (kept beside),
`moved` or `removed`.

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `key` | string | yes | Unique within the manifest. A JSON-encoded array `[hub id, project id, item id, version]`, with `"version"` added at the end for an entry of kind `version`. Treat it as opaque. |
| `kind` | string | yes | `"design"` (a Fusion design, `.f3d`), `"drawing"` (a Fusion drawing: DXF, DWG, and PDF files, see [drawings](#drawings-and-extra-design-formats)) `"electronics"` (an electronics file exported on request: EAGLE files, PDF, and STEP, see [electronics](#electronics)), `"version"` (an earlier version of a design, exported on request: see [earlier versions](#earlier-versions-from-the-account)), or `"file"` (anything else: PDF, image, upload, and electronics when the Electronics option is off). Entries from version 0.2 may lack it: read as `"design"`. |
| `id` | string | yes | The item's cloud id. For a design this is its **lineage URN** (`urn:adsk.wipprod:dm.lineage:...`): the same for all its versions. |
| `version` | integer | yes | The version number exported (`3` for v3). |
| `name` | string | yes | The item's name in Fusion. |
| `hub` | string | yes | Hub name. |
| `project` | string | yes | Project name. |
| `path` | array of strings | yes | Folder names from the project root down to the item's folder (`[]` for the root). Names in Fusion, not the cleaned names on disk; use `files[].path` for the disk location. |
| `date` | integer | yes | When the version was saved in Fusion: Fusion's `dateModified`, **seconds since 1970-01-01 UTC**. Readers should tolerate a non-integer (an odd date is kept as Fusion gave it) and null (Fusion could not read it). |
| `status` | string | yes | See [status values](#status-values). |
| `error` | string or null | yes | Why the item is `failed`, `crashed`, `skipped`, or `unsupported`; `null` when `done`. |
| `files` | array | yes | Files written for this item: see [files](#files). Empty unless `status` is `done` (or partly, `moved`/`removed`; an entry whose last attempt did not work keeps the files an earlier run saved that are still there and unchanged). |
| `thumbnail` | object | yes | The design's thumbnail, same shape as a `files[]` item with role `thumbnail`. Optional. |
| `step` | string | yes | Absent when the STEP was written. `"off"`: the run did not ask for STEP. `"failed"`: Fusion could not write it (`step_error` says why); the `.f3d` is still there. |
| `archive` | string | yes | Absent when the `.f3d` was written. `"off"`: the run asked for STEP only (a job's `formats: ["step"]`): `files` hold the STEP and no `archive`. (New; never `"off"` together with `step`.) |
| `references` | array or null | yes | Designs this design links to: see [references](#references). `null`: they could not be read. Absent: not recorded (other files; very old entries). |
| `has_references` | boolean or null | yes | Fusion says the design has links. `null`: unknown. |
| `references_out_of_date` | boolean or null | yes | Fusion says some links point at older versions of the linked designs. |
| `references_unreadable` | boolean | yes | `true`: Fusion raised on reading the links; `references_error` has its text. The design was exported anyway. |
| `f3z` | object | yes | The `.f3z` bundle built beside this assembly: see [f3z](#f3z-bundles). |
| `f3z_not_built` | string | yes | Why no `.f3z` was built for this assembly (plain words, no names). |
| `f3z_older` | array | yes | Earlier `.f3z` files replaced by a newer one: see [f3z](#f3z-bundles). |
| `moved` / `moved_files` | string / array | yes | For status `moved`: when, and where each file went. See [older versions](#older-versions). |
| `removed` / `removed_files` | string / array | yes | For status `removed`: when, and what was deleted. |
| `warnings` | array of strings | yes | Plain-language warnings (STEP with fewer solids than expected...). |
| `step_note` | string | yes | A note that is not a warning (`No solid bodies (sketches only): its STEP is empty.`). |
| `open_seconds` | number | no | Drawings and electronics: seconds Fusion took to open the file (and, for a drawing, let it settle). |
| `covered` | string | no | Electronics project (`.fprj`) only: why nothing was written. Its schematic and board are separate files, exported on their own. The entry is `done` with no `files`. |
| `unavailable_formats` | array | no | Formats this Fusion has no export for (its API lacks the call): `dxf`/`dwg` for a drawing, an extra format such as `usd` for a design. An empty list when every asked-for format could be tried. |
| `format_errors` | object | no | Designs and electronics: extra formats Fusion would not write, format -> reason (its license refused it, or `Fusion wrote no X file`). An empty object when none failed. The design is still `done`; the format is tried again when the design is next exported. |
| `format_note` | string | no | Drawings only: why `dxf`/`dwg` are in `unavailable_formats`. Present only then. |
| `fusion_error` | string | yes | Fusion's own error text beside a plain-language `error`. |
| `closed_fusion` | integer | yes | `failed` designs and earlier versions: how many times in a row Fusion closed (or the computer stopped) while exporting it. See [status values](#status-values). |
| `long_path` | boolean | yes | A file's full path is 260 characters or more. |
| `slow_seconds` | integer | yes | Fusion took this long (over a minute) on the item. |
| `step_seconds` | object | yes | Per-step seconds for a design taking over 60 s, rounded to one decimal. Keys match `runs[].step_seconds`. Absent on older entries and faster designs. |
| `kept` | string | yes | Why an older version's files were not moved or deleted. |
| `up_axis` | string or null | yes | Which way is up in the design: `"z"` (Z-up) or `"y"` (Y-up); `null`: unknown, with `up_axis_error`. See [up axis](#up-axis). Optional (new): absent in entries written before it existed and in other files; read absent as unknown. |
| `up_axis_error` | string | yes | Why `up_axis` is `null` (plain words, no names). Present only then. |
| `move_error`, `remove_error` | string | yes | Why moving or deleting an older version's files failed (retried next run). |
| `extension` | string | internal | File extension of an other file. |
| `hand` | object | yes | Drawings and electronics only, for the [to-do page](#drawings-and-electronics-saved-by-hand): `type` (`f2d`, `fbrd`, `fsch`, or `flbr`), `url` (Fusion's link, when it gave one), `was` (earlier `[hub, project, folders, name, since]` places of the item), and `since` (the start of the run that first saw the item where it is). |
| `attempts`, `base`, `location`, `identities`, `shortened`, `solid_bodies`, `visible_solid_bodies`, `visible_solid_bodies_distinct`, `surface_bodies`, `mesh_bodies`, `step_solids`, `step_includes_hidden`, `step_hidden_error`, `step_error`, `count_error`, `documents_left_open`, `linked_copy`, `linked_occurrences`, `links_broken`, `account_changed` | various | internal | Naming, checking and testing bookkeeping. |

### status values

| `status` | Meaning | Files on disk |
|---|---|---|
| `done` | Exported and checked. **Also used for an item found up to date on a later run**: "up to date" is a run count, never a status. | `files` (and `thumbnail`, `f3z`) are in the folder with the recorded size and SHA-256. |
| `failed` | Tried and did not work; designs get up to two attempts per run; `error` says why. The next run tries again. With `closed_fusion`, Fusion closed (or the computer stopped) while it was exported: after one time it is tried again after everything else, after two or more it is left out until the design has a new version or a run sets `retry_drawings`. | Those an earlier run saved, when still there and unchanged. |
| `skipped` | Deliberately not saved: other files when only designs were asked for, a design without a design product, a file Fusion would not hand out. `error` says why. | None. |
| `unsupported` | A type an add-in cannot export: electronics while the Electronics option is off, or on a Fusion from before May 2026 (`error` says which). Neither failure nor skip. | None. |
| `moved` | An older version of a design whose files were moved into `Older versions/` once the newest version was saved. | `moved_files[].moved_to`. `files` holds any file that could not be moved. |
| `removed` | An older version whose files were deleted (the person chose Delete). | None (`removed_files` lists what was). |
| `crashed` | A drawing or electronics file that was being exported when Fusion closed. It is skipped on later runs until the person runs again with Retry drawings (or Retry electronics) that closed Fusion; `error` says so. | None (earlier files may be kept in `files`). |

There is no `verified` status in the file. A reader may see `verified` only in run counts
(`up_to_date`).

### up axis

A Fusion design is Y-up or Z-up, depending on the modeling-orientation preference in force when it
was created; the exported `.f3d` and `.step` keep the design's own coordinates. Fusion's API has no
documented property of a design for this, and the preference only applies to new designs, so it is
never used. Instead, when the design is opened for export, its own standard named views are read
(nothing in the design or the viewport is changed):

- the Top view's view direction (camera `target` minus `eye`) is normalized; about -Z means Z-up,
  about -Y means Y-up;
- the Front view's camera `upVector` is normalized; about +Z means Z-up, about +Y means Y-up;
- "about" means that component of the unit vector is at least 0.9.

`up_axis` is `"z"` or `"y"` only when both views give the same answer. When a view is missing, a
vector is along neither axis, the two disagree, or Fusion raises on reading them, `up_axis` is
`null` and `up_axis_error` says why. `null` (or an absent field) means unknown, never "Z".

It is recorded when the design is exported (with or without its `.f3d`). A design found up to date
on a later run is not opened again, so its entry keeps what it had; entries written before this
field existed have none until that design is exported again (a new version, or a missing file).

## files

Each item of `files` (and `thumbnail`, and `f3z` with extra fields) is:

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `path` | string | yes | Relative path (see [path rules](#path-rules-guaranteed)). |
| `role` | string | yes | What the file is (below). Entries from before roles existed lack it: read `.f3d` as `archive`, `.step`/`.stp` as `step`, `.png` as `thumbnail`, anything else as `file`. |
| `bytes` | integer | yes | Size. |
| `sha256` | string | yes | Lowercase hex SHA-256 of the file's bytes. |
| `mtime_ns` | integer | internal | Modified time when recorded (the exporter's fast check on resume). |
| `ctime_ns` | integer | internal | Change time when recorded; resume rehashes when it differs. |
| `inode` | integer | internal | File id on its volume when recorded (`st_ino`); resume rehashes when it differs. |
| `device` | integer | internal | Volume id when recorded (`st_dev`); resume rehashes when it differs. |

`role` values:

| `role` | Where | Meaning |
|---|---|---|
| `archive` | design `files` | The design's `.f3d` as Fusion wrote it. Exactly one per `done` design, unless `archive` is `"off"` (none). |
| `step` | design `files` | The design's `.step` (all solid bodies, linked parts included). One per `done` design unless `step` is `"off"` or `"failed"`; always one when `archive` is `"off"`. |
| `thumbnail` | `thumbnail` (design), `files` (drawing) | The `.png` thumbnail of a design (in `thumbnail`) or of a drawing (in its `files`). |
| `dxf`, `dwg`, `pdf` | drawing `files` | The drawing as that format. One each for the formats the run chose, unless listed in `unavailable_formats`. A drawing is `done` with at least one of them. |
| `brd`, `sch`, `lbr` | electronics `files` | The board, schematic, or library as an EAGLE XML file. One per `done` electronics file (not for a project). |
| `pdf`, `step` | electronics `files` | A board or schematic as a PDF; a board's 3D model as STEP. Not written for a format in `format_errors`. |
| `iges`, `sat`, `smt`, `stl`, `3mf`, `obj`, `usd` | design `files` | An extra design format asked for with `--formats` (the `.igs`, `.sat`, `.smt`, `.stl`, `.3mf`, `.obj`, `.usdz` file). None for a format in `format_errors` or `unavailable_formats`. |
| `obj_material` | design `files` | The `.mtl` file that comes with an `obj`. |
| `details_json`, `details_html` | design `files` | The design's parameters, timeline, components, and joints (`<name> v<N>.details.json`) and the same as a page (`.details.html`), asked for with `--details`. Not there when `format_errors` names them; tried again on the next run. |
| `file` | other-file `files` | The other file, as Fusion hands it out. Exactly one per `done` other file. |
| `f3z_bundle` | `f3z` | The `.f3z` built beside an assembly. |
| `archive_with_linked_parts` | design `files` | Testing only (an experimental switch, off by default). Ignore. |

## references

On a design entry, `references` lists the designs it links to (inserted components, derives), as
Fusion's `DataFile.childReferences` lists them:

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `id` | string or null | yes | The linked design's lineage URN (matches that design's entry `id`). `null`: Fusion was still uploading the linked design; the next run reads the link again. |
| `name` | string | yes | The linked design's name. |
| `version` | integer | yes | The version of it this design uses. Absent when Fusion did not give it (folders exported before 0.3.5 recorded none until their next run). |
| `path` | string or null | yes | Relative path of the linked design's **newest exported** `.f3d` in this folder (role `archive` of its newest `done` entry); `null` when it is not exported here. Recomputed at the end of every run. Never a path in `Older versions/`. |

One item per linked design, as Fusion lists them; how many times a design is inserted is not
recorded (Fusion's list gives each linked design once, as far as observed). The link's
`neutronRole` (the GUID Fusion gives each link inside the assembly) is not in `manifest.json`; it
is only inside a built `.f3z`'s `DesignDescription.json`, and only when the Python that built it
could read it (`f3z.roles: true`).

Note: `references[].path` is the newest exported version, which may differ from
`references[].version`. A reader that needs exactly the version used should look for the entry
with that `id` and `version` (status `done`, or `moved` with its `moved_files`).

## f3z bundles

Present only when the export was run with `.f3z` bundles on (or the `bundle` command was run).

`entry.f3z`: `role` (`"f3z_bundle"`), `path`, `bytes`, `sha256` as for files, plus:

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `built` | string | yes | When it was built (ISO 8601). |
| `members` | array | yes | Designs inside: `{name, path, id, version, sha256, pinned, links}`; the assembly first. `sha256` is that of the `.f3d` copied in. `path`: relative source archive path (absent in older bundles, which are rebuilt once). `pinned`: the version is the one the link names (else the newest exported was taken). `links`: names of directly linked members inside this bundle (empty for a leaf, absent in older bundles). |
| `roles` | boolean | yes | `true`: the links' neutronRole is in its `DesignDescription.json`. |
| `format` | integer | internal | Build format; another value makes the exporter build it again. |
| `mtime_ns` | integer | internal | As for files. |

`entry.f3z_older[]`: earlier bundles of this assembly that a new one replaced: `path` (where it
was), `sha256`, `bytes`, `built`, `date` (when it was replaced), and one of `moved_to`, `kept_as`
(both relative paths) or `removed` (a date).

## older versions

When the person chose Move (the default), once a design's newest version is saved, the files this
export wrote for its older versions go to `Older versions/<same relative path>`. That entry then
has `status: "moved"`, `moved` (ISO date) and `moved_files[]`: `{path, moved_to, role, bytes,
sha256}` where `path` is where the file was and `moved_to` where it is now. With Delete:
`status: "removed"`, `removed` and `removed_files[]`: `{path, role, bytes}`. With Keep the older
entries stay `done` beside the newest.

## tool_libraries

One object per CAM tool library ever exported into the folder:

| Field | Type | Stable | Meaning |
|---|---|---|---|
| `key` | string | yes | Opaque id (a hash of the library's URL; the URL itself is not kept). |
| `kind` | string | yes | `"tool_library"`. |
| `location` | string | yes | `Local`, `Cloud`, `Hub`, or `External`. |
| `folder` | array of strings | yes | Library folders below the location. |
| `name` | string | yes | Library name. |
| `path` | string | yes | Relative path of its `.json` (under `Tool libraries/`). |
| `tools` | integer or null | yes | Number of tools. |
| `bytes`, `sha256` | | yes | As for files. |
| `exported` | string | yes | When the file was written. |
| `status` | string | yes | `done` or `failed`. |
| `error` | string or null | yes | Why it failed. |
| `older` | array | yes | Previous copies: `path`, `sha256`, `bytes`, `exported`, `date`, and `moved_to`, `kept_as`, `removed` or `left` (why it stayed). |
| `url_scheme`, `seen`, `mtime_ns` | | internal | Bookkeeping. |

## runs

One object per run, appended at its start. Stable fields:

| Field | Type | Meaning |
|---|---|---|
| `started` | string | ISO 8601. |
| `finished` | string or null | `null` while the run is going, or when it ended without a final save (Fusion closed). |
| `canceled` | boolean | Stopped on request (Cancel, `STOP` file, a canceled job). New in versions after 0.4.2; absent in older runs (read `cancelled`). |
| `cancelled` | boolean | The same value under its older name, the only one up to 0.4.2; still written for readers of `cad-export-manifest/1`. Read `canceled` when present. |
| `stopped_code` | string or null | Why it stopped by itself: `failing` (5 designs in a row failed), `disk_full`, `output_missing`, `output_unwritable`, `memory`, `account_changed`. `null`: it did not. |
| `stopped_reason` | string or null | The same in plain words. |
| `error` | string | Present when the run ended with an unexpected error. |
| `counts` | object | `exported`, `drawings`, `up_to_date`, `drawings_up_to_date`, `electronics`, `electronics_up_to_date`, `versions`, `versions_up_to_date`, `files`, `files_up_to_date`, `skipped`, `unsupported`, `failed` (and internal `linked_copies`). Present once the run ended. |
| `found` | integer | Items found in the run. |
| `selection` | string | What was asked for (`everything`, or a description). |
| `step`, `other_files`, `f3z_bundles` | boolean | The run's options. |
| `drawing_formats` | array of string | The drawing formats the run chose (`dxf`, `dwg`, `pdf`). The summary names these. Absent in older runs: read it as all three. The extra design formats of a run (`--formats`, `--details`) are not recorded in `runs[]`; read each design's `files`, `unavailable_formats`, and `format_errors`. |
| `recent_first` | boolean | `true`: the run listed everything first and exported the designs changed most recently first. Absent otherwise. |
| `archive` | boolean | The run wrote `.f3d` files (`false`: STEP only). New; absent in older runs (read as `true`). |
| `older_versions` | string | `move`, `keep` or `delete`. |
| `cloud_versions` | integer or string | Earlier versions asked for: how many of the newest before the current one, or `all`. Absent when none were. |
| `limit_reached` | boolean | The run stopped at its design limit. A version that an earlier run exported already does not count toward it. |
| `lost_items` | array | Cloud ids of items that could be read when their folder was listed, but not at their turn. The next run does not count them toward the 5 in a row that stop a run. Only the last run has it, with at most 500 ids; absent when there are none. |
| `discovery_errors` | array | Folders that could not be read: `{path, error}`. With `items`, the folder was listed, but that many of its items (files or subfolders) could not be read and were left out; `error` is the first one's. One record per folder, with the cloud `ids` of its hub, project, and folders. A run with any record here is not complete; the next run that covers the place tries again. |
| `unfinished_uploads` | integer | Designs left out because Fusion was still uploading them; they have no entry. Absent when there were none. |
| `upload_gaps` | array | Where they are: `{path, ids, unfinished_uploads}`, one record per folder. Absent when there were none. |

Everything else in `runs[]` (`memory`, `gc`, `free_bytes`, `low_space`, `low_memory`,
`journal_replayed`, `moved`, `removed`, `f3z`, `tool_libraries`, `slow`, `documents_*`, ...) is
internal.

## earlier_gaps

`discovery_errors`, `unfinished_uploads`, and `upload_gaps` are about one run. When the next run looks
somewhere else (another project or folder chosen), the places this one could not read move to the
top-level `earlier_gaps`, one record per folder, and stay there until a run has looked there again:

- At the end of a run that went through a whole folder, with everything below it, the folder's record
  goes: what the run found there is in its own `discovery_errors`. A run that was canceled, stopped,
  reached its limit, or ended with an error keeps the records.
- A run of a whole project does the same for every record in that project, also of a folder that was
  deleted or moved to another project since. A run with no project chosen does it for all of them:
  only such a run takes away the record of a deleted project, of a hub, or of the whole account
  (`path` with one name, or empty).
- A record with `waits_for` or `uploads_of` goes as soon as those designs or projects were exported.
- Places are matched by `ids`, so a renamed or moved folder is recognized.
- Names are as they were when the place could not be read.

An export folder written before this field existed has none; the first run after that takes over
the last run's `discovery_errors`. Older versions of the add-in keep the field as it is.

## Reading during a run

While an export runs, the folder has `export.lock` and the latest items may be only in
`manifest.journal`: one JSON object per line, `{"entry": {...}}`, each a complete entry. To get the
current state, read `manifest.json`, then for each journal line replace the entry with the same
`key` (or append it). Ignore a last line that does not parse (cut off by a crash), and lines without
`entry`: `{"event": "opening", "opening": {...}}` is written before Fusion opens a design. When it is the
last line, Fusion closed in the middle of that design, and the next run records what it holds.

`export.lock` records `pid`, `host`, `started` (seconds since 1970), and an optional
process creation `identity`. A matching live process on this computer keeps the lock even
after 12 hours. Unknown identities and remote locks use a 12-hour age limit. The exact rule is in [job-protocol.md, export.lock](job-protocol.md#exportlock).

## Detecting a complete export

An export folder is complete and settled when all of these hold:
1. There is no `export.lock`, or it is stale by the rule in
   [job-protocol.md, export.lock](job-protocol.md#exportlock).
2. `manifest.journal` is absent or empty.
3. The last item of `runs` has `finished` set, `stopped_code: null`, no `error`,
   `limit_reached` and `unfinished_uploads` absent, and `canceled: false` (`cancelled: false` in runs up to 0.4.2).
4. `earlier_gaps` is absent, and the last run's `discovery_errors` is empty.
5. For the newest version of every design (`kind: "design"`), `status` is `done`; no entry the
   reader cares about has `status: "failed"`.

This says the export covered everything **it was asked for and found**. Items never visited
(another project, a run with a limit) have no entry at all; compare with `inventory.json`
([inventory-schema.md](inventory-schema.md)) to check against the whole account. `python3 scripts/autorun.py check <folder>` re-checks every
file's size and SHA-256 and that each archive and STEP opens.

## Reading an export: the common questions

How the usual questions of another program map onto the fields above.

| Question | Answer from manifest.json |
|---|---|
| Which designs are in the export? | Entries with `kind == "design"` and `status == "done"`; for each `id`, the one with the highest `version` (older versions kept beside are `done` too). |
| A design's id | `entry.id`, its lineage URN. |
| Its version and name | `entry.version`, `entry.name`. |
| Its `.f3d` | `entry.files[]` item with `role == "archive"`: `path`. None when `entry.archive` is `"off"` (STEP only). |
| Its STEP | `entry.files[]` item with `role == "step"`; none when `entry.step` is `"off"` or `"failed"`. |
| Its rebuilt `.f3z` | `entry.f3z.path` (assemblies only, when bundles were asked for); `entry.f3z_not_built` says why there is none. |
| Part or assembly? | Assembly when `entry.references` is a non-empty list; part otherwise. `has_references: true` with `references` null or empty means links exist but could not be listed. |
| What it links to | `entry.references[]`: `id`, `version`, `name`, `path` (or `null`). |
| How often each link is used | Not recorded: one item per linked design. |
| The link's role (neutronRole) | Not in `manifest.json`; only in the `.f3z`'s `DesignDescription.json` when `f3z.roles` is true. |
| Top-level assemblies | Assemblies whose `id` is in no other newest design's `references`. |
| Which failed, and why | Entries with `status == "failed"`: `error` (plain words), `fusion_error` (Fusion's text). |
| Not exportable | `status == "unsupported"` (electronics with the option off, or on an older Fusion), with `error`. |
| Integrity | `bytes` and `sha256` on every file record. |
| Which way is up? | `entry.up_axis`: `"z"` or `"y"`; `null` or absent means unknown (`up_axis_error` says why). |
| Who wrote it | `exporter.name`, `exporter.version` (new); the folder's runs in `runs[]`. |
| When | `runs[-1].started` / `finished`; each design's own date in `entry.date` (seconds since 1970, UTC). |

All paths are relative to the folder holding `manifest.json`, with forward slashes and no `..`.

## What is not guaranteed

- The order of `entries`. (It is roughly the order items were exported in, but a resumed or
  replayed run changes it.)
- Folder and file names on disk: they are the item's real names, with characters the file
  system cannot store replaced and a `~1a2b` suffix where two items would collide; they can
  change between versions of the exporter for new items. Always take paths from the manifest.
- Anything marked internal.

## Complete field contract

These tables list every object property, including internal bookkeeping. Required means
required when that object exists; all other fields are optional for older folders or conditional
exports. Unknown properties remain allowed for forward compatibility. Inherited file fields
are required on bundles as on file records. The narrative above explains stable semantics.

### manifest fields

<!-- contract: manifest -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `schema` | integer | required | Exporter layout version: 2. |
| `checkpoint` | integer | optional | Internal full-save number; prefer the recovery copy when its number is higher. |
| `schema_id` | any JSON value | optional | Contract identifier: cad-export-manifest/1. |
| `exporter` | exporter | optional | See exporter in the narrative above or its referenced object table. |
| `older_layout` | boolean | optional | See older_layout in the narrative above or its referenced object table. |
| `entries` | array | required | See entries in the narrative above or its referenced object table. |
| `tool_libraries` | array | optional | See tool_libraries in the narrative above or its referenced object table. |
| `earlier_gaps` | array | optional | What earlier runs could not read or left out, at places no later run has looked at again: one record per folder. Absent when there is none. |
| `runs` | array | required | See runs in the narrative above or its referenced object table. |
<!-- /contract -->

### fileRecord fields

<!-- contract: fileRecord -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `path` | relativePath | required | See path in the narrative above or its referenced object table. |
| `role` | string | optional | archive, step, iges, sat, smt, stl, 3mf, obj, obj_material, usd, dxf, dwg, pdf, thumbnail, file, f3z_bundle, archive_with_linked_parts; new values may be added |
| `bytes` | integer | required | See bytes in the narrative above or its referenced object table. |
| `sha256` | sha256 | required | See sha256 in the narrative above or its referenced object table. |
| `mtime_ns` | integer | optional | See mtime_ns in the narrative above or its referenced object table. |
| `ctime_ns` | integer | optional | Change time when recorded; resume rehashes when it differs. |
| `inode` | integer | optional | File id on its volume when recorded (`st_ino`). |
| `device` | integer | optional | Volume id when recorded (`st_dev`). |
<!-- /contract -->

### reference fields

<!-- contract: reference -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `id` | string | required | See id in the narrative above or its referenced object table. |
| `name` | string | required | See name in the narrative above or its referenced object table. |
| `version` | integer | optional | See version in the narrative above or its referenced object table. |
| `path` | union | optional | See path in the narrative above or its referenced object table. |
<!-- /contract -->

### f3z fields

<!-- contract: f3z -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `role` | any JSON value | required | See role in the narrative above or its referenced object table. |
| `built` | time | required | See built in the narrative above or its referenced object table. |
| `format` | integer | optional | See format in the narrative above or its referenced object table. |
| `roles` | boolean | optional | See roles in the narrative above or its referenced object table. |
| `members` | array | required | See members in the narrative above or its referenced object table. |
<!-- /contract -->

### olderFile fields

<!-- contract: olderFile -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `path` | relativePath | required | See path in the narrative above or its referenced object table. |
| `moved_to` | union | optional | See moved_to in the narrative above or its referenced object table. |
| `kept_as` | relativePath | optional | See kept_as in the narrative above or its referenced object table. |
| `role` | string | optional | See role in the narrative above or its referenced object table. |
| `bytes` | integer or null | optional | See bytes in the narrative above or its referenced object table. |
| `sha256` | string or null | optional | See sha256 in the narrative above or its referenced object table. |
| `built` | union | optional | Original bundle build time. |
| `exported` | union | optional | Original library export time. |
| `date` | union | optional | Time the previous copy was replaced. |
| `removed` | union | optional | Time the previous copy was deleted. |
| `left` | string | optional | Why the previous library copy stayed in place. |
<!-- /contract -->

### entry fields

<!-- contract: entry -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `key` | string | required | See key in the narrative above or its referenced object table. |
| `kind` | enum | optional | See kind in the narrative above or its referenced object table. |
| `id` | string | optional | See id in the narrative above or its referenced object table. |
| `version` | integer | optional | See version in the narrative above or its referenced object table. |
| `name` | string | optional | See name in the narrative above or its referenced object table. |
| `hub` | string | optional | See hub in the narrative above or its referenced object table. |
| `project` | string | optional | See project in the narrative above or its referenced object table. |
| `path` | array | optional | See path in the narrative above or its referenced object table. |
| `date` | any JSON value | optional | seconds since 1970 UTC (Fusion dateModified); tolerate other values |
| `status` | string | required | done, failed, skipped, unsupported, moved, removed; treat others as unknown |
| `error` | string or null | optional | See error in the narrative above or its referenced object table. |
| `open_seconds` | number | optional | Time spent opening a drawing or electronics file. |
| `covered` | string | optional | Electronics project only: why nothing was written. |
| `unavailable_formats` | array | optional | Drawing or design formats this Fusion cannot export (its API has no export for them). |
| `format_errors` | object | optional | Optional design formats Fusion would not write: format -> reason. Tried again next run. |
| `format_note` | string | optional | Explanation of unavailable drawing formats. |
| `closed_fusion` | integer | optional | See closed_fusion in the narrative above or its referenced object table. |
| `fusion_error` | string | optional | See fusion_error in the narrative above or its referenced object table. |
| `files` | array | required | See files in the narrative above or its referenced object table. |
| `thumbnail` | union | optional | See thumbnail in the narrative above or its referenced object table. |
| `step` | enum | optional | See step in the narrative above or its referenced object table. |
| `archive` | any JSON value | optional | See archive in the narrative above or its referenced object table. |
| `references` | union | optional | See references in the narrative above or its referenced object table. |
| `has_references` | boolean or null | optional | See has_references in the narrative above or its referenced object table. |
| `references_out_of_date` | boolean or null | optional | See references_out_of_date in the narrative above or its referenced object table. |
| `references_unreadable` | boolean | optional | See references_unreadable in the narrative above or its referenced object table. |
| `references_error` | string | optional | See references_error in the narrative above or its referenced object table. |
| `f3z` | f3z | optional | See f3z in the narrative above or its referenced object table. |
| `f3z_not_built` | string | optional | See f3z_not_built in the narrative above or its referenced object table. |
| `f3z_older` | array | optional | See f3z_older in the narrative above or its referenced object table. |
| `moved` | time | optional | See moved in the narrative above or its referenced object table. |
| `moved_files` | array | optional | See moved_files in the narrative above or its referenced object table. |
| `removed` | time | optional | See removed in the narrative above or its referenced object table. |
| `removed_files` | array | optional | See removed_files in the narrative above or its referenced object table. |
| `warnings` | array | optional | See warnings in the narrative above or its referenced object table. |
| `step_note` | string | optional | See step_note in the narrative above or its referenced object table. |
| `long_path` | boolean | optional | See long_path in the narrative above or its referenced object table. |
| `slow_seconds` | integer | optional | See slow_seconds in the narrative above or its referenced object table. |
| `step_seconds` | object | optional | Per-step seconds for a design taking over 60 s; see above. |
| `kept` | string | optional | See kept in the narrative above or its referenced object table. |
| `up_axis` | enum | optional | Y-up or Z-up, from the design's Top and Front named views; null or absent: unknown |
| `up_axis_error` | string | optional | why up_axis is null |
| `move_error` | string | optional | See move_error in the narrative above or its referenced object table. |
| `remove_error` | string | optional | See remove_error in the narrative above or its referenced object table. |
| `attempts` | integer | optional | Number of export attempts in this run. |
| `solid_bodies` | integer | optional | Count of solid bodies. |
| `visible_solid_bodies` | integer | optional | Count of visible solid bodies. |
| `visible_solid_bodies_distinct` | integer | optional | Count of visible solid bodies distinct. |
| `surface_bodies` | integer | optional | Count of surface bodies. |
| `mesh_bodies` | integer | optional | Count of mesh bodies. |
| `step_solids` | union | optional | Count of STEP solids, or null when unknown. |
| `documents_left_open` | integer | optional | Documents left open after this item. |
| `extension` | string | optional | Other file extension. |
| `hand` | object | optional | Drawings and electronics only: what Drawings to save by hand.html needs: type (f2d, fbrd, fsch, or flbr), url (Fusion's link, when it gave one), was (earlier [hub, project, folders, name, since] places of the item), and since (the start of the run that first saw the item where it is). |
| `step_error` | string | optional | Why STEP could not be written. |
| `count_error` | string | optional | Why body counts could not be read. |
| `step_hidden_error` | string | optional | Why including hidden bodies could not be set. |
| `account_changed` | boolean | optional | Cloud state changed after experimental link removal; stop immediately. |
| `shortened` | boolean | optional | The shortened fallback disk layout was used. |
| `links_broken` | boolean | optional | Experimental copy removed links in memory. |
| `base` | string or null | optional | Disk naming base; null in the shortened layout. |
| `move_plan` | object | optional | Pending unchanged-design move with destination facts and source/target files. |
| `relocate_error` | string | optional | Error type of the last failed move of this design's files to its new folder; removed when the move succeeds. |
| `location` | string or null | optional | Disk naming location; null in the shortened layout. |
| `identities` | array or null | optional | Disk folder identities used to avoid naming collisions. |
| `step_includes_hidden` | boolean or null | optional | Both STEP hidden-body options set; false if unavailable, null if setting failed. |
| `linked_occurrences` | integer or null | optional | Inserted linked occurrences, or null if unreadable. |
| `linked_copy` | linkedCopy | optional | See linked_copy in the narrative above or its referenced object table. |
| `rename_pending` | object | no | A rename of this design's files that was planned but not finished (`name`, `base`, `moves` from old path to new path). The next run finishes it. |
| `rename_error` | string | no | Error type of the last failed rename of this design's files. Removed when a rename succeeds. |
<!-- /contract -->

### toolLibrary fields

<!-- contract: toolLibrary -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `key` | string | required | See key in the narrative above or its referenced object table. |
| `kind` | any JSON value | optional | See kind in the narrative above or its referenced object table. |
| `location` | string | optional | See location in the narrative above or its referenced object table. |
| `folder` | array | optional | See folder in the narrative above or its referenced object table. |
| `name` | string | required | See name in the narrative above or its referenced object table. |
| `path` | relativePath | optional | See path in the narrative above or its referenced object table. |
| `tools` | integer or null | optional | See tools in the narrative above or its referenced object table. |
| `bytes` | integer | optional | See bytes in the narrative above or its referenced object table. |
| `sha256` | sha256 | optional | See sha256 in the narrative above or its referenced object table. |
| `exported` | time | optional | See exported in the narrative above or its referenced object table. |
| `status` | string | required | See status in the narrative above or its referenced object table. |
| `error` | string or null | optional | See error in the narrative above or its referenced object table. |
| `older` | array | optional | See older in the narrative above or its referenced object table. |
| `url_scheme` | string | optional | Library URL scheme only; never its URL. |
| `seen` | string | optional | Last discovery time (ISO 8601). |
| `mtime_ns` | integer | optional | Recorded file modification time in nanoseconds. |
<!-- /contract -->

### run fields

<!-- contract: run -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `started` | time | required | See started in the narrative above or its referenced object table. |
| `finished` | union | required | See finished in the narrative above or its referenced object table. |
| `cancelled` | boolean | required | older name of canceled, still written; the only one up to 0.4.2 |
| `canceled` | boolean | optional | stopped on request; absent in runs written by 0.4.2 or earlier (read `cancelled`) |
| `stopped_code` | string or null | optional | See stopped_code in the narrative above or its referenced object table. |
| `stopped_reason` | string or null | optional | See stopped_reason in the narrative above or its referenced object table. |
| `error` | string | optional | See error in the narrative above or its referenced object table. |
| `counts` | counts | optional | See counts in the narrative above or its referenced object table. |
| `found` | integer | optional | See found in the narrative above or its referenced object table. |
| `selection` | string | optional | See selection in the narrative above or its referenced object table. |
| `step` | boolean | optional | See step in the narrative above or its referenced object table. |
| `archive` | boolean | optional | See archive in the narrative above or its referenced object table. |
| `other_files` | boolean | optional | See other_files in the narrative above or its referenced object table. |
| `f3z_bundles` | boolean | optional | See f3z_bundles in the narrative above or its referenced object table. |
| `recent_first` | boolean | optional | True when the run exported the most recently changed designs first. |
| `drawing_formats` | array | optional | See drawing_formats in the narrative above or its referenced object table. |
| `older_versions` | enum | optional | See older_versions in the narrative above or its referenced object table. |
| `cloud_versions` | integer or string | optional | Earlier versions asked for: a number, or all; absent when none were. |
| `versions_unlisted` | integer | optional | Designs with earlier versions that could not be listed (all of them, or some). |
| `lost_items` | array | optional | Cloud ids of items that could be read when their folder was listed, but not at their turn (at most 500). Only on the last run. |
| `drawings_stuck` | boolean | optional | Drawing opening timed out; remaining drawings were skipped. |
| `electronics_stuck` | boolean | optional | Electronics opening timed out; remaining electronics were skipped. |
| `limit_reached` | boolean | optional | See limit_reached in the narrative above or its referenced object table. |
| `unfinished_uploads` | integer | optional | Designs left out because Fusion was still uploading them. |
| `upload_gaps` | array | optional | The folders of the unfinished uploads, one record per folder. |
| `discovery_errors` | array | optional | See discovery_errors in the narrative above or its referenced object table. |
| `upgraded_schema` | integer | optional | Previous layout schema upgraded by this run. |
| `designs` | boolean | optional | False for tool-library-only runs. |
| `experiment_linked_copies` | string or boolean | optional | Experimental linked copy option. |
| `journal_replayed` | integer | optional | Journal entries recovered before this run. |
| `free_bytes` | integer or null | optional | Free disk bytes at start, null if unavailable. |
| `low_space` | boolean | optional | Free space below the warning threshold. |
| `low_memory` | boolean | optional | Other processes caused memory pressure. |
| `memory_guard` | string | optional | off when memory guard disabled. |
| `memory_rule` | string | optional | Memory guard rule that stopped the run. |
| `slow` | integer | optional | Items taking over one minute. |
| `step_seconds` | object | optional | Seconds the run's exported designs spent in each step, summed: references, link_tree, open, inspect, f3d, step, formats, close, thumbnail, fusion, record (checking and recording the files). |
| `stall_max_seconds` | number | optional | Longest main-thread event gap in seconds; the gaps at the start and the finish count too. Events are requested every 0.5 s during export. |
| `stalls_over_5s` | integer | optional | Number of gaps strictly over 5 s, indicating possible Not Responding periods. Queued events delivered together count a gap once. This measures event delivery, not the operating system window label. |
| `step_designs` | integer | optional | Designs counted in step_seconds. |
| `documents_at_start` | integer | optional | Open documents at run start. |
| `documents_at_end` | integer | optional | Open documents at run end. |
| `closed_leftovers` | integer | optional | Leftover documents closed at run end. |
| `gc` | gc | optional | See gc in the narrative above or its referenced object table. |
| `moved` | versionTally | optional | See moved in the narrative above or its referenced object table. |
| `removed` | versionTally | optional | See removed in the narrative above or its referenced object table. |
| `memory` | memory | optional | See memory in the narrative above or its referenced object table. |
| `f3z` | bundleTally | optional | See f3z in the narrative above or its referenced object table. |
| `tool_libraries` | libraryTally | optional | See tool_libraries in the narrative above or its referenced object table. |
<!-- /contract -->

### linkedCopy fields

<!-- contract: linkedCopy -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `status` | string | optional | Experimental copy result. |
| `reason` | string or null | optional | Why the copy was skipped or failed. |
| `retry` | boolean | optional | Retry on a later export. |
| `recipe` | string | optional | Experimental link removal recipe. |
| `computed` | boolean or string | optional | True if recomputing succeeded; otherwise the reason it did not. |
| `passes` | integer | optional | Link removal passes. |
| `broken` | integer | optional | Links removed in memory. |
| `seconds` | number | optional | Seconds spent removing links. |
| `slow` | boolean | optional | Link removal exceeded the slow threshold. |
| `close_failed` | boolean | optional | Experimental document could not be closed. |
<!-- /contract -->

### gc fields

<!-- contract: gc -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `collections` | integer | optional | Collection calls. |
| `full` | integer | optional | Full collections. |
| `seconds` | number | optional | Collection time in seconds. |
| `objects` | integer | optional | Unreachable objects collected. |
<!-- /contract -->

### versionTally fields

<!-- contract: versionTally -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `versions` | integer | optional | Older versions handled. |
| `files` | integer | optional | Files handled. |
| `kept` | integer | optional | Files retained. |
| `errors` | integer | optional | File operation errors. |
<!-- /contract -->

### memory fields

<!-- contract: memory -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `total` | integer or null | optional | Physical memory bytes. |
| `start_rss` | integer or null | optional | Fusion resident bytes at start. |
| `start_available` | integer or null | optional | Available bytes at start. |
| `peak_rss` | integer or null | optional | Peak Fusion resident bytes. |
| `last_rss` | integer or null | optional | Last Fusion resident bytes. |
| `last_available` | integer or null | optional | Last available bytes. |
| `samples` | integer or null | optional | Samples taken. |
| `series_every` | integer or null | optional | Sampling interval in designs. |
| `series` | array | optional | Samples: [design count, resident bytes, available bytes]. |
<!-- /contract -->

### bundleTally fields

<!-- contract: bundleTally -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `assemblies` | integer | optional | Assemblies bundle count. |
| `built` | integer | optional | Built bundle count. |
| `up_to_date` | integer | optional | Up to date bundle count. |
| `not_built` | integer | optional | Not built bundle count. |
| `without_roles` | integer | optional | Without roles bundle count. |
| `moved` | integer | optional | Moved bundle count. |
| `kept` | integer | optional | Kept bundle count. |
| `removed` | integer | optional | Removed bundle count. |
| `error` | string | optional | Unexpected build error. |
| `cancelled` | boolean | optional | Bundle building canceled on request (this tally keeps the older spelling that 0.4.2 and earlier wrote everywhere). |
<!-- /contract -->

### libraryTally fields

<!-- contract: libraryTally -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `found` | integer | optional | Found library/tool count. |
| `exported` | integer | optional | Exported library/tool count. |
| `up_to_date` | integer | optional | Up to date library/tool count. |
| `failed` | integer | optional | Failed library/tool count. |
| `tools_exported` | integer | optional | Tools exported library/tool count. |
| `tools_up_to_date` | integer | optional | Tools up to date library/tool count. |
| `moved` | integer | optional | Moved library/tool count. |
| `kept` | integer | optional | Kept library/tool count. |
| `removed` | integer | optional | Removed library/tool count. |
| `listed` | boolean | optional | Library discovery completed. |
| `cancelled` | boolean | optional | Compatibility spelling from 0.4.2; tool library export canceled on request. |
| `warning` | string or null | optional | CAM API warning. |
| `skipped_locations` | array | optional | Sample locations excluded. |
| `unreadable` | array | optional | Locations that could not be read. |
<!-- /contract -->

### discoveryError fields

<!-- contract: discoveryError -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `path` | union | required | Cloud folder description or its hub, project, and folder segments. |
| `error` | string | required | Discovery failure text. |
| `items` | integer | optional | Present when the folder was listed but this many of its items could not be read; error is the first one's. |
| `ids` | array | optional | Cloud ids of the hub, project, and folders in path, null where not known. |
| `waits_for` | array | optional | Present when the record stands for these only: design ids, or a chosen project's id after project:. It goes once they were met. |
| `deleted` | boolean | optional | True: a chosen folder that is no longer there. Never carried over. |
<!-- /contract -->

### uploadGap fields

<!-- contract: uploadGap -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `path` | array | required | Names of the hub, project, and folders. Empty: the account, or designs without a known folder. |
| `ids` | array | required | Cloud ids of the hub, project, and folders in path, null where not known. |
| `unfinished_uploads` | integer | required | Designs of this folder left out because Fusion was still uploading them. |
| `uploads_of` | array | optional | Present when the record stands for these design ids only (their linked designs were still being uploaded, or they were themselves). |
<!-- /contract -->

### earlierGap fields

<!-- contract: earlierGap -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `path` | array | required | Names of the hub, project, and folders. Empty: the account, or designs without a known folder. |
| `ids` | array | required | Cloud ids of the hub, project, and folders in path, null where not known. |
| `error` | string | optional | Fusion's error text. |
| `folder` | boolean | optional | True: the place itself could not be listed. |
| `items` | integer | optional | Items of this place that could not be read. |
| `unfinished_uploads` | integer | optional | Designs of this place left out because Fusion was still uploading them. |
| `waits_for` | array | optional | Present when the record stands for these only: design ids, or a chosen project's id after project:. It goes once they were met. |
| `uploads_of` | array | optional | Present when the record stands for these design ids only (their linked designs were still being uploaded, or they were themselves). |
<!-- /contract -->

### libraryError fields

<!-- contract: libraryError -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `location` | string | optional | Library location label. |
| `error` | string | optional | Failure type/text with library URLs omitted. |
<!-- /contract -->

### exporter fields

<!-- contract: exporter -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `name` | any JSON value | required | See name in the narrative above or its referenced object table. |
| `version` | string or null | required | See version in the narrative above or its referenced object table. |
<!-- /contract -->

### bundleMember fields

<!-- contract: bundleMember -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `name` | string | required | See name in the narrative above or its referenced object table. |
| `id` | string | required | See id in the narrative above or its referenced object table. |
| `version` | integer or null | optional | See version in the narrative above or its referenced object table. |
| `sha256` | sha256 | required | See sha256 in the narrative above or its referenced object table. |
| `path` | string | optional | Relative source archive path; absent in older bundles, which are rebuilt once. |
| `pinned` | boolean | optional | See pinned in the narrative above or its referenced object table. |
| `links` | array of strings | optional | Names of directly linked members inside this bundle; empty for a leaf, absent in older bundles. |
<!-- /contract -->

### counts fields

<!-- contract: counts -->
| Field | Type | Presence | Meaning |
|---|---|---|---|
| `drawings` | integer | optional | Drawings exported this run. |
| `drawings_up_to_date` | integer | optional | Drawings already exported. |
| `electronics` | integer | optional | Electronics files exported this run. |
| `electronics_up_to_date` | integer | optional | Electronics files already exported. |
| `versions` | integer | optional | Earlier versions exported this run. |
| `versions_up_to_date` | integer | optional | Earlier versions already in the folder. |
| `exported` | integer | optional | See exported in the narrative above or its referenced object table. |
| `moved` | integer | optional | Unchanged designs relocated without export. |
| `up_to_date` | integer | optional | See up_to_date in the narrative above or its referenced object table. |
| `files` | integer | optional | See files in the narrative above or its referenced object table. |
| `files_up_to_date` | integer | optional | See files_up_to_date in the narrative above or its referenced object table. |
| `skipped` | integer | optional | See skipped in the narrative above or its referenced object table. |
| `unsupported` | integer | optional | See unsupported in the narrative above or its referenced object table. |
| `failed` | integer | optional | See failed in the narrative above or its referenced object table. |
| `linked_copies` | integer | optional | Experimental copies saved. |
<!-- /contract -->

## Drawings and extra design formats

Drawings are off by default. When requested, they are exported after designs as DXF, DWG, and PDF. Opening can take minutes.
Jobs accept `drawings` (boolean), `drawing_formats` (a nonempty list of `dxf`, `dwg`, `pdf`)
and `retry_drawings` (boolean, default false). Drawing records have kind `drawing`,
format file roles (`dxf`, `dwg`, `pdf`, and a `thumbnail`) and `open_seconds`. A `crashed` drawing is skipped until explicitly retried.

Extra design file roles are `iges`, `sat`, `smt`, `stl`, `3mf`, `obj` (with `obj_material`, its `.mtl`), `usd`. Entry `format_errors` maps a format Fusion would not write to the reason (its license refused it, or it wrote nothing); such a format is tried again when the design is next exported, not on every run. `unavailable_formats` lists formats this Fusion has no export for.

## Drawings and electronics saved by hand

Drawings and electronics files that the export has not saved itself are listed in `Drawings to save by hand.html`. The person saves each one under `Saved by hand/<hub>/<project>/<folders>/` as `<name> v<version>` (a board, schematic, or library has ` board`, ` schematic`, or ` library` after its name). Nothing about those files is written to the manifest: the page and the counts are worked out from the file names on disk each time. They are not in any entry's `files`, so no reader, check, or older-versions step touches them.

## Electronics

Electronics are off by default. Jobs accept `electronics` (boolean) and `retry_electronics`
(boolean, default false). They are exported after the designs and drawings, through Fusion's
preview electronics API, which needs Fusion from May 2026 or later. Records have kind `electronics`
and `extension` (`fbrd`, `fsch`, `flbr`, or `fprj`). Each file is opened alone, never saved, and closed.

| Type | Files written | Roles |
|---|---|---|
| Board (`.fbrd`) | `<name> v<version>.brd`, `<name> v<version> board.pdf`, `<name> v<version>.step` (the 3D board) | `brd`, `pdf`, `step` |
| Schematic (`.fsch`) | `<name> v<version>.sch`, `<name> v<version> schematic.pdf` | `sch`, `pdf` |
| Library (`.flbr`) | `<name> v<version>.lbr` | `lbr` |
| Project (`.fprj`) | nothing: `done`, no `files`, `covered` says why | none |

The PDFs are named for what they show, because a saved electronics design has a board and a schematic with one name (the role is `pdf` for both). The `.brd`, `.sch` and `.lbr` are EAGLE XML (root element `eagle`). The first file of a type is the one
that decides the result: when Fusion will not write it the entry is `failed` and tried again on the next
run. A `pdf` or `step` Fusion would not write is recorded in `format_errors` and the entry is still
`done`. On a Fusion without the electronics API the entry is `unsupported`. A `crashed` electronics file
is skipped until explicitly retried.

## Earlier versions from the account

Off by default. With `cloud_versions` (a number, or `all`) a run also exports earlier versions of each design
that the account still holds, newest first, once every design had its turn at its current version. Each is an
entry of kind `version` with the same `id` as the design and its own `version` and `date`. Its `files` (roles
`archive` and `step`) are at `Older versions/<the design's own path>/<name> v<N>.f3d` and `.step`; " (2)" follows
`v<N>` when another file has that name. There is no thumbnail, no other format, and no `references`.

These entries have status `done`, `failed`, or `skipped`, never `moved` or `removed`: `older_versions` is about
the files of a design's current version once a newer one is exported, and never touches them. A version that is in
the folder already, exported while it was the current one, gets no entry of kind `version`. In such a run
`older_versions` `delete` is `move` (recorded as `move`), so that no saved version goes before its copy from the
account is there. On Windows a path too long for Explorer gets one short folder, as for moved older versions.
They stay where they were saved when the design is moved or renamed later.

`counts.moved` counts unchanged designs relocated without exporting again.
`move_plan` journals destination facts and source/target paths before moving;
`relocate_error` records only the error type, and pending moves are retried next run.
These fields do not add manifest entries or completed-file bytes. Until the move
finishes, `files` still records the source paths; a check may report a missing
source after a partial move. The next export finishes the plan and updates the
recorded paths. Reports and bundles use those recorded paths, not planned targets.
The plan contains private names and paths and must not be copied into status output.
`move_error` is separate: it describes a failure to archive an older version's
files under `Older versions`, not a relocation of the current design.
