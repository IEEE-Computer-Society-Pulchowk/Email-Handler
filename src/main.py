import argparse
import json
import re
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path

import pandas as pd

from .auth import get_services
from .config import PROJECT_ROOT, Mode, load_job_config
from .data import fetch_sheet_dataframe
from .mailer import (
    apply_column_mapping,
    build_raw_message,
    confirm_action,
    escape_context,
    load_html_template,
    preview_recipients,
    render_body,
    render_template,
    send_raw_message,
)

TEMPLATES_DIR = PROJECT_ROOT / "templates"
EMAIL_RE = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")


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


def write_preview(job, df):
    """Write job-folder/preview.html for the first email this run would send."""
    base = job.get("template_vars", {})
    if job["mode"] == Mode.BCC.value:
        context = base
    else:
        context = {
            **base,
            **apply_column_mapping(df.iloc[0].to_dict(), job.get("column_mapping", {})),
        }
    body = render_body(
        load_html_template(job["template_file"]),
        escape_context(context),
        job["signature_template"],
    )
    path = Path(job["job_folder"]) / "preview.html"
    path.write_text(body, encoding="utf-8")
    print(f"Preview written: {path}")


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

    for _, row in df.iterrows():
        mapped_data = apply_column_mapping(row.to_dict(), column_mapping)
        context = {**job.get("template_vars", {}), **mapped_data}
        subject = render_template(job["subject"], context)
        html_body = render_body(
            html_template, escape_context(context), job["signature_template"]
        )

        attachments = row_attachment_paths(job, row)
        raw = build_raw_message(
            sender_header, row["Email"], subject, html_body, cc=job["cc"], bcc=job["bcc"],
            attachments=attachments,
        )
        response = send_raw_message(gmail_service, raw)
        log_sent(job, [row["Email"]], subject, response)
        print(f"Sent to {row.get('Name', '(no name)')} ({row['Email']})")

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
    for g in planned:
        raw = build_raw_message(
            sender_header, g["to"], g["subject"], g["body"],
            cc=g["cc"] + job["cc"], bcc=job["bcc"],
            attachments=job["attachments"],
        )
        response = send_raw_message(gmail_service, raw)
        log_sent(job, g["emails"], g["subject"], response)
        print(f"Sent {len(g['emails'])} recipients in group '{g['key']}' (to {g['to']}, cc {len(g['cc'])})")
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


def run_job(
    job_folder: str,
    dry_run: bool = False,
    use_test: bool = False,
    resume: bool = False,
    preview: bool = False,
):
    """Run a mail job from a job folder containing config.json and template.html.

    Args:
        job_folder: Path to the job folder
        dry_run: If True, preview only without sending
        use_test: If True, use test data source
        resume: If True, skip recipients already recorded in sent.jsonl
        preview: If True, write preview.html and exit without sending
    """
    job = load_job_config(job_folder)
    gmail_service = None

    # Source selection: production and test sources are independent — each may
    # be a file or a sheet. `use` (production) / `test_use` (test) pick the kind
    # explicitly; absent, fall back to a heuristic by what's configured.
    if use_test:
        kind = job.get("test_use")
        sheet_id_key, sheet_name_key = "test_spreadsheet_id", "test_sheet_name"
        file_key, fallback = "test_csv_file", "csv_file"
    else:
        kind = job.get("use")
        sheet_id_key, sheet_name_key = "spreadsheet_id", "sheet_name"
        file_key, fallback = "csv_file", "test_csv_file"

    if kind == "file":
        csv_file, spreadsheet_id, sheet_name = job[file_key], None, None
    elif kind == "sheet":
        csv_file, spreadsheet_id, sheet_name = (
            None, job[sheet_id_key], job[sheet_name_key]
        )
    else:
        if sheet_id_key in job and sheet_name_key in job:
            csv_file, spreadsheet_id, sheet_name = None, job[sheet_id_key], job[sheet_name_key]
        elif file_key in job:
            csv_file, spreadsheet_id = job[file_key], None
        elif fallback in job:
            csv_file, spreadsheet_id, sheet_name = job[fallback], None, None
            if use_test:
                print("No test source configured; falling back to production data.")
        else:
            raise SystemExit(
                "No data source configured — set 'use'/'test_use' or provide a "
                "csv_file / spreadsheet_id."
            )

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
        write_preview(job, df)
        print("Preview only: no emails will be sent.")
        return
    if dry_run:
        print("Dry-run only: no emails will be sent.")
        return

    if not confirm_action("Send these emails?"):
        print("Aborted by user.")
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

    handler(gmail_service, job, df, sender_email, sender_name)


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
        "--test",
        action="store_true",
        help="Use test_sheet_name and test_spreadsheet_id instead of production values.",
    )
    args = parser.parse_args()

    if args.init:
        init_job(args.init, args.template)
        return
    if not args.job_folder:
        parser.error("job_folder is required unless --init is used")

    run_job(
        args.job_folder,
        dry_run=args.dry_run,
        use_test=args.test,
        resume=args.resume,
        preview=args.preview,
    )


if __name__ == "__main__":
    main()
