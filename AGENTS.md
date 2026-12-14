# AGENTS.md

Instructions for AI agents working in this repository. Read this before editing
code or writing a campaign. Human-facing docs live in [`docs/`](docs/).

## What this project is

A small Python CLI that sends personalized, BCC, or grouped email through one
authorized Gmail account. Each job is a plain folder: `config.json`,
`template.html`, and recipient data from a CSV or Google Sheet. Jobs may also add
attachments and pick a signature.

There is no database, web UI, queue, scheduler, or background worker. Do not add
one unless the user explicitly asks.

## Safety rules (non-negotiable)

- **Never send email unless the human explicitly asks for a real send.** A run
  without `--dry-run`/`--preview` asks `y` / `p` / `t` / `n` on stdin. Never pipe
  `y` into it, bypass the prompt, or call `send_raw_message` against real Gmail
  from tests or scripts.
- Use `--dry-run`, `--preview`, or `--check` while developing. CSV previews send
  nothing and need no auth; Sheets jobs still authenticate to read.
- Never print, copy, or commit `token.json` or `credentials.json`, or paste their
  contents anywhere.
- `jobs/mail-jobs/` is a separate **private** repo containing real campaign data.
  Read only what the current task needs. Never commit, push, delete, move, or
  reformat files there unless the human asks. Never copy its data into
  `jobs/examples/`, tests, docs, or commit messages.
- Generated `preview.html` and `sent.jsonl` are local artifacts. Do not commit
  them, and do not delete `sent.jsonl` — it is what `--resume` reads.
- Check `git status` before committing. `jobs/` is gitignored; if campaign data
  ever appears as staged, stop and unstage it.
- Keep the test suite offline. No network, no Gmail, no Sheets in tests.

## Commands

Use the venv Python directly; no activation needed:

```bash
.venv/bin/python test_mailer.py                               # offline checks
.venv/bin/python -m compileall -q src main.py test_mailer.py  # syntax
.venv/bin/python main.py jobs/examples/individual --dry-run   # safe preview
.venv/bin/python main.py <job> --check                        # readiness report
.venv/bin/python main.py <job> --preview --open               # browser preview
```

Run the tests and compile check after code changes. Say what you did not run or
verify.

## Writing or editing a campaign

Real campaigns live in `jobs/mail-jobs/<campaign>/`. Drafts may live under
`jobs/<name>/`; both are gitignored here. Do not turn anything in
`jobs/examples/` into a real campaign — those folders are public fixtures.

```text
<campaign>/
├── config.json      # required
├── template.html    # required
└── data.csv         # CSV jobs only
```

Create a new one (never overwrites):

```bash
.venv/bin/python main.py --init jobs/mail-jobs/<campaign> --template templates/individual
# or templates/bcc for an announcement
```

When editing an existing campaign, read its `config.json` and `template.html`
first, keep its style, and do not touch its data unless asked.

### Choose the mode first

| Mode | Use for | Recipients |
|---|---|---|
| `individual` | personalized mail (name, role, schedule) | one per row |
| `bcc` | identical announcement to a list | one mail, all in Bcc |
| `cc_grouped` | one shared mail per group (team, paper) | first row `To`, rest `Cc` |

- `bcc` uses only `template_vars`, so `{Name}` renders empty. Do not use
  per-recipient placeholders or `limit` in this mode.
- `cc_grouped` renders every row and aborts if a group's members produce
  different subjects/bodies. Use shared `template_vars` there, not per-member
  values.

### `config.json`

[`defaults.json`](defaults.json) supplies sender identity, `mode`, signature,
org variables and image URLs. A job config only overrides what differs;
`template_vars` merge key-by-key with the job winning. Minimal individual job:

```json
{
  "subject": "{event_name} — {Name}",
  "mode": "individual",
  "required_columns": ["Name", "Email"],
  "csv_file": "data.csv",
  "template_vars": { "event_name": "Backend 101" }
}
```

Rules:

- `subject` and templates support `{placeholders}`. Subject values are raw;
  body values are HTML-escaped.
- Every placeholder must exist in a row column (after `column_mapping`),
  `template_vars`, or `defaults.json`. Missing keys silently become empty
  strings, so grep the template and subject for `{...}` and verify each one.
- `required_columns` must list every column the run needs: `Email` always, plus
  `group_column` for `cc_grouped`, plus per-row columns used in the template or
  subject.
- `limit: N` stages the first N mails (groups in `cc_grouped`); `0` means all.
- `test_to: ["you@example.com"]` enables the `[t]est` prompt.
- Sheets jobs need `spreadsheet_id` and `sheet_name`. `use` / `test_use`
  (`"file"` or `"sheet"`) select the production and test sources independently.
- Attachments: `attachments` are static files for every mail;
  `attachment_columns` are per-row paths in `individual` mode. Both are relative
  to the campaign folder, and missing files abort the run.

Full field list: [docs/configuration.md](docs/configuration.md).

### `template.html`

Start from a starter in [`templates/`](templates) and edit the body copy, not
the surrounding structure. Keep it email-safe:

- Inline styles only. No `<style>`, JavaScript, flexbox/grid, or external CSS.
- Absolute `https://` image URLs; the defaults already provide the header and
  signature logos.
- Put `{signature}` once where the signature belongs. The `signature` field picks
  `signatures/<name>/signature.html`; `""` disables it.
- Values are HTML-escaped in the body. Put markup in the template, never in CSV
  or Sheet cells.
- Missing optional fields render as empty. Avoid lines like `Dear {Name},` in
  `bcc` mode.
- Newlines inside Sheet values collapse in HTML; do not rely on them for layout.
- Check the rendered output, not only the template.

### Workflow

1. Create or locate the campaign folder.
2. Write `config.json`, then `template.html`, then the data (or sheet reference).
3. Run `--dry-run` and inspect the printed sender, subject, mode and recipient
   count. For a new template also run `--preview` and inspect `preview.html`.
4. Report to the human: rendered subject, recipient count, data source, and what
   still needs filling or approval.
5. **Do not send.** Only the human approves a real send at the `y/p/t/n` prompt.

## Development

Layout:

- `main.py` → thin entry point into `src.main:main()`
- `src/main.py` — CLI, modes, wizard, send flow, previews, checks
- `src/config.py` — defaults merge, validation, signatures, `SafeDict`
- `src/mailer.py` — templating/escaping, MIME building, retries
- `src/auth.py` — OAuth token/credentials handling
- `src/data.py` — Google Sheets → DataFrame
- `completions/`, `templates/`, `signatures/`, `docs/`, `test_mailer.py`

Conventions:

- Keep the file-based job model. No database, queue, or frontend.
- Use the standard library and already-installed packages; do not add a
  dependency for something small.
- Reuse existing helpers (`SafeDict`, `render_template`, `render_body`,
  `escape_context`, `build_raw_message`, `send_raw_message`,
  `resolve_data_source`) instead of new parallel paths.
- Terminal UI uses `rich` (`console`, panels, tables, progress) from the shared
  `src/ui.py` console. Wrap dynamic values in `Text` so `[brackets]` in
  subjects/paths render literally. Prompts use `console.input()`; path prompts
  add a prompt_toolkit completion menu on a TTY and fall back to plain
  `input()` when piped, so tests can keep patching `builtins.input`. Keep
  `--completions` output on raw `print`.
- Fail with `SystemExit("clear, actionable sentence")`, matching the surrounding
  code.
- Keep `confirm_send` as the only send confirmation and preserve `y/p/t/n`.
- Tests are offline `unittest.mock` checks using temp folders and fake services.
  Add a small test for new branches, parsing, or config rules.
- When adding a flag or config field, update all of: `src/main.py` argparse,
  `completions/*`, `docs/usage.md` or `docs/configuration.md`, and the tests.
- Keep `defaults.json` as the org-wide defaults; job configs override it.

## Docs map

- [Usage](docs/usage.md) — commands, flags, modes, shell completion
- [Configuration](docs/configuration.md) — every config field, templates, attachments
- [Authentication](docs/authentication.md) — Google Cloud OAuth setup
- [Private jobs](docs/private-jobs.md) — cloning and using `mail-jobs`
- [Development](docs/development.md) — project layout, environment, tests

## Before finishing

- `test_mailer.py` passes and `compileall` is clean for code changes.
- `git diff --check` is clean; no secrets or real recipient data were added.
- User-visible changes updated docs and completions.
- You stated what you did not run or verify.
