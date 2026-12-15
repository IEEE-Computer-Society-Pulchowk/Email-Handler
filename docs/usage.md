# Usage

## Shell Completion

Completion scripts live in `completions/` for bash, fish and zsh. They complete
job folders, `--init` / `--template` paths, and every flag.

The command must be on your `PATH` as `email-handler`, so alias it once. Point
the alias at the venv Python so it works without activating the venv first:

```bash
# bash / zsh — ~/.bashrc or ~/.zshrc
alias email-handler='/path/to/Email-Handler/.venv/bin/python /path/to/Email-Handler/main.py'
```

```fish
# fish — ~/.config/fish/config.fish
alias email-handler '/path/to/Email-Handler/.venv/bin/python /path/to/Email-Handler/main.py'
```

Then either load the script for the current shell:

```bash
eval "$(email-handler --completions bash)"   # bash
eval "$(email-handler --completions zsh)"    # zsh (after compinit)
email-handler --completions fish | source    # fish
```

or install it as a drop-in file, which the shell loads lazily and which adds
nothing to shell startup:

```bash
# bash (requires the bash-completion package)
mkdir -p ~/.local/share/bash-completion/completions
ln -sf "$PWD/completions/email-handler.bash" \
  ~/.local/share/bash-completion/completions/email-handler

# fish
mkdir -p ~/.config/fish/completions
ln -sf "$PWD/completions/email-handler.fish" \
  ~/.config/fish/completions/email-handler.fish

# zsh — the directory must be in $fpath
mkdir -p ~/.zfunc
ln -sf "$PWD/completions/_email-handler" ~/.zfunc/_email-handler
# add once in ~/.zshrc, before compinit:
#   fpath=(~/.zfunc $fpath)
```

The `--wizard` completes paths as you type: matching folders and files are
listed under the prompt, Tab opens the menu, ↑/↓ pick one, Enter accepts, or
keep typing. Piped runs (tests, scripts) fall back to plain `input()` with
readline Tab completion where available.

## Creating a New Job

The interactive wizard creates or edits a job and then offers to run it. Path
prompts list matches while you type and keep the shown default when you press
Enter:

```bash
python main.py --wizard
```

Non-interactive equivalent:

```bash
python main.py --init jobs/2026/backend-101/00-01-day-1-post-event \
  --template templates/bcc
```

After the mail fields, the wizard asks for the production data source
(`file` = CSV, `sheet` = Google Sheets) and then a test source:

| Test choice | Meaning |
|---|---|
| `none` | `--test` uses the production data |
| `file` | separate test CSV |
| `sheet` | same spreadsheet, new tab (or a Google Sheet when production is a CSV) |
| `spreadsheet` | a different spreadsheet for tests (sheet production only) |

When production is a sheet, choosing `sheet` fills `test_spreadsheet_id` with the
production ID, so you only type the test tab. With CSV production, `sheet` asks
for the test spreadsheet ID. Switching the production source removes the other
source's stale keys. The wizard then writes `use` / `test_use` so each run reads
the source you picked. Spreadsheet prompts accept either the plain ID or a full
Google Sheets link (with or without `https://`); the ID is extracted and the
`gid` fragment is ignored.

The wizard folder it creates contains `config.json`, `template.html`, and
`data.csv` (CSV jobs only). It never overwrites an existing job. Templates may
also ship extra files (for example a starter attachment); those are copied
too.

Before saving, the wizard asks for attachments:

- **Static attachments** — comma-separated paths, checked to exist in the job
  folder before it accepts them.
- **Per-row attachment columns** (`individual` mode only) — comma-separated
  column names, checked against the CSV header when the source is a CSV and
  added to `required_columns`.

Then edit `config.json` (subject, `event_name`), write the body in
`template.html`, fill `data.csv`, and:

```bash
python main.py jobs/2026/backend-101/00-01-day-1-post-event --dry-run
```

Available starters: `templates/bcc` (default), `templates/individual`,
`templates/cc_grouped` and `templates/attachments`.

## Running

```bash
# CSV: preview
python main.py jobs/examples/individual --dry-run

# CSV: send
python main.py jobs/examples/individual

# CSV: BCC mode
python main.py jobs/examples/bcc --dry-run

# CSV: cc_grouped mode (one mail per group, members Cc'd)
python main.py jobs/examples/cc-grouped --dry-run

# CSV: use test CSV
python main.py jobs/examples/csv --test --dry-run

# Sheets: preview (production sheet)
python main.py jobs/examples/sheets --dry-run

# Sheets: preview (test sheet)
python main.py jobs/examples/sheets --test --dry-run

# CSV: column_mapping (renames Name→name, Time→time for the template)
python main.py jobs/examples/mapping-csv --dry-run

# CSV: multi-column personalization (Time, Venue, Role + template_vars)
python main.py jobs/examples/personalized --dry-run

# CSV: optional blank column renders gracefully (SafeDict)
python main.py jobs/examples/optional-fields --dry-run

# CSV: static + per-row attachments
python main.py jobs/examples/attachments --dry-run

# Sheets: BCC mode (needs a real spreadsheet_id)
python main.py jobs/examples/bcc-sheets --test --dry-run
```

Before anything is sent, the run prints the sender, rendered subject, template,
mode and recipients, then asks:

```
Send these emails? [y]es / [p]review / [t]est / [N]o:
```

- `y` sends to the real recipients.
- `p` writes `preview.html` in the job folder, opens it in the browser, and asks
  again.
- `t` sends one test email to the addresses in `test_to` and asks again. The
  test mail is not logged in `sent.jsonl`, so `--resume` is unaffected.
- anything else cancels.

## Checking Readiness

```bash
python main.py jobs/... --check     # job + auth
python main.py --check              # auth only
```

Reports `credentials.json` / `token.json`, the signed-in account when the token
allows it, the data source, required columns, recipient addresses, per-row
attachments, signature and `test_to`. Exits non-zero when something blocks
sending. The minimal `gmail.send` scope cannot read the account address, so a
warning is printed instead of a mismatch check.

## Flags

- `--dry-run`: Preview without sending (CSV jobs need no auth).
- `--preview`: Write `preview.html` for the first email and exit.
- `--open`: Open the preview in a browser (requires `--preview`).
- `--check`: Readiness check; optionally takes a job folder.
- `--resume`: Skip recipients already recorded in the job's `sent.jsonl` (written
  after each successful send), so a failed run can continue without double-sending.
- `--test`: Use test data source instead of production — swaps to `test_csv_file`
  (CSV) or `test_spreadsheet_id` / `test_sheet_name` (Sheets).
- `--wizard`: Interactive job setup (create or edit, then optionally run).
- `--completions SHELL`: Print the completion script (`bash`, `fish`, `zsh`).

Blank or malformed `Email` values abort the run with row numbers; duplicate
recipients are warned about. Staged sends use `"limit": N` in `config.json`.
Template values are HTML-escaped in the body (subjects use raw values).
Failed Gmail requests (429/5xx) are retried with backoff.

## Modes

- **individual** — one personalized email per row of data.
- **bcc** — single email sent to all recipients via BCC (only the `Email`
  column is needed).
- **cc_grouped** — rows sharing a value in `group_column` form a group; each
  group gets one email (first member `To`, rest `Cc`). All members of a group
  must render the same subject/body — if a template variable differs within a
  group, the run aborts with an error naming the offending member.

## Examples

| Example | Source | Link |
|---|---|---|
| Individual | CSV | [jobs/examples/individual](../jobs/examples/individual) |
| BCC | CSV | [jobs/examples/bcc](../jobs/examples/bcc) |
| CC-grouped | CSV | [jobs/examples/cc-grouped](../jobs/examples/cc-grouped) |
| Individual | CSV (alt, w/ test CSV) | [jobs/examples/csv](../jobs/examples/csv) |
| Individual | Google Sheets | [jobs/examples/sheets](../jobs/examples/sheets) |
| BCC | Google Sheets | [jobs/examples/bcc-sheets](../jobs/examples/bcc-sheets) |
| Individual (column_mapping) | CSV | [jobs/examples/mapping-csv](../jobs/examples/mapping-csv) |
| Individual (multi-column + vars) | CSV | [jobs/examples/personalized](../jobs/examples/personalized) |
| Individual (optional blank field) | CSV | [jobs/examples/optional-fields](../jobs/examples/optional-fields) |
| Individual (static + per-row attachments) | CSV | [jobs/examples/attachments](../jobs/examples/attachments) |

CSV examples are ready to run after `python setup.py`. The Sheets example needs
a real spreadsheet ID — copy the folder and update `spreadsheet_id`.

## Safety Notes

- Always run `--dry-run` (or `--preview`) before sending for real.
- Run `--check` first if this is a new machine or a new Google account.
- At the send prompt, `p` previews (and opens the browser), `t` sends only to
  `test_to`, and anything other than `y` cancels.
- If a send stops midway, rerun with `--resume` — `sent.jsonl` in the job
  folder records who already received the mail. Delete that file to allow
  re-sending to everyone. Ctrl-C, SIGTERM and SIGHUP all stop the run the same
  way (exit code 130, no traceback), after any email already sent has been
  logged.
- Check sender details and subject in the preview output.
- Keep recipient data in the private `mail-jobs` repo, not here.
