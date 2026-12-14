import argparse
import glob
import json
import os
import re
import shutil
import webbrowser
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd
from googleapiclient.errors import HttpError

from .auth import CREDENTIALS_FILE, TOKEN_FILE, get_services
from .config import PROJECT_ROOT, SIGNATURES_DIR, Mode, load_defaults, load_job_config
from .data import fetch_sheet_dataframe
from .mailer import (
    apply_column_mapping,
    build_raw_message,
    escape_context,
    load_html_template,
    preview_recipients,
    render_body,
    render_template,
    send_raw_message,
)

TEMPLATES_DIR = PROJECT_ROOT / "templates"
COMPLETIONS_DIR = PROJECT_ROOT / "completions"
COMPLETION_FILES = {
    "bash": "email-handler.bash",
    "fish": "email-handler.fish",
    "zsh": "_email-handler",
}
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
SPREADSHEET_URL_RE = re.compile(r"spreadsheets/d/([A-Za-z0-9_-]+)")


def parse_spreadsheet_id(value):
    """Accept a plain ID or a Google Sheets link (with or without https://)."""
    match = SPREADSHEET_URL_RE.search(value)
    return match.group(1) if match else value


def ensure_columns(df, required):
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise SystemExit(f"Missing columns in sheet: {', '.join(missing)}")


def validate_recipients(df):
    """Normalize Email values; abort on blank/malformed, warn on duplicates."""
    emails, bad = [], []
    for i, value in enumerate(df["Email"]):
        email = value.strip() if isinstance(value, str) else ""
        if not EMAIL_RE.fullmatch(email):
            bad.append((i + 2, value))
        emails.append(email)
    if bad:
        rows = "\n".join(f"  row {row}: {value!r}" for row, value in bad)
        raise SystemExit(f"Invalid recipient email(s):\n{rows}")
    counts = Counter(e.lower() for e in emails)
    dupes = sorted(e for e in emails if counts[e.lower()] > 1)
    if dupes:
        print(f"Warning: duplicate recipient(s): {', '.join(dupes)}")
    df["Email"] = emails


def apply_limit(job, df):
    """Cap this run to config 'limit' (0 = all); cc_grouped counts groups."""
    limit = job.get("limit", 0)
    if not limit:
        return df
    if job["mode"] == Mode.BCC.value:
        raise SystemExit("'limit' does not apply to bcc (one email to all recipients)")
    if job["mode"] == Mode.CC_GROUPED.value:
        groups = df[job["group_column"]].map(lambda v: v if pd.notna(v) else "")
        keep = list(dict.fromkeys(groups.tolist()))[:limit]
        return df[groups.isin(keep)]
    return df.head(limit)


def sent_log_path(job):
    return Path(job["job_folder"]) / "sent.jsonl"


def load_sent_emails(job):
    """Recipients already logged as sent, for --resume."""
    path = sent_log_path(job)
    if not path.exists():
        return set()
    emails = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            raise SystemExit(f"Corrupt sent log {path}, line {line_no}")
        emails.update(e.lower() for e in entry.get("recipients", []))
    return emails


def log_sent(job, recipients, subject, response):
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "mode": job["mode"],
        "recipients": recipients,
        "subject": subject,
        "message_id": response.get("id") if isinstance(response, dict) else None,
    }
    with open(sent_log_path(job), "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")


def confirm_send(job, df, sender_email, sender_name, gmail_service=None):
    """Loop until send/cancel; p previews, t sends only to config test_to."""
    while True:
        answer = input(
            "Send these emails? [y]es / [p]review / [t]est / [N]o: "
        ).strip().lower()
        if answer in ("y", "yes"):
            return True
        if answer in ("p", "preview"):
            write_preview(job, df, open_browser=True)
            continue
        if answer in ("t", "test"):
            if not job.get("test_to"):
                print(
                    "No test_to addresses configured — add them to defaults.json "
                    "or this job's config.json."
                )
                continue
            if gmail_service is None:
                gmail_service, _ = get_services()
            try:
                send_test(gmail_service, job, df, sender_email, sender_name)
            except Exception as e:
                print(f"Test send failed: {e}")
            continue
        print("Aborted by user.")
        return False


def render_first_message(job, df):
    """Subject, body and attachments for the first mail this run would send."""
    base = job.get("template_vars", {})
    template = load_html_template(job["template_file"])
    if job["mode"] == Mode.BCC.value:
        return (
            render_template(job["subject"], base),
            render_body(template, escape_context(base), job["signature_template"]),
            job["attachments"],
        )
    if job["mode"] == Mode.CC_GROUPED.value:
        group = plan_cc_grouped(job, df)[0]
        return group["subject"], group["body"], job["attachments"]
    row = df.iloc[0]
    context = {
        **base,
        **apply_column_mapping(row.to_dict(), job.get("column_mapping", {})),
    }
    return (
        render_template(job["subject"], context),
        render_body(template, escape_context(context), job["signature_template"]),
        row_attachment_paths(job, row),
    )


def send_test(gmail_service, job, df, sender_email, sender_name):
    """Send the first rendered mail to test_to only; never logged for --resume."""
    subject, body, attachments = render_first_message(job, df)
    recipients = job["test_to"]
    raw = build_raw_message(
        f"{sender_name} <{sender_email}>",
        recipients[0],
        subject,
        body,
        bcc=recipients[1:],
        attachments=attachments,
    )
    send_raw_message(gmail_service, raw)
    print(
        f"Test email sent to {', '.join(recipients)}; real recipients were not contacted."
    )


def open_in_browser(path):
    try:
        opened = webbrowser.open(Path(path).resolve().as_uri())
    except Exception:
        opened = False
    if not opened:
        print(f"Could not open a browser; open it manually: {path}")


def write_preview(job, df, open_browser=False):
    """Write job-folder/preview.html for the first email this run would send."""
    body = render_first_message(job, df)[1]
    path = Path(job["job_folder"]) / "preview.html"
    path.write_text(body, encoding="utf-8")
    print(f"Preview written: {path}")
    if open_browser:
        open_in_browser(path)


def row_attachment_paths(job, row):
    """Static + dynamic (per-row column) attachment paths for one row.

    Blank/NaN dynamic cells are skipped; a named-but-missing file raises.
    """
    paths = list(job["attachments"])
    for col in job["attachment_columns"]:
        val = row.get(col)
        if val is None or pd.isna(val) or str(val).strip() == "":
            continue
        path = Path(job["job_folder"]) / str(val).strip()
        if not path.exists():
            raise SystemExit(
                f"Attachment not found for {row.get('Email', '?')}: {path}"
            )
        paths.append(str(path))
    return paths


def send_bcc(gmail_service, job, df, sender_email, sender_name):
    recipients = df["Email"].dropna().unique().tolist()
    if not recipients:
        print("No BCC recipients found.")
        return

    html_template = load_html_template(job["template_file"])
    context = job.get("template_vars", {})
    html_body = render_body(
        html_template, escape_context(context), job["signature_template"]
    )
    subject = render_template(job["subject"], context)

    sender_header = f"{sender_name} <{sender_email}>"
    # static only; per-row makes no sense for BCC
    print(f"Sending one BCC email to {len(recipients)} recipients...")
    raw = build_raw_message(
        sender_header,
        sender_email,
        subject,
        html_body,
        bcc=recipients + job["bcc"],
        cc=job["cc"],
        attachments=job["attachments"],
    )
    response = send_raw_message(gmail_service, raw)
    log_sent(job, recipients, subject, response)
    print(f"Sent one BCC email to {len(recipients)} recipients.")


def send_individual(gmail_service, job, df, sender_email, sender_name):
    html_template = load_html_template(job["template_file"])
    column_mapping = job.get("column_mapping", {})
    sender_header = f"{sender_name} <{sender_email}>"
    total = len(df)

    for i, (_, row) in enumerate(df.iterrows(), 1):
        mapped_data = apply_column_mapping(row.to_dict(), column_mapping)
        context = {**job.get("template_vars", {}), **mapped_data}
        subject = render_template(job["subject"], context)
        html_body = render_body(
            html_template, escape_context(context), job["signature_template"]
        )

        attachments = row_attachment_paths(job, row)
        print(
            f"Sending {i}/{total} — {row.get('Name', '(no name)')} ({row['Email']})"
        )
        raw = build_raw_message(
            sender_header, row["Email"], subject, html_body, cc=job["cc"], bcc=job["bcc"],
            attachments=attachments,
        )
        response = send_raw_message(gmail_service, raw)
        log_sent(job, [row["Email"]], subject, response)

    print(f"Total emails sent: {len(df)}")


def render_group_mail(job, html_template, rows):
    """One cc_grouped mail per group → (subject, body, to, cc).

    Every member shares a single email, so their rendered subject+body must be
    identical; a group whose members differ (e.g. a per-member template var)
    is a config error, not a silently-personalized mail.
    """
    column_mapping = job.get("column_mapping", {})
    base = job.get("template_vars", {})
    rendered = []
    for r in rows:
        context = {**base, **apply_column_mapping(r.to_dict(), column_mapping)}
        rendered.append(
            (
                render_body(
                    html_template,
                    escape_context(context),
                    job.get("signature_template", ""),
                ),
                render_template(job["subject"], context),
                r,
            )
        )
    body, subject, first = rendered[0]
    group_val = first[job["group_column"]]
    for html, subj, row in rendered[1:]:
        if (html, subj) != (body, subject):
            raise SystemExit(
                f"cc_grouped: template differs for {row.get('Name', row['Email'])} "
                f"({row['Email']}) in group '{group_val}'. Members of a group must "
                "share the same template values."
            )
    emails = [r["Email"] for r in rows]
    return subject, body, emails[0], emails[1:]


def plan_cc_grouped(job, df):
    """Return one mail per group: renders every group's subject/body and
    validates the template variables (SystemExit on any mismatch).

    Called both for the preview (dry-run) and before sending, so a group whose
    members differ aborts before any email goes out.
    """
    html_template = load_html_template(job["template_file"])
    groups = {}
    key_order = []
    for _, row in df.iterrows():
        key = row[job["group_column"]]
        key = key if pd.notna(key) else ""
        if key not in groups:
            key_order.append(key)
        groups.setdefault(key, []).append(row)

    planned = []
    for key in key_order:
        rows = groups[key]
        subject, body, to, cc_emails = render_group_mail(job, html_template, rows)
        emails = [to, *cc_emails]
        planned.append(
            {
                "key": key,
                "subject": subject,
                "body": body,
                "to": to,
                "cc": cc_emails,
                "emails": emails,
            }
        )
    return planned


def preview_cc_groups(planned):
    print(f"Groups: {len(planned)}")
    for g in planned:
        print(f"  '{g['key']}': {len(g['emails'])} recipients — {', '.join(g['emails'])}")


def send_cc_grouped(gmail_service, job, df, sender_email, sender_name):
    planned = plan_cc_grouped(job, df)  # already validated before sending
    sender_header = f"{sender_name} <{sender_email}>"

    total = 0
    for i, g in enumerate(planned, 1):
        print(
            f"Sending group {i}/{len(planned)} — '{g['key']}' "
            f"({len(g['emails'])} recipients)"
        )
        raw = build_raw_message(
            sender_header, g["to"], g["subject"], g["body"],
            cc=g["cc"] + job["cc"], bcc=job["bcc"],
            attachments=job["attachments"],
        )
        response = send_raw_message(gmail_service, raw)
        log_sent(job, g["emails"], g["subject"], response)
        total += len(g["emails"])
    print(f"Total emails sent: {len(planned)} ({total} recipients)")


MODE_HANDLERS = {
    Mode.BCC: send_bcc,
    Mode.INDIVIDUAL: send_individual,
    Mode.CC_GROUPED: send_cc_grouped,
}


def rendered_subjects(job, df):
    """Distinct rendered subjects; bcc uses template_vars only, like the send."""
    base = job.get("template_vars", {})
    if job["mode"] == Mode.BCC.value:
        return [render_template(job["subject"], base)]
    mapping = job.get("column_mapping", {})
    return sorted(
        {
            render_template(job["subject"], {**base, **apply_column_mapping(row.to_dict(), mapping)})
            for _, row in df.iterrows()
        }
    )


def resolve_data_source(job, use_test=False):
    """Pick the CSV or sheet source for this run; returns (csv, sheet_id, tab)."""
    if use_test:
        kind = job.get("test_use")
        sheet_id_key, sheet_name_key = "test_spreadsheet_id", "test_sheet_name"
        file_key, fallback = "test_csv_file", "csv_file"
    else:
        kind = job.get("use")
        sheet_id_key, sheet_name_key = "spreadsheet_id", "sheet_name"
        file_key, fallback = "csv_file", "test_csv_file"

    if kind == "file":
        return job[file_key], None, None
    if kind == "sheet":
        return None, job[sheet_id_key], job[sheet_name_key]
    if sheet_id_key in job and sheet_name_key in job:
        return None, job[sheet_id_key], job[sheet_name_key]
    if file_key in job:
        return job[file_key], None, None
    if fallback in job:
        if use_test:
            print("No test source configured; falling back to production data.")
        return job[fallback], None, None
    raise SystemExit(
        "No data source configured — set 'use'/'test_use' or provide a "
        "csv_file / spreadsheet_id."
    )


def run_job(
    job_folder: str,
    dry_run: bool = False,
    use_test: bool = False,
    resume: bool = False,
    preview: bool = False,
    open_preview: bool = False,
):
    """Run a mail job from a job folder containing config.json and template.html.

    Args:
        job_folder: Path to the job folder
        dry_run: If True, preview only without sending
        use_test: If True, use test data source
        resume: If True, skip recipients already recorded in sent.jsonl
        preview: If True, write preview.html and exit without sending
        open_preview: If True, open preview.html in a browser
    """
    job = load_job_config(job_folder)
    gmail_service = None

    csv_file, spreadsheet_id, sheet_name = resolve_data_source(job, use_test)

    if csv_file:
        csv_path = Path(job_folder) / csv_file
        if not csv_path.exists():
            raise SystemExit(f"CSV file not found: {csv_path}")
        df = pd.read_csv(csv_path)
    else:
        # Sheets jobs need auth to read; CSV dry-runs stay fully offline.
        gmail_service, sheets_service = get_services()
        df = fetch_sheet_dataframe(
            sheets_service, spreadsheet_id, sheet_name, job.get("range_name")
        )

    if df.empty:
        print("No data found in the selected sheet.")
        return

    ensure_columns(df, job.get("required_columns", ["Email"]))
    if job["mode"] == Mode.CC_GROUPED.value:
        ensure_columns(df, [job["group_column"]])
    validate_recipients(df)

    # Validate dynamic attachments up front so --dry-run catches missing files.
    if job["attachment_columns"]:
        for _, row in df.iterrows():
            row_attachment_paths(job, row)

    if resume:
        sent = load_sent_emails(job)
        if sent:
            before = len(df)
            df = df[~df["Email"].str.lower().isin(sent)]
            print(f"Skipping {before - len(df)} already-sent recipient(s).")
            if df.empty:
                print("Nothing new to send.")
                return

    df = apply_limit(job, df)
    sender_email = job["sender_email"]
    sender_name = job["sender_name"]

    if use_test:
        print("Using test data.")
        job["subject"] = f"[TEST] {job['subject']}"

    print(f"Job folder: {job_folder}")
    print(f"From: {sender_name} <{sender_email}>")
    subjects = rendered_subjects(job, df)
    print(f"Subject: {subjects[0]}")
    if len(subjects) > 1:
        print(f"  ({len(subjects)} subject variants across rows)")
    print(f"Template: {job['template_file']}")
    print(f"Mode: {job['mode']}")
    preview_recipients(df, job["mode"])

    # cc_grouped: render + validate every group's template now, and show the
    # group split. A group whose members render differently aborts here —
    # before any email is sent (and caught by --dry-run too).
    if job["mode"] == Mode.CC_GROUPED.value:
        planned = plan_cc_grouped(job, df)
        preview_cc_groups(planned)

    if preview:
        write_preview(job, df, open_browser=open_preview)
        print("Preview only: no emails will be sent.")
        return
    if dry_run:
        print("Dry-run only: no emails will be sent.")
        return

    if not confirm_send(job, df, sender_email, sender_name, gmail_service):
        return

    # Convert mode string to Mode enum
    mode = Mode(job["mode"])
    handler = MODE_HANDLERS.get(mode)
    if not handler:
        supported = ", ".join(m.value for m in MODE_HANDLERS)
        raise SystemExit(
            f"Unsupported mode '{job['mode']}'. Expected one of: {supported}"
        )

    if gmail_service is None:
        gmail_service, _ = get_services()

    try:
        handler(gmail_service, job, df, sender_email, sender_name)
    except KeyboardInterrupt:
        print("\nInterrupted. Rerun with --resume to continue where it stopped.")
        raise SystemExit(130)
    except Exception as e:
        print(f"\nSend stopped: {e}")
        print(
            "If any messages went out, they are recorded in sent.jsonl — "
            "rerun with --resume to continue."
        )
        raise SystemExit(1)


def init_job(job_folder: str, template: str = "templates/bcc"):
    """Create a new job folder from templates/<name>.

    Copies config.json + template.html and creates an empty data.csv whose header
    is the template's required_columns. Never overwrites an existing job.
    """
    template_dir = next(
        (
            path
            for path in (
                Path(template),
                PROJECT_ROOT / template,
                TEMPLATES_DIR / template,
            )
            if path.is_dir()
        ),
        None,
    )
    if template_dir is None:
        raise SystemExit(f"Template folder not found: {template}")
    for name in ("config.json", "template.html"):
        if not (template_dir / name).exists():
            raise SystemExit(f"Template missing {name}: {template_dir}")

    job_dir = Path(job_folder)
    for name in ("config.json", "template.html", "data.csv"):
        if (job_dir / name).exists():
            raise SystemExit(f"Refusing to overwrite: {job_dir / name}")

    template_config = json.loads((template_dir / "config.json").read_text(encoding="utf-8"))
    job_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy(template_dir / "config.json", job_dir / "config.json")
    shutil.copy(template_dir / "template.html", job_dir / "template.html")
    columns = template_config.get("required_columns") or ["Email"]
    (job_dir / "data.csv").write_text(",".join(columns) + "\n", encoding="utf-8")

    print(f"Created job: {job_dir}")
    print("  config.json  — edit subject, event_name, data source")
    print("  template.html — write the message body")
    print("  data.csv     — fill in recipients")
    print(f"Then: python main.py {job_folder} --dry-run")


def check_auth(expected_sender=None):
    """Report OAuth files and the signed-in account → (failures, gmail, sheets)."""
    failures = 0
    print("Auth")
    if CREDENTIALS_FILE.exists():
        print(f"  OK   credentials.json: {CREDENTIALS_FILE}")
    else:
        print("  WARN credentials.json: missing — needed to authorize or re-authorize")

    if not TOKEN_FILE.exists():
        print("  WARN token.json: missing — the first Sheet read or send will sign in")
        return failures, None, None
    print(f"  OK   token.json: {TOKEN_FILE}")

    try:
        gmail, sheets = get_services(str(TOKEN_FILE), str(CREDENTIALS_FILE))
    except Exception as e:
        print(f"  FAIL sign-in: {e}")
        return failures + 1, None, None

    try:
        email = gmail.users().getProfile(userId="me").execute().get("emailAddress", "?")
    except HttpError as e:
        text = str(e).lower()
        if getattr(e.resp, "status", None) == 403 and (
            "insufficient" in text or "scope" in text
        ):
            print(
                "  WARN account: token has no Gmail profile scope — "
                "sender match not checked (send still works)"
            )
            return failures, gmail, sheets
        print(f"  FAIL profile: {e}")
        return failures + 1, None, None
    except Exception as e:
        print(f"  FAIL profile: {e}")
        return failures + 1, None, None

    print(f"  OK   signed in as: {email}")
    if expected_sender and email.lower() != expected_sender.lower():
        print(
            f"  WARN token account {email} != sender_email {expected_sender} — "
            "Gmail may rewrite the From unless it is a Send-as alias"
        )
    return failures, gmail, sheets


def check_job(job, use_test, sheets):
    """Check the job's data source, recipients and attachments; returns failures."""
    failures = 0

    try:
        csv_file, spreadsheet_id, sheet_name = resolve_data_source(job, use_test)
    except SystemExit as e:
        print(f"  FAIL data source: {e}")
        return failures + 1

    df = None
    if csv_file:
        path = Path(job["job_folder"]) / csv_file
        if not path.exists():
            print(f"  FAIL data source: CSV not found: {path}")
            return failures + 1
        try:
            df = pd.read_csv(path)
        except Exception as e:
            print(f"  FAIL data source: {path}: {e}")
            return failures + 1
        source = str(path)
    else:
        source = f"sheet {spreadsheet_id} / {sheet_name}"
        if sheets is None:
            print(f"  WARN data source: {source} (not checked without a token)")
        else:
            try:
                df = fetch_sheet_dataframe(
                    sheets, spreadsheet_id, sheet_name, job.get("range_name")
                )
            except Exception as e:
                print(f"  FAIL data source: {source}: {e}")
                return failures + 1

    if df is not None:
        print(f"  OK   data source: {source} ({len(df)} rows)")
        try:
            ensure_columns(df, job.get("required_columns", ["Email"]))
            if job["mode"] == Mode.CC_GROUPED.value:
                ensure_columns(df, [job["group_column"]])
            validate_recipients(df)
        except SystemExit as e:
            print(f"  FAIL data: {e}")
            failures += 1
        else:
            print(f"  OK   recipients: {len(df)}")
            if df.empty:
                print("  WARN data: no rows — fill it before sending")
            if job["attachment_columns"]:
                try:
                    for _, row in df.iterrows():
                        row_attachment_paths(job, row)
                except SystemExit as e:
                    print(f"  FAIL attachments: {e}")
                    failures += 1
                else:
                    print(
                        f"  OK   attachments: {len(job['attachments'])} static, "
                        f"{len(job['attachment_columns'])} per-row column(s)"
                    )
            else:
                print(f"  OK   attachments: {len(job['attachments'])} static")

    print(f"  OK   signature: {job.get('signature') or 'disabled'}")
    if job.get("test_to"):
        bad = [e for e in job["test_to"] if not EMAIL_RE.fullmatch(str(e))]
        if bad:
            print(f"  FAIL test_to: {', '.join(map(str, bad))}")
            failures += 1
        else:
            print(f"  OK   test_to: {', '.join(job['test_to'])}")
    return failures


def run_check(job_folder=None, use_test=False):
    """Print a readiness report; True when no blocking problems were found."""
    job = None
    if job_folder:
        print(f"Job: {job_folder}")
        try:
            job = load_job_config(job_folder)
        except SystemExit as e:
            print(f"  FAIL config: {e}")
            return False
        print("  OK   config.json + template.html")

    if job:
        print()
    expected = job["sender_email"] if job else load_defaults().get("sender_email")
    failures, _gmail, sheets = check_auth(expected)

    if job:
        print("\nJob details")
        failures += check_job(job, use_test, sheets)

    if failures:
        print(f"\n{failures} problem(s) found.")
        return False
    print("\nReady. Run with --dry-run to preview.")
    return True


def print_completions(shell: str):
    """Print the completion script for bash, fish or zsh."""
    print((COMPLETIONS_DIR / COMPLETION_FILES[shell]).read_text(encoding="utf-8"), end="")


def enable_path_completion():
    """Tab completes paths in the wizard (readline is optional)."""
    try:
        import readline
    except ImportError:
        return

    def complete(text, state):
        # '/' is a readline delimiter, so text is the last path segment;
        # return that segment only and keep the directory already typed.
        word = readline.get_line_buffer()[: readline.get_endidx()]
        directory, base = os.path.split(word)
        matches = sorted(
            glob.glob(os.path.join(os.path.expanduser(directory), base + "*"))
        )
        if state < len(matches):
            name = os.path.basename(matches[state])
            return name + ("/" if os.path.isdir(matches[state]) else "")
        return None

    readline.set_completer(complete)
    readline.parse_and_bind("tab: complete")


def ask(label, default=""):
    shown = f" [{default}]" if default else ""
    return input(f"{label}{shown}: ").strip() or default


def ask_required(label, default=""):
    while True:
        value = ask(label, default)
        if value:
            return value
        print("This one is required.")


def ask_choice(label, choices, default):
    while True:
        answer = input(f"{label} ({'/'.join(choices)}) [{default}]: ").strip().lower()
        if not answer:
            return default
        if answer in choices:
            return answer
        print(f"Choose one of: {', '.join(choices)}")


def ask_int(label, default):
    while True:
        try:
            value = int(ask(label, str(default)))
        except ValueError:
            print("Enter a non-negative whole number.")
            continue
        if value >= 0:
            return value
        print("Enter a non-negative whole number.")


def current_data_source(config):
    """Match run-time selection: explicit use, else sheet, else file."""
    if config.get("use") in ("file", "sheet"):
        return config["use"]
    if config.get("spreadsheet_id") and config.get("sheet_name"):
        return "sheet"
    return "file"


def current_test_source(config):
    """Test source as offered by the wizard: none/file/sheet/spreadsheet."""
    if config.get("test_use") == "file" or (
        config.get("test_use") != "sheet" and "test_csv_file" in config
    ):
        return "file"
    if config.get("test_use") == "sheet" or (
        "test_spreadsheet_id" in config and "test_sheet_name" in config
    ):
        if config.get("test_spreadsheet_id") == config.get("spreadsheet_id"):
            return "sheet"
        return "spreadsheet"
    return "none"


def run_wizard(template: str = "templates/bcc"):
    """Create or edit a job's config interactively, then optionally run it."""
    enable_path_completion()
    print("Mail job wizard — Tab completes paths; press Enter to keep the value shown.")

    job_dir = Path(ask_required("Job folder (new or existing)")).expanduser()
    if TEMPLATES_DIR.resolve() in job_dir.resolve().parents or (
        job_dir.resolve() == TEMPLATES_DIR.resolve()
    ):
        raise SystemExit("That is a template folder; choose a job folder instead.")

    if (job_dir / "config.json").exists():
        print(f"Editing existing job: {job_dir}")
    else:
        if job_dir.exists() and any(job_dir.iterdir()):
            raise SystemExit(
                f"{job_dir} is not a job folder and is not empty; refusing to add job files."
            )
        init_job(str(job_dir), ask("Template folder", template))

    job = load_job_config(str(job_dir))
    config_path = job_dir / "config.json"
    config = json.loads(config_path.read_text(encoding="utf-8"))

    config["subject"] = ask_required("Subject", job["subject"])
    event_name = ask("Event name", job["template_vars"].get("event_name", ""))
    if event_name:
        config.setdefault("template_vars", {})["event_name"] = event_name

    mode = ask_choice("Mode", [m.value for m in Mode], job["mode"])
    config["mode"] = mode
    if mode == Mode.CC_GROUPED.value:
        config["group_column"] = ask_required("Group column", job.get("group_column", ""))
    config["limit"] = 0 if mode == Mode.BCC.value else ask_int(
        "Send limit (0 = all)", job.get("limit", 0)
    )

    signatures = sorted(p.parent.name for p in SIGNATURES_DIR.glob("*/signature.html"))
    current_sig = job.get("signature") or "none"
    sig = ask_choice("Signature", signatures + ["none"], current_sig)
    if sig != current_sig:
        config["signature"] = "" if sig == "none" else sig

    source = ask_choice(
        "Data source (file = CSV, sheet = Google Sheets)",
        ["file", "sheet"],
        current_data_source(config),
    )
    config["use"] = source
    if source == "sheet":
        config["spreadsheet_id"] = parse_spreadsheet_id(
            ask_required("Spreadsheet ID or URL", config.get("spreadsheet_id", ""))
        )
        config["sheet_name"] = ask_required(
            "Sheet tab name", config.get("sheet_name", "Sheet1")
        )
        config.pop("csv_file", None)  # avoid a stale file source for --test
        test_choices = ["none", "file", "sheet", "spreadsheet"]
        test_hint = "sheet = same spreadsheet/new tab, spreadsheet = different spreadsheet"
    else:
        config["csv_file"] = ask_required("CSV file", config.get("csv_file", "data.csv"))
        config.pop("spreadsheet_id", None)
        config.pop("sheet_name", None)
        test_choices = ["none", "file", "sheet"]
        test_hint = "sheet = keep test data in a Google Sheet"

    print(f"Test data source: none = use production, file = test CSV, {test_hint}")
    default_test = current_test_source(config)
    if source == "file" and default_test in ("sheet", "spreadsheet"):
        default_test = "sheet"
    if default_test not in test_choices:
        default_test = "none"
    test_source = ask_choice("Test data source", test_choices, default_test)

    if test_source == "none":
        for key in ("test_use", "test_csv_file", "test_spreadsheet_id", "test_sheet_name"):
            config.pop(key, None)
    elif test_source == "file":
        config["test_use"] = "file"
        config["test_csv_file"] = ask_required(
            "Test CSV file",
            config.get("test_csv_file") or config.get("csv_file", "test_data.csv"),
        )
        config.pop("test_spreadsheet_id", None)
        config.pop("test_sheet_name", None)
    else:
        config["test_use"] = "sheet"
        if test_source == "sheet" and source == "sheet":
            config["test_spreadsheet_id"] = config["spreadsheet_id"]
        else:
            config["test_spreadsheet_id"] = parse_spreadsheet_id(
                ask_required(
                    "Test spreadsheet ID or URL",
                    config.get("test_spreadsheet_id", ""),
                )
            )
        config["test_sheet_name"] = ask_required(
            "Test sheet tab name", config.get("test_sheet_name", "TestSheet")
        )
        config.pop("test_csv_file", None)

    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved: {config_path}")

    if ask_choice("Run now", ["y", "n"], "y") == "y":
        run_job(str(job_dir))


def main():
    parser = argparse.ArgumentParser(
        description="Send emails from Google Sheets or CSV data using a job folder configuration.",
        epilog=(
            "Examples: python main.py jobs/test-job --dry-run | "
            "python main.py --init jobs/2026/event/day-1 --template templates/bcc"
        ),
    )
    parser.add_argument(
        "job_folder",
        nargs="?",
        help="Path to the job folder containing config.json and template.html",
    )
    parser.add_argument(
        "--init",
        metavar="JOB_FOLDER",
        help="Create a new job folder from --template instead of running a job.",
    )
    parser.add_argument(
        "--template",
        default="templates/bcc",
        help="Template folder for --init (default: templates/bcc).",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without sending emails."
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip recipients already recorded in the job's sent.jsonl.",
    )
    parser.add_argument(
        "--preview",
        action="store_true",
        help="Write preview.html for the first email and exit without sending.",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        help="Open preview.html in a browser (requires --preview).",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Check auth, data source, recipients and attachments, then exit.",
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Use test_sheet_name and test_spreadsheet_id instead of production values.",
    )
    parser.add_argument(
        "--wizard",
        action="store_true",
        help="Interactive setup: create or edit a job, then optionally run it.",
    )
    parser.add_argument(
        "--completions",
        choices=sorted(COMPLETION_FILES),
        metavar="SHELL",
        help="Print a shell completion script (bash, fish, zsh).",
    )
    args = parser.parse_args()
    if args.open and not args.preview:
        parser.error("--open requires --preview")

    if args.completions:
        print_completions(args.completions)
        return
    if args.wizard:
        run_wizard(args.template)
        return
    if args.init:
        init_job(args.init, args.template)
        return
    if args.check:
        raise SystemExit(0 if run_check(args.job_folder, args.test) else 1)
    if not args.job_folder:
        parser.error("job_folder is required unless --init is used")

    run_job(
        args.job_folder,
        dry_run=args.dry_run,
        use_test=args.test,
        resume=args.resume,
        preview=args.preview,
        open_preview=args.open,
    )


if __name__ == "__main__":
    main()
