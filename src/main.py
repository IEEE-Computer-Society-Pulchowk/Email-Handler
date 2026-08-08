import argparse
from pathlib import Path

import pandas as pd

from .auth import get_services
from .config import Mode, load_job_config
from .data import fetch_sheet_dataframe
from .mailer import (
    apply_column_mapping,
    build_raw_message,
    confirm_action,
    load_html_template,
    preview_recipients,
    render_template,
    send_raw_message,
)


def ensure_columns(df, required):
    missing = [col for col in required if col not in df.columns]
    if missing:
        raise SystemExit(f"Missing columns in sheet: {', '.join(missing)}")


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
    html_body = render_template(html_template, job.get("template_vars", {}))
    subject = render_template(job["subject"], job.get("template_vars", {}))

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
    send_raw_message(gmail_service, raw)
    print(f"Sent one BCC email to {len(recipients)} recipients.")


def send_individual(gmail_service, job, df, sender_email, sender_name):
    html_template = load_html_template(job["template_file"])
    column_mapping = job.get("column_mapping", {})
    sender_header = f"{sender_name} <{sender_email}>"

    for _, row in df.iterrows():
        mapped_data = apply_column_mapping(row.to_dict(), column_mapping)
        context = {**job.get("template_vars", {}), **mapped_data}
        subject = render_template(job["subject"], context)
        html_body = render_template(html_template, context)

        attachments = row_attachment_paths(job, row)
        raw = build_raw_message(
            sender_header, row["Email"], subject, html_body, cc=job["cc"], bcc=job["bcc"],
            attachments=attachments,
        )
        send_raw_message(gmail_service, raw)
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
    rendered = [
        (
            render_template(
                html_template, {**base, **apply_column_mapping(r.to_dict(), column_mapping)}
            ),
            render_template(
                job["subject"], {**base, **apply_column_mapping(r.to_dict(), column_mapping)}
            ),
            r,
        )
        for r in rows
    ]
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
        send_raw_message(gmail_service, raw)
        print(f"Sent {len(g['emails'])} recipients in group '{g['key']}' (to {g['to']}, cc {len(g['cc'])})")
        total += len(g["emails"])
    print(f"Total emails sent: {len(planned)} ({total} recipients)")


MODE_HANDLERS = {
    Mode.BCC: send_bcc,
    Mode.INDIVIDUAL: send_individual,
    Mode.CC_GROUPED: send_cc_grouped,
}


def run_job(job_folder: str, dry_run: bool = False, use_test: bool = False):
    """Run a mail job from a job folder containing config.json and template.html.

    Args:
        job_folder: Path to the job folder
        dry_run: If True, preview only without sending
        use_test: If True, use test data source
    """
    job = load_job_config(job_folder)
    gmail_service, sheets_service = get_services()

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
        df = fetch_sheet_dataframe(
            sheets_service, spreadsheet_id, sheet_name, job.get("range_name")
        )

    if df.empty:
        print("No data found in the selected sheet.")
        return

    ensure_columns(df, job.get("required_columns", ["Email"]))
    if job["mode"] == Mode.CC_GROUPED.value:
        ensure_columns(df, [job["group_column"]])

    # Validate dynamic attachments up front so --dry-run catches missing files.
    if job["attachment_columns"]:
        for _, row in df.iterrows():
            row_attachment_paths(job, row)

    sender_email = job["sender_email"]
    sender_name = job["sender_name"]

    if use_test:
        print("Using test data.")
        job["subject"] = f"[TEST] {job['subject']}"

    print(f"Job folder: {job_folder}")
    print(f"From: {sender_name} <{sender_email}>")
    print(f"Subject: {job['subject']}")
    print(f"Template: {job['template_file']}")
    print(f"Mode: {job['mode']}")
    preview_recipients(df, job["mode"])

    # cc_grouped: render + validate every group's template now, and show the
    # group split. A group whose members render differently aborts here —
    # before any email is sent (and caught by --dry-run too).
    if job["mode"] == Mode.CC_GROUPED.value:
        planned = plan_cc_grouped(job, df)
        preview_cc_groups(planned)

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

    handler(gmail_service, job, df, sender_email, sender_name)


def main():
    parser = argparse.ArgumentParser(
        description="Send emails from Google Sheets data using a job folder configuration.",
        epilog="Example: python main.py jobs/test-job --dry-run",
    )
    parser.add_argument(
        "job_folder",
        help="Path to the job folder containing config.json and template.html",
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Preview without sending emails."
    )
    parser.add_argument(
        "--test",
        action="store_true",
        help="Use test_sheet_name and test_spreadsheet_id instead of production values.",
    )
    args = parser.parse_args()

    run_job(args.job_folder, dry_run=args.dry_run, use_test=args.test)


if __name__ == "__main__":
    main()
