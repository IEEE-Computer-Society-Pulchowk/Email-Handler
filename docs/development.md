# Development

## Project Layout

```
.
├── main.py                       # thin entry point → src.main:main()
├── defaults.json                 # org defaults applied to every job
├── src/                          # package
│   ├── config.py                 # Mode, SafeDict, scopes, defaults/config loading
│   ├── auth.py                   # Google OAuth (get_services)
│   ├── data.py                   # Google Sheets → DataFrame
│   ├── mailer.py                 # templating + Gmail message build/send
│   ├── ui.py                     # shared Rich console
│   └── main.py                   # CLI, job orchestration, wizard
├── completions/                  # bash, fish and zsh completion scripts
├── templates/                    # starter jobs for --init (bcc, individual, cc_grouped, attachments)
├── signatures/                   # reusable signature snippets (default, minimal)
├── docs/                         # these guides
├── AGENTS.md                     # instructions for AI agents
├── test_mailer.py                # offline checks (no network/auth)
├── requirements.txt
├── setup.py                      # one-time setup (cross-platform)
├── credentials.example.json
├── credentials.json              # your OAuth client, gitignored
├── token.json                    # generated after first auth, gitignored
└── jobs/
    ├── .gitignore                # ignores everything except examples/
    ├── examples/                 # runnable sample jobs
    └── mail-jobs/                # private campaign repo, if cloned
```

## Environment

- Python 3.12+ (pinned `numpy`/`pandas` need it)
- Install dependencies:

```bash
pip install -r requirements.txt
```

`python setup.py` creates `.venv`, installs the requirements, and offers to
clone the private job repo.

## Tests

Offline checks — no network, no auth, no emails sent. They cover templating,
column mapping, message building, HTML escaping, recipient validation, send
logs, the wizard, previews, and loading every `jobs/examples/*` config:

```bash
python test_mailer.py
```

The file also works under `pytest` if it is installed.
