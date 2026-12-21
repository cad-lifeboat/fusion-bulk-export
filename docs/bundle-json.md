# JSON bundle

Run `python3 scripts/autorun.py bundle OUT --json` for one JSON object on stdout.
The [JSON Schema](bundle-json.schema.json) uses draft 2020-12. Every key is always
present. The human lines are not printed, and no names, paths, or error messages are
included. The exit status is the same as without `--json`, and an error is also one
JSON object. `--older-versions` works as in the text command.

- assemblies: assemblies with inserted designs that were looked at.
- built: .f3z files built now.
- up_to_date: .f3z files that were already up to date.
- not_built: assemblies whose .f3z could not be built.
- reasons: an object with one count for each fixed reason code in not_built. Codes:
  `no_archive`, `archive_changed`, `links_unknown`, `child_missing`,
  `child_version_missing`, `links_out_of_date`, `child_changed`, `invalid_archive`,
  `name_taken`, `edited`, `not_written`, and `other`. Only codes that happened appear.
- without_roles: of the built files, how many have no neutronRole for their links.
- previous_moved, previous_kept, previous_replaced: earlier .f3z files that a new one
  replaced, and what happened to them.
- stopped: true when the command stopped before every assembly was done.
- error: null, or a fixed code when the folder could not be used: `no_export_record`,
  `folder_busy`, `unknown_manifest`, `not_writable`, or `interrupted`.
- exit_code: the exit status of the command (0 done, also when some were not built;
  1 when the folder could not be used; 130 when interrupted).

A folder that cannot be used prints all zeros, an empty reasons object, the error code,
and exit_code 1.
