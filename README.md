# Email Mailer — IEEE CS Pulchowk SBC

Send bulk personalized or BCC emails using Google Sheets or local CSV data.
Each campaign is a folder with a `config.json`, an HTML template, and its
recipient data. Everything runs locally; mail is sent through the Gmail account
you authorize.

## Quick Start

```bash
# One-time setup (Python 3.12+, works on Windows, macOS, Linux)
python setup.py        # use python3 if you have no `python` command

# Activate the venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate

# Preview an example without sending
python main.py jobs/examples/individual --dry-run

# Or create a job interactively
python main.py --wizard
```

## Documentation

| Guide | What it covers |
|---|---|
| [Usage](docs/usage.md) | Wizard, running jobs, modes, flags, shell completion, examples |
| [Configuration](docs/configuration.md) | Config fields, templates, signatures, attachments, data sources |
| [Private jobs](docs/private-jobs.md) | Access, clone and use the private `mail-jobs` repo |
| [Authentication](docs/authentication.md) | Google Cloud OAuth setup, tokens, other accounts, troubleshooting |
| [Development](docs/development.md) | Project layout, tests, environment, completion scripts |

## License

MIT — see [LICENSE](LICENSE).

## Safety

- Run `--dry-run` (or `--preview`) before sending; the send prompt also offers a preview.
- Run `--check` before the first send on a new machine or Google account.
- If a send stops midway, rerun with `--resume` — `sent.jsonl` records who already received the mail.
- Keep recipient data in the private `mail-jobs` repo, never in this one.
