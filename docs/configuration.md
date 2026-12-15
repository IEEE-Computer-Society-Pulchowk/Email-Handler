# Configuration

## Defaults and Signatures

[`defaults.json`](../defaults.json) holds everything common to most emails —
sender identity, `mode`, `required_columns`, org details, header image,
signature logo. A job's `config.json` only needs to override what differs;
`template_vars` merge key-by-key (job wins). This makes a minimal job config:

```json
{
  "subject": "{event_name} | IEEE CS Pulchowk SBC",
  "csv_file": "data.csv",
  "template_vars": { "event_name": "Backend 101" }
}
```

Common variables available in `template.html` and `signature.html`:
`{organization}`, `{organization_short}`, `{chapter_name}`, `{chapter_short}`,
`{website}`, `{address}`, `{phone}`, `{contact_email}`, `{header_image_url}`,
`{signature_logo_url}`.

Signatures live in [`signatures/<name>/signature.html`](../signatures). Pick one
with `"signature": "<name>"` (default: `"default"`; bundled: `default`,
`minimal`); set `"signature": ""` to disable. Put `{signature}` in the body
where it should appear. Add another by creating
`signatures/<name>/signature.html`.

## Job Folder Structure

Each job is a folder with a `config.json` and `template.html`. Data comes from
either a CSV file or Google Sheets.

### CSV-based job

```
jobs/your-job-name/
├── config.json       # job configuration
├── template.html     # email HTML template
└── data.csv          # recipient data
```

**config.json:**

```json
{
  "subject": "Interview Schedule - {Name}",
  "mode": "individual",
  "required_columns": ["Name", "Email", "Time"],
  "template_vars": {
    "event_name": "Hiring 2026"
  },
  "csv_file": "data.csv"
}
```

Sender identity, `mode`, `required_columns`, org variables, images and
signature all come from [`defaults.json`](../defaults.json); list a field here
only to override it.

### Sheets-based job

```
jobs/your-job-name/
├── config.json       # job configuration
└── template.html     # email HTML template
```

**config.json:**

```json
{
  "sender_email": "you@example.com",
  "sender_name": "Your Name",
  "spreadsheet_id": "YOUR_SPREADSHEET_ID",
  "sheet_name": "Sheet1",
  "test_spreadsheet_id": "YOUR_TEST_SPREADSHEET_ID",
  "test_sheet_name": "TestSheet",
  "subject": "Interview Schedule - {name}",
  "mode": "individual",
  "required_columns": ["Name", "Email", "Time"],
  "column_mapping": {
    "Name": "name",
    "Time": "time"
  },
  "template_vars": {
    "organization": "IEEE Computer Society Pulchowk Student Branch Chapter"
  }
}
```

## All config fields

| Field | CSV | Sheets | Description |
|---|---|---|---|
| `sender_email` | optional | optional | From address (default: `defaults.json`) |
| `sender_name` | optional | optional | From display name (default: `defaults.json`) |
| `subject` | required | required | Subject line — supports `{placeholder}` variables |
| `mode` | optional | optional | `"individual"` (one per row), `"bcc"` (single email to all), or `"cc_grouped"` (one email per distinct value of `group_column`); default `"bcc"` |
| `group_column` | required* | required* | Column whose value groups rows; `cc_grouped` mode only — one email per group, members are Cc'd |
| `required_columns` | optional | optional | Columns that must exist in the data (default: `["Email"]`) |
| `template_vars` | optional | optional | Extra variables available in the templates; merged over the defaults |
| `signature` | optional | optional | Signature folder name under `signatures/`; default `"default"`, `""` disables it |
| `limit` | optional | optional | Max emails per run (groups, in `cc_grouped`); default `0` = all. Not allowed in `bcc` |
| `column_mapping` | — | optional | Rename sheet columns for template use (`"Name"` → `"name"`) |
| `attachments` | optional | optional | List of static files attached to **every** email (paths relative to the job folder) |
| `attachment_columns` | optional | optional | List of column names whose cell holds a per-row file path (relative to the job folder); `individual` mode only, blank cells are skipped |
| `cc` | optional | optional | Extra addresses CC'd on **every** email (e.g. a collaborating club) |
| `bcc` | optional | optional | Extra addresses BCC'd on **every** email (in addition to the data recipients in `bcc` mode) |
| `test_to` | optional | optional | Addresses for the `[t]est` prompt; default `[]` (disabled) |
| `csv_file` | required | — | Path to the CSV file (relative to the job folder) |
| `test_csv_file` | optional | — | Test CSV file used when `--test` is passed (defaults to `csv_file`) |
| `spreadsheet_id` | — | required | Google Sheet ID from the sheet URL |
| `sheet_name` | — | required | Sheet tab name |
| `test_spreadsheet_id` | — | optional | Test sheet ID (used with `--test` flag) |
| `test_sheet_name` | — | optional | Test sheet tab name (used with `--test` flag) |
| `use` | optional | optional | Production source kind: `"file"` (uses `csv_file`) or `"sheet"` (uses `spreadsheet_id`/`sheet_name`); auto-detected if omitted |
| `test_use` | optional | optional | Test source kind: `"file"` (uses `test_csv_file`) or `"sheet"` (uses `test_spreadsheet_id`/`test_sheet_name`); auto-detected if omitted |

```json
{
  "sender_email": "you@example.com",
  "sender_name": "Your Name",
  "subject": "Interview Schedule - {name}",
  "mode": "cc_grouped",
  "group_column": "Paper",
  "use": "sheet",
  "test_use": "file",
  "spreadsheet_id": "YOUR_SPREADSHEET_ID",
  "sheet_name": "RPSTATIC",
  "test_csv_file": "test.csv",
  "required_columns": ["Email", "Paper"],
  "cc": ["collab-club@example.com"]
}
```

`use`/`test_use` control which source each run reads. Production (`no --test`)
and test (`--test`) are independent: either may be a file or a sheet. When
omitted, the kind is auto-detected from whichever `csv_file`/`spreadsheet_id`
fields exist.

## template.html

Use `{placeholder}` values that match CSV/Sheet column names (after
`column_mapping`, if any), keys in `template_vars`, or defaults from
`defaults.json`:

```html
<img src="{header_image_url}" alt="{organization}" style="width: 100%" />
<p>Dear {name},</p>
<p>Your session is at {time}.</p>
{signature}
```

`{signature}` expands the chosen `signatures/<name>/signature.html`. The
starter templates in [`templates/`](../templates) already wire up the header
image and signature; the old example jobs keep their hardcoded markup so they
still run unchanged.

## Attachments

Two optional, combinable fields (use either, both, or several of each):

```json
{
  "attachments": ["flyer.pdf"],
  "attachment_columns": ["Certificate"]
}
```

- `attachments` — static files sent with every email (every mode).
- `attachment_columns` — for `individual` mode, each listed column holds a file
  path for that row; blank cells are skipped. Paths are relative to the job
  folder. Missing files are reported up front (caught by `--dry-run`).

The interactive wizard asks for both, re-asking until static paths exist and
checking per-row columns against the CSV header. `templates/attachments` is a
starter with one static file and one per-row column.

See [jobs/examples/attachments](../jobs/examples/attachments) for both at once.

## Test recipients

Set `test_to` (in `defaults.json` for every job, or in a job's `config.json`) to
a list of addresses:

```json
{
  "test_to": ["you@example.com", "maintainer@example.com"]
}
```

At the send prompt, `t` sends the first rendered message of the run to that
list (first address `To`, the rest `Bcc`) and asks again. It never contacts the
real recipients and never appends to `sent.jsonl`, so `--resume` is unaffected.

## data.csv

For CSV-based jobs, a file with headers matching `required_columns`:

```csv
Name,Email,Time
Alice Sharma,alice@example.com,10:00 AM
Bob Gurung,bob@example.com,11:30 AM
```

## Private job data

Real campaign data lives in the **private** repo:

```
https://github.com/IEEE-Computer-Society-Pulchowk/mail-jobs
```

Clone it into `jobs/mail-jobs` (the `jobs/` folder is gitignored so nothing
leaks). `python setup.py` offers to do this, or clone manually:

```bash
git clone git@github.com:IEEE-Computer-Society-Pulchowk/mail-jobs.git jobs/mail-jobs
```

Then run:

```bash
python main.py jobs/mail-jobs/my-campaign --dry-run
```

See [Private jobs](private-jobs.md) for access requests, SSH key setup, HTTPS
fallback, adding campaigns, generated files and troubleshooting.
