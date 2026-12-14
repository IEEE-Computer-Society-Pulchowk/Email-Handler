import json
from collections import defaultdict
from enum import Enum
from pathlib import Path
from typing import Dict

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULTS_FILE = PROJECT_ROOT / "defaults.json"
SIGNATURES_DIR = PROJECT_ROOT / "signatures"

# Shared OAuth scopes for Gmail send and Sheets read access.
SCOPES = [
    "https://www.googleapis.com/auth/gmail.send",
    "https://www.googleapis.com/auth/spreadsheets.readonly",
]


def load_defaults() -> Dict:
    """Global job defaults from defaults.json; a job's config.json overrides them."""
    try:
        with open(DEFAULTS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        raise SystemExit(f"Could not load {DEFAULTS_FILE}: {e}")


class Mode(str, Enum):
    BCC = "bcc"
    INDIVIDUAL = "individual"
    CC_GROUPED = "cc_grouped"


class SafeDict(defaultdict):
    """Default missing keys to empty strings for template formatting."""

    def __missing__(self, key):
        return ""


def load_job_config(job_folder: str) -> Dict:
    """Load job configuration from a folder containing config.json and template.html.

    Args:
        job_folder: Path to the job folder

    Returns:
        Dict containing the job config merged over defaults.json:
        - spreadsheet_id / csv_file: data source
        - subject: Subject line (may contain template variables)
        - mode: "individual", "bcc" or "cc_grouped"
        - required_columns: List of required column names
        - template_vars: Template variables (defaults + job overrides)
        - template_file: Absolute path to template.html
        - signature_template: Rendered signature HTML ("" if disabled)

    Raises:
        SystemExit: If config.json or template.html is missing or invalid
    """
    job_path = Path(job_folder)

    if not job_path.exists():
        raise SystemExit(f"Job folder not found: {job_folder}")

    if not job_path.is_dir():
        raise SystemExit(f"Not a directory: {job_folder}")

    config_file = job_path / "config.json"
    template_file = job_path / "template.html"

    if not config_file.exists():
        raise SystemExit(f"config.json not found in: {job_folder}")

    if not template_file.exists():
        raise SystemExit(f"template.html not found in: {job_folder}")

    try:
        with open(config_file, "r", encoding="utf-8") as f:
            config = json.load(f)
    except json.JSONDecodeError as e:
        raise SystemExit(f"Invalid JSON in {config_file}: {e}")

    # job config overrides defaults.json; template_vars merge key-by-key
    defaults = load_defaults()
    config = {**defaults, **config}
    config["template_vars"] = {
        **defaults.get("template_vars", {}),
        **config.get("template_vars", {}),
    }

    csv_file = config.get("csv_file")
    has_sheets = ("spreadsheet_id" in config and "sheet_name" in config) or (
        "test_spreadsheet_id" in config and "test_sheet_name" in config
    )

    # Validate required fields (after defaults)
    required_fields = ["sender_email", "sender_name", "subject", "mode"]
    if not csv_file and not has_sheets:
        required_fields.extend(["spreadsheet_id", "sheet_name"])
    missing = [field for field in required_fields if field not in config]
    if missing:
        raise SystemExit(
            f"Missing required fields in config.json: {', '.join(missing)}"
        )

    # Validate mode
    try:
        Mode(config["mode"])
    except ValueError:
        valid_modes = [m.value for m in Mode]
        raise SystemExit(
            f"Invalid mode '{config['mode']}'. Must be one of: {', '.join(valid_modes)}"
        )

    # cc_grouped groups rows by this column and sends one mail per group
    if config["mode"] == Mode.CC_GROUPED.value and "group_column" not in config:
        raise SystemExit("mode 'cc_grouped' requires a 'group_column' in config.json")

    # 'use' (production) / 'test_use' (test) pick file or sheet and must point
    # at a configured source.
    for flag, prefix in (("use", ""), ("test_use", "test_")):
        if flag not in config:
            continue
        if config[flag] not in ("file", "sheet"):
            raise SystemExit(f"'{flag}' must be 'file' or 'sheet', got '{config[flag]}'")
        if config[flag] == "file" and config.get(f"{prefix}csv_file") is None:
            raise SystemExit(f"'{flag}' is 'file' but no '{prefix}csv_file' is set")
        if config[flag] == "sheet" and (
            f"{prefix}spreadsheet_id" not in config
            or f"{prefix}sheet_name" not in config
        ):
            raise SystemExit(
                f"'{flag}' is 'sheet' but {prefix}spreadsheet_id/{prefix}sheet_name not set"
            )

    # Set defaults for optional collections
    config.setdefault("required_columns", ["Email"])
    config.setdefault("template_vars", {})
    config.setdefault("column_mapping", {})
    config.setdefault("attachments", [])  # static files attached to every email
    config.setdefault("attachment_columns", [])  # per-row file paths from these columns
    for extra in ("cc", "bcc", "test_to"):  # cc/bcc on every mail; test_to for [t]est
        if extra in config and not isinstance(config[extra], list):
            raise SystemExit(f"'{extra}' must be a list of email addresses")
        config.setdefault(extra, [])
    limit = config.setdefault("limit", 0)  # max emails per run; 0 = all
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 0:
        raise SystemExit("'limit' must be a non-negative integer (0 = all)")
    # Test fields default to production values if not specified
    if csv_file:
        config.setdefault("test_csv_file", csv_file)
    elif "spreadsheet_id" in config and "sheet_name" in config and "test_csv_file" not in config:
        config.setdefault("test_sheet_name", config["sheet_name"])
        config.setdefault("test_spreadsheet_id", config["spreadsheet_id"])
    config["template_file"] = str(template_file.absolute())
    config["job_folder"] = str(job_path)  # for resolving dynamic attachment paths

    # Resolve + validate static attachments (relative to the job folder).
    resolved = []
    for a in config["attachments"]:
        path = (job_path / a).resolve()
        if not path.exists():
            raise SystemExit(f"Attachment not found: {path}")
        resolved.append(str(path))
    config["attachments"] = resolved

    # Signature name → signatures/<name>/signature.html ("" disables it).
    config["signature_template"] = ""
    if config.get("signature"):
        signature_file = SIGNATURES_DIR / config["signature"] / "signature.html"
        if not signature_file.exists():
            raise SystemExit(f"Signature not found: {signature_file}")
        config["signature_template"] = signature_file.read_text(encoding="utf-8")

    return config
