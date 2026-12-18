"""Non-negotiables enforced as tests: nothing sends, boundary holds, secrets stay out."""

import ast
import re
from pathlib import Path

from docsdue_voice.config import Settings
from docsdue_voice.tools.declarations import declarations

ROOT = Path(__file__).resolve().parents[1]
CODE = [p for d in ("src", "scripts", "tests") for p in (ROOT / d).rglob("*.py")]
SENDING_MODULES = {"smtplib", "yagmail", "sendgrid", "twilio", "mailgun", "pywhatkit",
                   "mailjet_rest", "postmarker", "boto3"}  # fmt: skip
# Method names fixed by google.genai.live.AsyncSession (Gemini wire calls, not messaging).
# Our Protocol and fake must mirror them; every other function name is held to the rule.
SDK_MANDATED = {"send_realtime_input", "send_tool_response", "send_client_content"}
DOCSDUE_CORE = {"api", "mdb", "requirements", "extraction", "drafts", "intake", "evalkit"}


def _imports(path: Path) -> set[str]:
    roots = set()
    for node in ast.walk(ast.parse(path.read_text("utf-8"))):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
            if node.module.startswith("email") and any(
                "mime" in a.name.lower() or "message" in a.name.lower() for a in node.names
            ):
                roots.add("email-sending")
    return roots


def test_no_mail_or_messaging_imports():
    for p in CODE:
        bad = _imports(p) & (SENDING_MODULES | {"email-sending"})
        assert not bad, f"{p.relative_to(ROOT)} imports {bad}"


def test_no_forbidden_route_function_or_tool_names(tmp_path):
    from docsdue_voice.app import create_app

    app = create_app(Settings(gemini_api_key="placeholder", db_path=str(tmp_path / "v.db"),
                              _env_file=None))  # fmt: skip
    route_bad = re.compile(r"send|smtp|whatsapp", re.I)
    for r in app.routes:
        assert not route_bad.search(getattr(r, "path", "")), r.path
        assert not route_bad.search(getattr(getattr(r, "endpoint", None), "__name__", "")), r
    tool_bad = re.compile(r"send|email|smtp|whatsapp|approve|upload", re.I)
    for d in declarations():
        assert not tool_bad.search(d.name) and not tool_bad.search(d.description)
    for p in (ROOT / "src").rglob("*.py"):  # no function or method named like a send path
        for node in ast.walk(ast.parse(p.read_text("utf-8"))):
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                if node.name in SDK_MANDATED:
                    continue
                assert not route_bad.search(node.name), f"{p.name}:{node.name}"


def test_no_docsdue_core_imports():
    for p in CODE:
        bad = _imports(p) & DOCSDUE_CORE
        assert not bad, f"{p.relative_to(ROOT)} imports DocsDue core {bad}"


def test_gitignore_covers_secrets_and_data():
    lines = {ln.strip() for ln in (ROOT / ".gitignore").read_text().splitlines()}
    assert {".env", "var/", ".venv/", "eval/datasets/", "tests/fixtures/audio/*.wav"} <= lines


def test_env_example_and_repo_hold_no_real_key():
    env = dict(
        ln.split("=", 1) for ln in (ROOT / ".env.example").read_text().splitlines()
        if ln and not ln.startswith("#")
    )  # fmt: skip
    assert env["GEMINI_API_KEY"] == ""
    assert set(env) >= {k.upper() for k in Settings.model_fields}  # every key listed
    key_shape = re.compile(r"AIza[0-9A-Za-z_\-]{35}")
    for p in ROOT.rglob("*"):
        if p.is_file() and not {".git", ".venv", "var"} & set(p.parts) and p.suffix != ".wav":
            assert not key_shape.search(p.read_text("utf-8", errors="ignore")), p
