---
name: setup-search
description: >
  Sets up the jobless job search: picks where personal data lives (a gitignored data/ folder in the
  jobless repo, or any folder), chooses the browser Playwright drives (default Chrome), interviews the
  user about roles, skills, companies, locations and job boards, and writes job-search-config.md.
  Use for: set up jobless, set up my job search, change search roles, change browser, where is my job
  data, or when another jobless skill reports it is not set up. Accepts `--section data|browser|search`.
---

# jobless: setup-search

Helper: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/jobless.py"` (below: `jobless.py`).

With `--section <name>`, run only that step and finish. Otherwise run all steps in order.

## Step 1: Data folder (`data`)

Run `jobless.py where`. If it prints a folder, say where the data is and ask whether to keep it
or move it. Keep → go to Step 2.

The data folder holds `job-search-config.md`, `profile.md` and `seen_jobs.json`. It is personal and
must never be committed. Ask with AskUserQuestion:

- **Inside the jobless repo** - a `data/` folder in the user's jobless git clone; `data/` is in the
  repo's `.gitignore`. If `${CLAUDE_PLUGIN_ROOT}` contains `.git`, it is the clone; otherwise (marketplace
  cache, replaced on every update) ask for the clone path. Never put data under `~/.claude/plugins/`.
- **Somewhere else** - a folder the user names (suggest `~/.jobless/data`).

Then run `jobless.py init --dir "<folder>"`. It creates the folder, copies the config template (never
over an existing config), creates `seen_jobs.json`, and saves the location in `~/.config/jobless/config.json`.
If it warns the folder is inside a git repo and not ignored, offer to add it to that repo's `.gitignore`.
If the user has a config elsewhere (e.g. `search-job/job-search-config.md`), offer to copy it in.

## Step 2: Browser (`browser`)

LinkedIn and Jobgether are read through the plugin's Playwright MCP, which drives its own browser
profile at `~/.jobless/<browser>-profile`, separate from the user's everyday browser.

Ask with AskUserQuestion which browser Playwright should use:

- **Default (Chrome)** - Google Chrome
- **Firefox**
- **Microsoft Edge** (`msedge`)
- **WebKit** (Safari's engine)

Default means Chrome. The value is one of `chrome`, `firefox`, `msedge`, `webkit`.

The plugin's `.mcp.json` reads it from the `JOBLESS_BROWSER` environment variable (unset = `chrome`).
To save the choice, set `env.JOBLESS_BROWSER` in `~/.claude/settings.json` - show the user the exact
change and get a yes before editing; for Chrome you may simply leave it unset. Merge into the existing
JSON; never overwrite other keys.

Install the browser for Playwright (Chrome and Edge use the system install if present):

```bash
npx -y -p @playwright/mcp@0.0.85 playwright install <browser>
```

Tell the user the new browser takes effect after restarting Claude Code (MCP servers start with the session).

**Sign-in** (only if the Playwright tools are already running with the chosen browser, otherwise tell the
user to do this after the restart, or run `setup-search --section browser` again then): navigate to
`https://www.linkedin.com/login`, and ask the user to sign in **themselves** in the window that opens.
Never type credentials, codes or passwords. Repeat for `https://jobgether.com` if they have an account.
Sessions persist in the profile.

## Step 3: Search configuration (`search`)

Interview the user, then write the answers into `<data>/job-search-config.md`. Read the current config
first and show what is already there, so the user edits rather than starts over. A fresh config from
the template is blank apart from the sources and lookback: every list comes from this interview, and
search-jobs refuses to run without title keywords. If `<data>/profile.md` exists, read it and propose
answers from it.

Ask about:

- **The work, then the titles.** Titles for the same work vary across companies and markets. Ask about the
  function first: "What kind of work do you want to be doing day to day?" Then turn it into 3-8 concrete
  titles to search for. → `## Title keywords` (lowercase fragments, e.g. `frontend`, `product engineer`)
  and the keyword part of `## LinkedIn searches` / `## Jobgether searches`.
- **Seniority and exclusions.** Which levels and kinds of roles to drop (junior, staff, mobile, a
  language they don't work in...). → `## Exclude title words`.
- **Key skills as search terms.** "Which of your skills are most likely to appear in postings?" Pick 3-5
  distinctive, searchable ones. → `## API search terms`, and added to LinkedIn search keywords.
- **Target companies (optional).** "Any companies you'd like to watch for openings?" For each, find
  which ATS hosts its careers page and check the board answers:
  `https://boards-api.greenhouse.io/v1/boards/<slug>/jobs`, `https://api.lever.co/v0/postings/<slug>?mode=json`,
  `https://api.ashbyhq.com/posting-api/job-board/<slug>`. Add only slugs that return 200 to
  `## Greenhouse boards` / `## Lever boards` / `## Ashby boards`; list the others as not covered.
- **Geography.** "Which cities or regions? How far will you commute? Remote from where?" Sort into
  ideal / acceptable / too far. → `## Allowed locations`, `## Excluded locations`, the location and
  remote columns of `## LinkedIn searches`.
- **Salary floor (optional).** → `## Salary floor` (used for fit rating, never for filtering).
- **Job boards.** "Which job boards do you use?" Map them to `## Sources` (linkedin, jobgether,
  greenhouse, lever, ashby, himalayas, himalayas_matches, remotive, landingjobs, hn_hiring, devpt_hiring, lobsters_hiring) and turn off the ones they don't want.
  For a board jobless doesn't cover, say so, and offer to look up whether it has a public API or RSS feed
  for a later addition.
- **Lookback.** "How far back should each search look?" Ask with AskUserQuestion: **Last month
  (default)**, **Last week**, **Last 24 hours**, **Any time** (custom values like `48h` or `2w` via Other).
  If the user skips it or gives no answer, use the last month. → `## Lookback hours` (`1mo`, `1w`, `24`, `any`).

**Also suggest roles the user may not have considered**, based on their skills. For example:
- Strong frontend plus product sense → "Product Engineer" or "Design Engineer"
- Built LLM features or MCP servers → "AI Engineer (application layer)" or "Forward Deployed Engineer"
- Tech skills plus customer contact → "Solutions Engineer"
- Leads people or projects alongside coding → "Tech Lead"

Show the finished config as a diff of what changed and get a yes before writing it.

## Step 4: Done

Summarise: data folder (and whether it is gitignored), browser (and whether a restart is needed),
signed-in sites, config highlights, profile status. Next steps: `setup-profile` if there is no
`profile.md`, then `search-jobs`.
