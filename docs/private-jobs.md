# Private Campaign Repo (`mail-jobs`)

Real recipient data never lives in this repository. Campaigns are stored in a
separate private repo:

```
https://github.com/IEEE-Computer-Society-Pulchowk/mail-jobs
```

Clone it into `jobs/mail-jobs`. The whole `jobs/` folder is gitignored here
(except `jobs/examples/`), so campaign data cannot leak into this public repo
by accident.

## Access

You need:

1. A GitHub account that is a member of the
   `IEEE-Computer-Society-Pulchowk` organization, with access to `mail-jobs`.
   Ask a chapter maintainer if you get a 404 — GitHub reports missing access to
   private repos as "not found".
2. An SSH key registered on that account (the steps below), or a personal
   access token if you prefer HTTPS.

## One-time setup

### 1. Create and register an SSH key

Check whether you already have one:

```bash
ls ~/.ssh/id_ed25519.pub
```

If it is missing, create it (press Enter to accept the default path; a
passphrase is recommended):

```bash
ssh-keygen -t ed25519 -C "you@example.com"
eval "$(ssh-agent -s)"
ssh-add ~/.ssh/id_ed25519
```

Copy the **public** key and add it at GitHub → **Settings → SSH and GPG keys →
New SSH key**:

```bash
cat ~/.ssh/id_ed25519.pub
```

Test the connection:

```bash
ssh -T git@github.com
```

The first time, answer `yes` to the host-key prompt. A successful test prints
`Hi <username>! You've successfully authenticated...`.

On Windows, run these commands in Git Bash. The public key is at
`%USERPROFILE%\.ssh\id_ed25519.pub`; start the agent with `eval $(ssh-agent -s)`
inside Git Bash, or enable the Windows OpenSSH Authentication Agent service.

### 2. Clone the repo

The easiest path is the setup script, which offers to clone it for you:

```bash
python setup.py
```

Manual clone (SSH):

```bash
git clone git@github.com:IEEE-Computer-Society-Pulchowk/mail-jobs.git jobs/mail-jobs
```

If SSH is not available, clone over HTTPS and authenticate with a personal
access token (GitHub does not accept account passwords here):

```bash
git clone https://github.com/IEEE-Computer-Society-Pulchowk/mail-jobs.git jobs/mail-jobs
```

Or with the GitHub CLI:

```bash
gh repo clone IEEE-Computer-Society-Pulchowk/mail-jobs jobs/mail-jobs
```

### 3. Verify

```bash
git -C jobs/mail-jobs status
ls jobs/mail-jobs
```

A clean checkout and a list of campaign folders means you are ready.

## Using it

List campaigns and run one in preview mode first:

```bash
ls jobs/mail-jobs

.venv/bin/python main.py jobs/mail-jobs/<campaign> --check
.venv/bin/python main.py jobs/mail-jobs/<campaign> --dry-run
```

`--check` verifies credentials, data source, columns, recipients and
attachments; `--dry-run` renders and prints what would be sent without
contacting anyone.

To pick up changes made by others:

```bash
git -C jobs/mail-jobs pull --ff-only
```

### Creating a campaign

Create the folder inside the private repo so its config, template and data are
versioned together:

```bash
.venv/bin/python main.py --init jobs/mail-jobs/2026/backend-101 \
  --template templates/individual
```

Then edit `config.json`, write `template.html`, and either fill `data.csv` or
point the config at a Google Sheet. Commit and push from inside the private
repo:

```bash
git -C jobs/mail-jobs add 2026/backend-101
git -C jobs/mail-jobs commit -m "Add Backend 101 announcement"
git -C jobs/mail-jobs push
```

`--init` never overwrites an existing folder; use it only for new campaigns.

### Generated files

Runs write `preview.html` and `sent.jsonl` into the campaign folder. They are
local run artifacts, not campaign sources. Add these lines to the private
repo's `.gitignore` so they are never committed:

```gitignore
preview.html
sent.jsonl
```

This matters: `sent.jsonl` is what `--resume` reads. If it is committed and
someone else clones the repo, their first `--resume` would silently skip people
you already mailed locally.

## Keeping data private

- Before committing in this repo, run `git status --short`. Nothing under
  `jobs/` should appear. If campaign data is ever staged, stop and unstage it.
- Never force-add ignored paths (`git add -f jobs/...`).
- Never paste recipient lists, spreadsheet exports or campaign folders into
  public issues, pull requests, docs, examples or chat.
- `token.json` and `credentials.json` are gitignored and must stay out of both
  repos.
- Examples under `jobs/examples/` are public fixtures. Use fake addresses there,
  never a trimmed-down real list.

## Troubleshooting

| Problem | Fix |
|---|---|
| `Permission denied (publickey)` | The key is not loaded or not on the account. Run `ssh-add -l`, `ssh -T git@github.com`, and add the public key at GitHub. |
| `Repository not found` / 404 | No access to the private repo, or a typo in the URL. Ask an org maintainer to add you. |
| `Host key verification failed` | Run `ssh -T git@github.com` once and accept GitHub's host key. |
| `destination path 'jobs/mail-jobs' already exists` | It is already cloned. Update with `git -C jobs/mail-jobs pull --ff-only`. |
| Push rejected with 403 | Your account has read-only access. Request write access. |
| HTTPS asks for a password | Use a personal access token (or `gh auth login`); account passwords are rejected. |
| `pull` reports diverged branches | You have local commits. Commit or stash your work and rebase/merge; never force-push without asking. |
