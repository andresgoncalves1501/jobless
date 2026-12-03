# Daily Job Search Config

Read by the jobless `search-jobs` skill. This copy lives in your private data folder and is filled in
by the `setup-search` skill; you can also edit it by hand. Each `- item` under a `##` heading is one
entry; lines that don't start with `- ` are ignored. Matching is case-insensitive substring on the job
**title** unless noted.

Fit scoring also uses `profile.md` in this folder (written by the `setup-profile` skill).

## Lookback hours

How far back a search looks. Hours (`24`), days (`7d`), weeks (`2w`), months (`1mo`), or `any` for
no time limit. Last month (`1mo`) when left unset. `search-jobs 48h` overrides it for one run.

- 1mo

## Title keywords

Required. A job is kept only if its title contains at least one of these. For "who's hiring" threads,
a comment is kept if its text contains one. Examples: `frontend`, `product engineer`, `data analyst`.

## Exclude title words

A job is dropped if its title contains any of these. Examples: `intern`, `junior`, `manager`.

## Allowed locations

For company boards (Greenhouse / Lever / Ashby) and Himalayas/Landing.jobs, a job is kept if its
location contains one of these, or is empty. Leave empty to keep every location.
Examples: `remote`, `worldwide`, `europe`, `berlin`.

## Excluded locations

Dropped even if an allowed word also matches (e.g. "Remote (West Coast)").
Examples: `us only`, `canada only`.

## Salary floor (for fit scoring, not filtering)

Optional. Example lines: `Home-country company: <amount>/yr`, `US company: <amount>/yr`.

## Sources

Set a line to `off` to skip that source.

- linkedin: on        (Playwright browser, signed in once)
- jobgether: on       (Playwright browser)
- greenhouse: on      (public API, watchlist below)
- lever: on           (public API, watchlist below)
- ashby: on           (public API, watchlist below)
- himalayas: on       (public API, remote jobs)
- himalayas_matches: on (Playwright browser, signed in to Himalayas: himalayas.app/jobs/matches)
- remotive: on        (public API, remote jobs; listings arrive ~24h late)
- landingjobs: on     (public API, Portugal tech)
- hn_hiring: on       (Hacker News "Who is hiring?", monthly thread)
- devpt_hiring: on    (r/devpt "Quem está a contratar?", monthly; browser fallback when Reddit blocks)
- lobsters_hiring: on (Lobsters "Who's hiring? Qn", quarterly; the thread daily.dev reposts)

## API search terms

Terms sent to Himalayas and Remotive search (results are still filtered by Title keywords). The
title keywords are used when this is empty.

## LinkedIn searches

Each line becomes one LinkedIn search, filtered by the lookback (`f_TPR=r<seconds>`, e.g. `r2592000` for
a month; no filter for `any`). Format: `keywords | location | remote-only (yes/no)`.
Example: `Frontend Engineer React | European Union | yes`.

## Jobgether searches

One search term per line. Example: `frontend engineer`.

## Greenhouse boards

Board token = the slug in `job-boards.greenhouse.io/<token>`. Example: `vercel`.

## Lever boards

Slug = the part in `jobs.lever.co/<slug>`.

## Ashby boards

Slug = the part in `jobs.ashbyhq.com/<slug>`. Example: `linear`.
