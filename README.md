# jobless

A Claude Code plugin for the job hunt.

| Skill | What it does |
|---|---|
| `jobless:setup-search` | Picks where your personal data lives, which browser Playwright uses, and interviews you to build your search config |
| `jobless:setup-profile` | Interview that builds your work-history `profile.md` |
| `jobless:search-jobs` | Jobs matching your config (within your chosen lookback, last month by default), scored 0-100 against your profile and saved to a spreadsheet in Google Drive |
| `jobless:list-jobs` | Lists the roles in your jobs spreadsheet, best match first, with filters (min score, remote/hybrid, keyword, date added) |
| `jobless:apply` | `apply 3`, `apply distru` or `apply <link>`: moves a role from the Jobs tab to the Applications tab as Applied (or adds one from a link that isn't on the Jobs tab, read from the posting), and keeps it out of later searches |
| `jobless:update` | `update 2 Technical`, `update distru recruiter Ana Silva`, `update 1 note: call Friday`: changes a row of the Applications tab and stamps its date |
| `jobless:write-cover-letter` | Honest 250-350 word cover letter from your resume + profile |

## Install

```bash
claude plugin marketplace add ~/Documents/github/jobless   # or <github-user>/jobless once pushed
claude plugin install jobless@jobless
```

Then run `/jobless:setup-search` in Claude Code.

Requires Python 3 and Node (for `npx`, which runs the Playwright MCP).

## Your data

Nothing personal is committed. `setup-search` asks where to keep it:

- `data/` inside this repo (listed in `.gitignore`), or
- any folder you choose (e.g. `~/.jobless/data`)

The choice is saved in `~/.config/jobless/config.json`. The folder holds:

- `job-search-config.md` - roles, keywords, locations, salary floors, sources, company watchlists (template in `templates/`)
- `profile.md` - from `setup-profile`
- `seen_jobs.json` - so `search-jobs` only shows new postings
- `tracker.json` and `jobless-jobs.xlsx` (local copy) - every scored posting from the last 60 days, sorted by match score
- `applications.json` - local copy of the spreadsheet's Applications tab
- `drive.json` - ids of the `jobless` folder and Google Sheet in your Drive
- `sheet_state.json` - how many rows jobless last wrote to each tab

## Spreadsheet

Each run scores postings against `profile.md`: tech stack (40), location (25), seniority (20) and soft
skills (15), with a one-line note on the score. The results live in a native Google Sheet, `jobless-jobs`,
in a `jobless` folder in your Google Drive. jobless reads and writes its rows in place through the Google
Sheets connector (the Google Drive connector only creates it once), so the link never changes.
The **Jobs** tab is rewritten every run (numbered in its `#` column), so edits there are overwritten. The **Applications** tab is yours (each role keeps its match score):
track each application's recruiter, status (dropdown: To apply, Applied, Meet Recruiter, Meet & Greet,
Exercise, Technical, Final, Offer, Rejected, Canceled) and notes. Before every change jobless reads that
tab back and keeps it as you left it; if the read fails it writes nothing. Without the Sheets connector the
results stay in `jobless-jobs.xlsx` in your data folder. See `docs/sheet-sync.md`.

## Browser (Playwright)

`.mcp.json` starts [`@playwright/mcp`](https://github.com/microsoft/playwright-mcp) with the browser in
`JOBLESS_BROWSER` (`chrome` by default; also `firefox`, `msedge`, `webkit`) and a persistent profile in
`~/.jobless/<browser>-profile`. `setup-search` asks which one and saves it in `~/.claude/settings.json`
under `env`; restart Claude Code after changing it. It is a separate profile, not your everyday browser:
sign in to LinkedIn there once and the session is kept. Claude never types your passwords.

LinkedIn's user agreement prohibits automated access. `search-jobs` reads one results page per search
and never clicks anything, but use it knowing the risk to your account. Set `linkedin: off` in your
config to skip it.

## Sources

| Source | Access |
|---|---|
| LinkedIn, Jobgether | Playwright browser (signed in) |
| Himalayas matches | Playwright browser, signed in to Himalayas: the roles on himalayas.app/jobs/matches |
| Greenhouse, Lever, Ashby | Public per-company APIs - add company slugs to your config |
| Himalayas, Remotive | Public remote-jobs APIs (Remotive lags ~24h) |
| Landing.jobs | Public API, Portugal tech |
| Hacker News "Who is hiring?" | Monthly thread, found via the HN Algolia API |
| Lobsters "Who's hiring? Qn" | Quarterly thread (the one daily.dev reposts), Lobsters JSON |
| r/devpt "Quem está a contratar?" | Monthly thread; Reddit usually blocks plain HTTP, so it is read in the Playwright browser (skipped if that fails) |

Helper: `scripts/jobless.py` (`where`, `init`, `fetch`, `threads`, `new`, `store`, `track`, `list`, `sync`, `sheet-values`, `apply`, `update`), stdlib only.

## License

[MIT](LICENSE)
