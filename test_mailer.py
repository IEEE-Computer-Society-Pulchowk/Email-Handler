"""Offline checks for the mailer — no network, no auth, no email sent.

Run: python test_mailer.py   (also works under pytest)
"""

import base64
import io
import json
import tempfile
from contextlib import redirect_stdout
from email import message_from_bytes
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from src.config import PROJECT_ROOT, Mode, load_defaults, load_job_config
from src.main import (
    apply_limit,
    ask,
    confirm_send,
    init_job,
    load_sent_emails,
    log_sent,
    main,
    parse_spreadsheet_id,
    print_completions,
    print_job_summary,
    render_group_mail,
    rendered_subjects,
    row_attachment_paths,
    run_check,
    run_wizard,
    send_test,
    show_recipients,
    validate_recipients,
    write_preview,
)
from src.mailer import (
    apply_column_mapping,
    build_raw_message,
    escape_context,
    render_body,
    render_template,
)

EXAMPLES = Path(__file__).parent / "jobs" / "examples"


def test_render_template_safedict():
    out = render_template("Hi {name}, at {time}.", {"name": "Alice"})
    assert out == "Hi Alice, at .", out  # missing {time} → ""


def test_apply_column_mapping():
    mapped = apply_column_mapping({"Name": "Alice", "Time": "10 AM"}, {"Name": "name", "Time": "time"})
    assert mapped == {"name": "Alice", "time": "10 AM"}, mapped
    # blank CSV cell (NaN) → "" so it renders gracefully, not "nan"
    assert apply_column_mapping({"Note": np.nan}, {}) == {"Note": ""}


def test_build_raw_message():
    raw = build_raw_message(
        "Org <org@x.com>", "to@x.com", "Subj", "<p>Hello</p>", bcc=["a@x.com", "b@x.com"]
    )
    msg = message_from_bytes(base64.urlsafe_b64decode(raw))
    assert msg["To"] == "to@x.com"
    assert msg["Subject"] == "Subj"
    assert msg["Bcc"] == "a@x.com, b@x.com"
    assert "<p>Hello</p>" in msg.get_payload()[0].get_payload()


def test_build_raw_message_with_attachments():
    flyer = str(EXAMPLES / "attachments" / "flyer.txt")
    raw = build_raw_message(
        "Org <org@x.com>", "to@x.com", "Subj", "<p>Hi</p>", attachments=[flyer]
    )
    msg = message_from_bytes(base64.urlsafe_b64decode(raw))
    assert msg.get_content_subtype() == "mixed", msg.get_content_type()
    names = [p.get_filename() for p in msg.get_payload() if p.get_filename()]
    assert names == ["flyer.txt"], names


def test_row_attachment_paths():
    job = {
        "attachments": ["/static/flyer.txt"],
        "attachment_columns": ["Certificate"],
        "job_folder": str(EXAMPLES / "attachments"),
    }
    # static + valid dynamic
    paths = row_attachment_paths(job, {"Email": "a@x.com", "Certificate": "certs/alice.txt"})
    assert paths[0] == "/static/flyer.txt"
    assert paths[1].endswith("certs/alice.txt")
    # blank dynamic cell → static only
    assert row_attachment_paths(job, {"Email": "c@x.com", "Certificate": np.nan}) == ["/static/flyer.txt"]
    # missing named file → SystemExit
    try:
        row_attachment_paths(job, {"Email": "x@x.com", "Certificate": "certs/nope.txt"})
        assert False, "expected SystemExit for missing attachment"
    except SystemExit:
        pass


def test_cc_grouped_accepts_same_templates():
    job = {"column_mapping": {}, "template_vars": {}, "subject": "S {Group}", "group_column": "Group"}
    rows = [pd.Series({"Group": "A", "Email": "a@x"}), pd.Series({"Group": "A", "Email": "b@x"})]
    subject, body, to, cc = render_group_mail(job, "B {Group}", rows)
    assert (subject, body, to, cc) == ("S A", "B A", "a@x", ["b@x"])


def test_cc_grouped_rejects_differing_variables():
    job = {"column_mapping": {}, "template_vars": {}, "subject": "S {Group}", "group_column": "Group"}
    rows = [pd.Series({"Group": "A", "Email": "a@x"}), pd.Series({"Group": "B", "Email": "b@x"})]
    try:
        render_group_mail(job, "B {Group}", rows)
        assert False, "expected SystemExit for differing template values"
    except SystemExit:
        pass


def test_all_example_configs_valid():
    folders = sorted(p for p in EXAMPLES.iterdir() if p.is_dir())
    assert folders, "no example folders found"
    for folder in folders:
        cfg = load_job_config(str(folder))
        assert "subject" in cfg, folder
        Mode(cfg["mode"])  # raises if invalid
        assert cfg["sender_email"] and cfg["sender_name"], folder
        assert Path(cfg["template_file"]).exists(), folder


def test_defaults_merge_and_signature():
    with tempfile.TemporaryDirectory() as tmp:
        job = Path(tmp)
        (job / "config.json").write_text(
            json.dumps(
                {
                    "subject": "{event_name}",
                    "csv_file": "data.csv",
                    "template_vars": {"event_name": "Demo"},
                }
            )
        )
        (job / "template.html").write_text("Hi {Name}\n{signature}")
        cfg = load_job_config(str(job))
        defaults = load_defaults()
        assert cfg["mode"] == "bcc"  # from defaults.json
        assert cfg["sender_email"] == defaults["sender_email"]
        assert cfg["required_columns"] == ["Email"]
        assert cfg["template_vars"]["event_name"] == "Demo"  # job wins
        assert cfg["template_vars"]["organization"]  # default kept
        assert "organization_short" in cfg["signature_template"]
        body = render_body(
            "Hi {Name}\n{signature}",
            {**cfg["template_vars"], "Name": "Alice"},
            cfg["signature_template"],
        )
        assert "Alice" in body and defaults["template_vars"]["phone"] in body, body


def test_signature_can_be_switched_or_disabled():
    with tempfile.TemporaryDirectory() as tmp:
        job = Path(tmp)
        (job / "config.json").write_text(
            json.dumps({"subject": "S", "csv_file": "data.csv", "signature": "minimal"})
        )
        (job / "template.html").write_text("{signature}")
        cfg = load_job_config(str(job))
        assert "Best regards" in cfg["signature_template"]

        (job / "config.json").write_text(
            json.dumps({"subject": "S", "csv_file": "data.csv", "signature": ""})
        )
        cfg = load_job_config(str(job))
        assert render_body("{signature}", {}, cfg["signature_template"]) == ""


def test_rendered_subjects():
    df = pd.DataFrame([{"Name": "A"}, {"Name": "B"}])
    job = {
        "subject": "{event_name} - {Name}",
        "mode": "individual",
        "template_vars": {"event_name": "Demo"},
        "column_mapping": {},
    }
    assert rendered_subjects(job, df) == ["Demo - A", "Demo - B"]
    # bcc ignores row data, exactly like send_bcc
    job["mode"] = "bcc"
    assert rendered_subjects(job, df) == ["Demo - "]


def test_init_job():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "2026" / "backend-101" / "day-1"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "bcc"))
        assert (dest / "config.json").exists()
        assert (dest / "template.html").exists()
        assert (dest / "data.csv").read_text().strip() == "Email"
        cfg = load_job_config(str(dest))
        assert cfg["mode"] == "bcc"
        assert cfg["template_vars"]["organization"]
        # never overwrite an existing job
        try:
            init_job(str(dest), "templates/bcc")
            assert False, "expected SystemExit for existing job"
        except SystemExit:
            pass


def test_init_job_copies_template_extras():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "attachments"))
        assert (dest / "flyer.txt").exists()
        assert (dest / "data.csv").read_text().strip() == "Name,Email,Certificate"
        cfg = load_job_config(str(dest))
        assert [Path(p).name for p in cfg["attachments"]] == ["flyer.txt"]
        assert cfg["attachment_columns"] == ["Certificate"]


def test_all_template_configs_load():
    folders = sorted(p for p in (PROJECT_ROOT / "templates").iterdir() if p.is_dir())
    assert len(folders) >= 4
    for folder in folders:
        cfg = load_job_config(str(folder))
        assert Path(cfg["template_file"]).exists(), folder
        Mode(cfg["mode"])  # raises if invalid


def test_validate_recipients():
    df = pd.DataFrame({"Email": ["a@x.com", " b@y.com "], "Name": ["A", "B"]})
    validate_recipients(df)
    assert df["Email"].tolist() == ["a@x.com", "b@y.com"]
    try:
        validate_recipients(pd.DataFrame({"Email": ["ok@x.com", ""]}))
        assert False, "expected SystemExit for blank recipient"
    except SystemExit as e:
        assert "row 3" in str(e), e


def test_apply_limit():
    df = pd.DataFrame({"Email": ["a", "b"], "Group": ["x", "x"]})
    assert len(apply_limit({"mode": "individual", "limit": 1}, df)) == 1
    assert len(apply_limit({"mode": "individual", "limit": 0}, df)) == 2
    grouped = pd.DataFrame({"Email": ["a", "b", "c"], "Group": ["x", "x", "y"]})
    out = apply_limit({"mode": "cc_grouped", "group_column": "Group", "limit": 1}, grouped)
    assert out["Group"].tolist() == ["x", "x"]
    try:
        apply_limit({"mode": "bcc", "limit": 1}, df)
        assert False, "expected SystemExit for bcc limit"
    except SystemExit:
        pass


def test_sent_log_roundtrip():
    with tempfile.TemporaryDirectory() as tmp:
        job = {"job_folder": tmp, "mode": "individual"}
        log_sent(job, ["a@x.com"], "S1", {"id": "m1"})
        log_sent(job, ["b@x.com"], "S2", {"id": "m2"})
        assert load_sent_emails(job) == {"a@x.com", "b@x.com"}
        assert Path(tmp, "sent.jsonl").exists()


def test_body_escapes_html_values():
    body = render_body("Hi {Name}", escape_context({"Name": "<b>A & B</b>"}))
    assert body == "Hi &lt;b&gt;A &amp; B&lt;/b&gt;", body


def test_write_preview():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "individual"))
        cfg = load_job_config(str(dest))
        with patch("src.main.webbrowser.open", return_value=True) as opened:
            write_preview(
                cfg,
                pd.DataFrame([{"Name": "Alice", "Email": "a@x.com"}]),
                open_browser=True,
            )
        opened.assert_called_once()
        preview = (dest / "preview.html").read_text()
        assert "Alice" in preview and load_defaults()["template_vars"]["organization"] in preview


def test_confirm_send_preview_then_send():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "individual"))
        cfg = load_job_config(str(dest))
        df = pd.DataFrame([{"Name": "Alice", "Email": "a@x.com"}])
        with patch("builtins.input", side_effect=["p", "y"]), patch(
            "src.main.webbrowser.open", return_value=True
        ):
            assert (
                confirm_send(cfg, df, cfg["sender_email"], cfg["sender_name"]) is True
            )
        assert "Alice" in (dest / "preview.html").read_text()
        with patch("builtins.input", side_effect=["n"]):
            assert (
                confirm_send(cfg, df, cfg["sender_email"], cfg["sender_name"]) is False
            )


def test_confirm_send_test_to():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "individual"))
        cfg = load_job_config(str(dest))
        cfg["test_to"] = ["test@x.com", "second@x.com"]
        df = pd.DataFrame([{"Name": "Alice", "Email": "alice@example.com"}])
        sent = []
        with patch("builtins.input", side_effect=["t", "n"]), patch(
            "src.main.send_raw_message",
            side_effect=lambda service, raw: sent.append(raw) or {"id": "m1"},
        ):
            assert (
                confirm_send(
                    cfg, df, cfg["sender_email"], cfg["sender_name"], object()
                )
                is False
            )
        assert len(sent) == 1
        msg = message_from_bytes(base64.urlsafe_b64decode(sent[0]))
        assert msg["To"] == "test@x.com"
        assert msg["Bcc"] == "second@x.com"
        assert not (dest / "sent.jsonl").exists()


def test_send_test_bcc_uses_template_vars():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "bcc"))
        cfg = load_job_config(str(dest))
        cfg["test_to"] = ["test@x.com"]
        df = pd.DataFrame([{"Email": "alice@example.com"}])
        sent = []
        with patch(
            "src.main.send_raw_message",
            side_effect=lambda service, raw: sent.append(raw) or {"id": "m1"},
        ):
            send_test(object(), cfg, df, cfg["sender_email"], cfg["sender_name"])
        msg = message_from_bytes(base64.urlsafe_b64decode(sent[0]))
        assert msg["To"] == "test@x.com"
        assert cfg["template_vars"]["event_name"] in msg["Subject"]
        assert not (dest / "sent.jsonl").exists()


def test_check_csv_job():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "individual"))
        (dest / "data.csv").write_text(
            "Name,Email\nAlice,alice@example.com\n", encoding="utf-8"
        )
        with patch("src.main.TOKEN_FILE", Path(tmp) / "token.json"), patch(
            "src.main.CREDENTIALS_FILE", Path(tmp) / "credentials.json"
        ), redirect_stdout(io.StringIO()) as out:
            assert run_check(str(dest)) is False
        assert "cannot authorize" in out.getvalue()

        creds = Path(tmp) / "credentials.json"
        creds.write_text("{}", encoding="utf-8")
        with patch("src.main.TOKEN_FILE", Path(tmp) / "token.json"), patch(
            "src.main.CREDENTIALS_FILE", creds
        ), redirect_stdout(io.StringIO()) as out:
            assert run_check(str(dest)) is True
        assert "recipients: 1" in out.getvalue()

        (dest / "data.csv").write_text(
            "Name,Email\nAlice,not-an-email\n", encoding="utf-8"
        )
        with patch("src.main.TOKEN_FILE", Path(tmp) / "token.json"), patch(
            "src.main.CREDENTIALS_FILE", creds
        ), redirect_stdout(io.StringIO()) as out:
            assert run_check(str(dest)) is False
        assert "Invalid recipient" in out.getvalue()


def test_completion_scripts():
    for shell, needle in (("bash", "complete"), ("fish", "complete -c"), ("zsh", "#compdef")):
        out = io.StringIO()
        with redirect_stdout(out):
            print_completions(shell)
        assert needle in out.getvalue(), shell


def test_wizard_creates_job():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        answers = [
            str(dest),  # job folder
            str(PROJECT_ROOT / "templates" / "individual"),  # template
            "Party {event_name}",  # subject
            "Party",  # event name
            "individual",  # mode
            "0",  # limit
            "none",  # signature
            "",  # data source: keep file
            "data.csv",  # CSV file
            "",  # test data source: none
            "",  # static attachments: none
            "",  # per-row attachment columns: none
            "n",  # run now?
        ]
        with patch("builtins.input", side_effect=answers):
            run_wizard()
        cfg = load_job_config(str(dest))
        assert cfg["subject"] == "Party {event_name}"
        assert cfg["template_vars"]["event_name"] == "Party"
        assert cfg["mode"] == "individual"
        assert cfg["signature_template"] == ""
        assert json.loads((dest / "config.json").read_text())["use"] == "file"


def test_wizard_attachments_validate_and_store():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        init_job(str(dest), str(PROJECT_ROOT / "templates" / "individual"))
        (dest / "data.csv").write_text(
            "Name,Email,Certificate\nAlice,alice@example.com,cert.txt\n",
            encoding="utf-8",
        )
        (dest / "flyer.txt").write_text("flyer", encoding="utf-8")
        (dest / "cert.txt").write_text("cert", encoding="utf-8")
        answers = [
            str(dest),  # job folder
            "Party",  # subject
            "",  # event name: keep
            "",  # mode: keep individual
            "",  # limit: keep
            "",  # signature: keep
            "",  # data source: keep file
            "",  # CSV file: keep
            "",  # test data source: none
            "missing.txt",  # static attachment: rejected
            "flyer.txt",  # static attachment
            "Certificate",  # per-row attachment column
            "n",  # run now?
        ]
        out = io.StringIO()
        with patch("builtins.input", side_effect=answers), redirect_stdout(out):
            run_wizard()
        assert "Not found: missing.txt" in out.getvalue()
        raw = json.loads((dest / "config.json").read_text())
        assert raw["attachments"] == ["flyer.txt"]
        assert raw["attachment_columns"] == ["Certificate"]
        assert "Certificate" in raw["required_columns"]
        cfg = load_job_config(str(dest))
        assert [Path(p).name for p in cfg["attachments"]] == ["flyer.txt"]


def test_main_exits_cleanly_on_interrupt():
    out = io.StringIO()
    with patch("sys.argv", ["main.py", "jobs/demo"]), patch(
        "src.main.install_signal_handlers"
    ), patch("src.main.run_job", side_effect=KeyboardInterrupt), redirect_stdout(out):
        try:
            main()
        except SystemExit as e:
            assert e.code == 130
        else:
            raise AssertionError("expected SystemExit(130)")
    assert "No further emails were sent" in out.getvalue()
    assert "Traceback" not in out.getvalue()


def test_ask_path_falls_back_without_tty():
    with patch("builtins.input", return_value="jobs/demo"):
        assert ask("Job folder", path=True) == "jobs/demo"
    with patch("builtins.input", return_value=""):
        assert ask("Job folder", "jobs/demo", path=True) == "jobs/demo"


def test_parse_spreadsheet_id():
    sid = "10yyB6wDufVPbLOFaX5HdH-_wofNWULupao83f-mFhuw"
    for value in (
        f"https://docs.google.com/spreadsheets/d/{sid}/edit?gid=1392901608#gid=1392901608",
        f"http://docs.google.com/spreadsheets/d/{sid}/edit",
        f"docs.google.com/spreadsheets/d/{sid}",
        f"spreadsheets/d/{sid}/edit#gid=0",
        sid,
    ):
        assert parse_spreadsheet_id(value) == sid, value


def test_summary_keeps_brackets_in_subject():
    job = {"template_file": "template.html", "mode": "bcc"}
    out = io.StringIO()
    with redirect_stdout(out):
        print_job_summary("job", "Sender", "s@x.com", job, ["[TEST] Party"])
    assert "[TEST] Party" in out.getvalue()


def test_show_recipients_limits_table():
    df = pd.DataFrame(
        {
            "Name": [f"Person {i}" for i in range(6)],
            "Email": [f"p{i}@x.com" for i in range(6)],
        }
    )
    out = io.StringIO()
    with redirect_stdout(out):
        show_recipients(df, "individual")
    text = out.getvalue()
    assert "Recipients (6)" in text
    assert "… and 1 more" in text
    assert "p5@x.com" not in text

    out = io.StringIO()
    with redirect_stdout(out):
        show_recipients(df, "bcc")
    assert "single BCC email" in out.getvalue()


def test_wizard_sheet_test_sources():
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "job"
        answers = [
            str(dest),  # job folder
            str(PROJECT_ROOT / "templates" / "bcc"),  # template
            "Sheet job",  # subject
            "Launch",  # event name
            "",  # mode: keep bcc
            "",  # signature: keep default
            "sheet",  # data source
            "https://docs.google.com/spreadsheets/d/PROD_ID/edit?gid=1392901608#gid=1392901608",
            "Prod",  # sheet tab
            "sheet",  # test data source: same spreadsheet, new tab
            "TestTab",  # test sheet tab
            "",  # static attachments: none
            "n",  # run now?
        ]
        with patch("builtins.input", side_effect=answers):
            run_wizard()
        raw = json.loads((dest / "config.json").read_text())
        assert raw["use"] == "sheet"
        assert raw["test_use"] == "sheet"
        assert raw["test_spreadsheet_id"] == "PROD_ID"
        assert raw["test_sheet_name"] == "TestTab"
        cfg = load_job_config(str(dest))
        assert cfg["spreadsheet_id"] == "PROD_ID"
        assert cfg["sheet_name"] == "Prod"

        # Re-editing with "none" removes the test source cleanly.
        answers = [
            str(dest),  # job folder
            "",  # subject: keep
            "",  # event name: keep
            "",  # mode: keep
            "",  # signature: keep
            "",  # data source: keep sheet
            "",  # spreadsheet ID: keep
            "",  # sheet tab: keep
            "none",  # test data source
            "",  # static attachments: none
            "n",  # run now?
        ]
        with patch("builtins.input", side_effect=answers):
            run_wizard()
        raw = json.loads((dest / "config.json").read_text())
        assert raw["use"] == "sheet"
        assert not any(key.startswith("test_") for key in raw)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"ok  {name}")
    print("All checks passed.")
