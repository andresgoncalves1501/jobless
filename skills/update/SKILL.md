---
name: update
description: >
  Updates a row of the Applications tab in the jobless jobs spreadsheet: status (e.g. Technical, Final,
  Offer, Rejected), recruiter/HR contact, notes, salary, type or other fields, picked by the row's # or the
  role/company name, and stamps the Updated date. Use for: update 2 Technical, update distru recruiter Ana
  Silva, add a note to the Elastic application, I got rejected by X, move Y to final round.
argument-hint: "<# on the Applications tab or role/company name> <what to change>"
---

# Update an application

Helper: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/jobless.py"` (below: `jobless.py`). Changes only the user's
own spreadsheet.

## Arguments

`<row> <change>`, in the user's words. Row: the `#` column of the Applications tab (`2`, `#2`), or part of
the role or company name (`distru`), or the job link. Map the change to flags:

| User says | Flag |
|---|---|
| a stage: "Technical", "final round", "got an offer", "rejected", "they cancelled" | `--status` with one of: To apply, Applied, Meet Recruiter, Meet & Greet, Exercise, Technical, Final, Offer, Rejected, Canceled |
| "recruiter Ana Silva", "HR is Kelly" | `--recruiter "Ana Silva"` |
| "note: call on Friday", "add a note ..." | `--add-note "call on Friday"` (appends a dated line, keeps earlier notes) |
| "replace the notes with ..." | `--notes "..."` |
| "salary 60k", "type hybrid 2 days", "requirements ..." | `--salary`, `--type`, `--requirements` |
| fix the role, company or link | `--role`, `--company`, `--url` |
| "score 80", "rescore it" | `--score 80`; to rescore, read the posting and use the rubric in `search-jobs` Step 6 |

Several flags can go in one call. Map loose wording to the closest stage ("first interview" → Meet
Recruiter, "take-home" → Exercise, "onsite"/"last round" → Final); if none fits, ask. Nothing to change
given: ask what to update.

## Step 1: Sync first

Run `jobless.py where` (if it fails, tell the user to run `setup-search` and stop), then steps 1-2 of
`${CLAUDE_PLUGIN_ROOT}/docs/sheet-sync.md` **Read**: `get_values` on the Applications tab and
`jobless.py sync --values`, so row numbers and edits match what the user sees in the Sheet. Stop if that fails.

## Step 2: Update the row

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/jobless.py" update "<row>" --status "Technical" [--recruiter "..."] [--add-note "..."]
```

- Exit 0: prints the row's `#`, role, company and the `before`/`after` values; Updated is set to today.
- Exit 3: no row or several rows match; nothing changed. Show the matches (`#`, role, company, status) and
  ask which one, then rerun with `#N`. Never guess.
- Exit 4: unknown status; pick the closest allowed one or ask.

To see the rows first: `jobless.py list --applications [--query <word>]`.

## Step 3: Save and confirm

Do **Save** in `docs/sheet-sync.md` with `jobless.py sheet-values --tab applications` and write the tab in
place with `update_values` (the Jobs tab is untouched).
Reply in one or two lines with what changed, e.g. "#2 Distru: Applied → Technical, recruiter Ana Silva",
and the Sheet link. For Offer, Rejected or Canceled, offer a short next step (salary research, a thank-you
note, or `search-jobs`) without pushing it.
