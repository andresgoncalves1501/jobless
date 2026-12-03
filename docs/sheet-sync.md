# Reading and saving the jobs Google Sheet

Shared by the jobless skills that read or change the spreadsheet (`search-jobs`, `list-jobs`, `apply`, `update`).
Helper: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/jobless.py"` (below: `jobless.py`).

The spreadsheet is a native Google Sheet named `jobless-jobs` in the `jobless` folder of the user's Drive.
Its ids live in `<data>/drive.json`: `{"folder_id": ..., "sheet_id": ..., "xlsx_id": ...}` (`xlsx_id` is the
old .xlsx it was converted from, kept until the user removes it). It has two tabs:

- **Jobs**: scored postings, rewritten in place from `<data>/tracker.json` on every save (A1:M). Edits typed
  there are not kept.
- **Applications**: the user's own process tracker (A1:L: #, Score, Role, Company, Recruiter/HR,
  Requirements, Type, Salary, Status, Link, Notes, Updated). The user edits it in Sheets, so it is read back
  before every change. Score has the same colours as on Jobs, Status (column I) has a dropdown and colours,
  and column N holds a status legend; all of that is formatting on the Sheet and is never rewritten.

Rows are read and written with the **Google Sheets connector** (`get_values`, `update_values`). The file
is never replaced. The Google Drive connector is only used to find the folder and to create the Sheet once.

## Read (pull the user's edits)

1. Read `<data>/drive.json`. No `sheet_id`: do **Create or convert** below first.
2. `get_values` on the Sheet (`sheet_id`) with range `Applications!A1:L`. Save the result as JSON to
   `$TMPDIR/jobless-apps.json` and run `jobless.py sync --values $TMPDIR/jobless-apps.json`. This replaces
   `<data>/applications.json` with the tab as the user left it. If it prints `"needs_score_column": true`,
   do **Add the Score column** below before writing anything to the Sheet.
3. **If the read or `sync` fails, stop: write nothing to the Sheet**, and tell the user, so nothing they typed
   is lost. If the Sheet is gone (deleted by the user), say so and offer **Create or convert**.

For listing only, `get_values` on `Jobs!A1:M` (or `Applications!A1:L`), save it, and pass it to
`jobless.py list --values <file>` (add `--applications` for that tab).

## Save (write rows in place)

1. Pull first (**Read** above), then make the change locally (`jobless.py apply ...`, `jobless.py update ...`,
   `jobless.py track --results ...`).
2. `jobless.py sheet-values --tab jobs|applications|both --out $TMPDIR/jobless-values.json`. Each tab in that
   file has a `range` (for example `Jobs!A1:M42`) and its `values`, padded with blank rows over rows left from
   the last write. `search-jobs` writes `both` (the Jobs tab leaves out roles that are in Applications);
   `apply` writes `both`; `update` writes `applications`.
3. For each tab, `update_values` on the Sheet with that `range` and those `values`. Prefer the connector's
   "user entered" input mode so links become clickable and scores stay numbers.
4. If the Sheet runs out of rows (over 1000 jobs), add rows with `insert_dimension` first.
5. Give the user the link: `https://docs.google.com/spreadsheets/d/<sheet_id>/edit`.

No Google Sheets connector: keep the local `<data>/jobless-jobs.xlsx` (`track` still writes it), give its
path, and tell the user to connect Google Sheets. Never fall back to uploading a new file.

## Add the Score column (once, for a Sheet made before 0.15.0)

Older Sheets have no Score column on Applications. Writing the new layout over them would shift every
column away from its dropdown and colours, so first:

1. `get_spreadsheet` on `sheet_id` to find the Applications tab's numeric `sheetId`.
2. `insert_dimension` on that tab: columns, start index 1, end index 2 (a new empty column B). Sheets moves
   the Status dropdown, its colours and the legend one column right with the data.
3. `update_spreadsheet` with three `addConditionalFormatRule` requests on that tab, range B2:B1000
   (`startRowIndex` 1, `endRowIndex` 1000, `startColumnIndex` 1, `endColumnIndex` 2), each a
   `CUSTOM_FORMULA` boolean rule with a bold format and background:
   `=AND(ISNUMBER(B2),B2>=75)` green `#B7E1CD`, `=AND(ISNUMBER(B2),B2>=55,B2<75)` yellow `#FCE8B2`,
   `=AND(ISNUMBER(B2),B2<55)` red `#F4C7C3`.
4. Then continue with **Save**; `sheet-values --tab applications` (or `both`) fills the column.

If any of this fails, write nothing and tell the user.

## Create or convert (once)

1. Find or create the `jobless` folder (Drive `create_file`, `contentMimeType`
   `application/vnd.google-apps.folder`), saved as `folder_id`.
2. If `drive.json` has an old `file_id` (an .xlsx from before), download it with `download_file_content`
   and run `jobless.py sync --xlsx <path>` so the user's Applications edits are kept. Stop if that fails.
3. `jobless.py track`, then Drive `create_file` with `title` `jobless-jobs`, `parentId` the folder,
   `contentMimeType` `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, `base64Content`
   `sha256:<sha256>:<xlsx path>` from `track`'s output, and **without** `disableConversionToGoogleType`, so
   Drive converts it into a native Google Sheet with both tabs, the dropdown and colours.
4. Save the new id as `sheet_id` (and an old `file_id` as `xlsx_id`) in `drive.json`, then
   `jobless.py sheet-values --tab both` once to record the row counts.
5. Do not trash the old .xlsx: tell the user it is still there and ask before removing it.
