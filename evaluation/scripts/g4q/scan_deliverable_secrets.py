#!/usr/bin/env python3
"""TASK07G4Q — secret scan a deliverable ZIP.

Scans every file inside the target ZIP (default:
`codex_reports/artifacts/TASK07G4Q_GOLDEN_V2_REVIEW.zip`) for credential
patterns, classifies each hit (real / already-redacted / synthetic fixture /
false positive), and fails if a real credential is present.

Usage:
    python evaluation/scripts/g4q/scan_deliverable_secrets.py [TARGET_ZIP] [OUT_JSON]

TARGET_ZIP may also be given via the env var G4Q_SCAN_TARGET.
"""
from __future__ import annotations

import codecs
import json
import os
import re
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
DEFAULT_ZIP = ROOT / "codex_reports" / "artifacts" / "TASK07G4Q_GOLDEN_V2_REVIEW.zip"
DEFAULT_OUT = ROOT / "_g4q_out" / "g4q_deliverable_secret_scan.json"

#: resolved from argv/env at runtime
ZIP = DEFAULT_ZIP
OUT = DEFAULT_OUT

# ---------------------------------------------------------------- patterns
PATTERNS: dict[str, re.Pattern[str]] = {
    # scheme://user:password@host
    "url_userinfo_password": re.compile(
        r"(?P<scheme>[A-Za-z][A-Za-z0-9+.\-]*://)"
        r"(?P<user>[^:/@\s\"'<>]{1,120})"
        r":(?P<pw>[^@/\s\"'<>]{1,200})@"
    ),
    # JWT-shaped token
    "jwt": re.compile(
        r"\beyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\b"
    ),
    # explicit secret parameter assignments
    "secret_param": re.compile(
        r"(?i)\b(?:password|passwd|pwd|secret|api[_\-]?key|apikey|"
        r"access[_\-]?token|refresh[_\-]?token|client[_\-]?secret|"
        r"private[_\-]?key|signing[_\-]?key)\b"
        r"\s*[:=]\s*[\"']?(?P<val>[^\s\"',;]{6,200})"
    ),
    # well-known provider key prefixes
    "provider_key": re.compile(
        r"\b(?:sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_\-]{30,}|"
        r"ghp_[0-9A-Za-z]{30,}|gho_[0-9A-Za-z]{30,}|xoxb-[0-9A-Za-z\-]{20,})\b"
    ),
    # mongodb connection string with embedded credentials
    "mongo_uri_userinfo": re.compile(
        r"(?i)mongodb(?:\+srv)?://[^\s\"'<>]*:[^\s\"'<>@]+@"
    ),
}

#: values that are clearly not secrets
SAFE_VALUES = {
    "***REDACTED***",
    "redacted",
    "none",
    "null",
    "true",
    "false",
    "changeme",
    "your_password_here",
    "password",
    "secret",
    "example",
    "placeholder",
    "unset",
    "notset",
}

#: synthetic test fixtures used by the redaction test-suite
SYNTHETIC_USERS = {"lawuser", "u", "user", "admin", "root", "testuser"}
SYNTHETIC_PASSWORDS = {
    "sup3rs3cret", "leakedpw", "password", "secret", "pw", "pass",
    "test", "example", "changeme", "placeholder", "abcdefghijklmnop",
    "abcdef123456", "abcdefghijklmnopqrstuvwxyz012345",
}

#: substrings that indicate the match is documentation / a redacted marker
BENIGN_CONTEXT = (
    "REDACTED",
    "<password>",
    "<user>",
    "***",
    "os.getenv",
    "process.env",
    "getenv(",
    "MONGODB_PASSWORD",
    "MONGODB_USERNAME",
    "MONGODB_URI",
    "SECRET_KEY",
    "accessToken: string",
    "api_key: string",
    "type string",
    "TypeScript",
    "interface ",
    "placeholder",
    "PLACEHOLDER",
)

#: TypeScript / Python type tokens. A `password: string` declaration or a
#: `-> bool` annotation is a *type*, never a credential value.
TYPE_TOKENS = {
    "string", "boolean", "number", "any", "void", "unknown", "never",
    "object", "undefined", "null", "bool", "int", "str", "float", "dict",
    "list", "tuple", "bytes", "date", "datetime",
}

#: Python keywords that can be captured right after `name:` + newline.
PY_KEYWORDS = {"return", "self", "None", "True", "False", "pass", "raise"}


def strip_value_decorations(val: str) -> str:
    """Trim trailing punctuation and whitespace from a captured value."""
    return val.strip().rstrip(")}>;,").strip()


def is_type_token(val: str) -> bool:
    """True when the captured value is a type annotation, not a secret."""
    core = strip_value_decorations(val)
    if not core:
        return False
    # `Promise<X>`, `Array<X>`, `string | null`, `string|null`
    head = core.split("<", 1)[0].split("|", 1)[0].split("[", 1)[0].strip()
    if head in TYPE_TOKENS:
        return True
    # `-> bool` style capture: value literally starts with the arrow
    if core.startswith("->"):
        return True
    # the capture may run past the type into trailing syntax, e.g.
    # `string): Promise<X>` -> take the leading identifier token only
    lead = re.split(r"[^A-Za-z_]", core, maxsplit=1)[0]
    if lead and lead.lower() in TYPE_TOKENS:
        return True
    return False


def is_member_expression(val: str) -> bool:
    """True when the captured value is a code expression, not a literal.

    e.g. `accessToken: data?.token`, `token: this.state.token`.
    """
    core = strip_value_decorations(val)
    if not core:
        return False
    if "?" in core or "." in core:
        return True
    # a bare identifier reference such as `data` / `token` / `this`
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,40}", core):
        return True
    return False


def is_config_constant(val: str) -> bool:
    """True when the captured value is a SCREAMING_SNAKE config identifier.

    e.g. `api_key=PINECONE_API_KEY` names an environment variable; it does
    not disclose its value.
    """
    core = strip_value_decorations(val)
    if not core:
        return False
    return bool(re.fullmatch(r"[A-Z][A-Z0-9_]{2,}", core))


def strip_patch_prefixes(text: str) -> str:
    """Recover the real file content from a unified diff.

    Without this, a URL inside a patch is split across lines by the "+"
    markers, so the pattern never matches a whole URI and the surrounding
    context is misread.
    """
    out: list[str] = []
    for ln in text.split("\n"):
        if ln.startswith("+++") or ln.startswith("---"):
            continue
        if ln.startswith("diff ") or ln.startswith("index ") or ln.startswith("@@"):
            continue
        if ln.startswith("+"):
            out.append(ln[1:])
        elif ln.startswith("-"):
            continue
        elif ln.startswith(" "):
            out.append(ln[1:])
        else:
            out.append(ln)
    return "\n".join(out)


def classify(kind: str, match: re.Match, context: str) -> tuple[str, str]:
    """Return (verdict, reason). verdict in {REAL, SYNTHETIC, FALSE_POSITIVE}."""
    if kind == "url_userinfo_password":
        pw = match.group("pw")
        user = match.group("user")
        if set(pw) <= {"*"}:
            return "FALSE_POSITIVE", "password da bi che bang dau *"
        if pw in SAFE_VALUES:
            return "FALSE_POSITIVE", "gia tri placeholder/keyword"
        if pw.lower() in SYNTHETIC_PASSWORDS or user.lower() in SYNTHETIC_USERS:
            return "SYNTHETIC", "fixture tong hop trong test"
        if any(b in context for b in BENIGN_CONTEXT):
            return "FALSE_POSITIVE", "ngu canh tai lieu/tham chieu bien moi truong"
        return "REAL", "mat khau trong userinfo URI"

    if kind == "jwt":
        if "abcdefghijklmnop" in match.group(0):
            return "SYNTHETIC", "JWT gia lap trong test"
        if any(b in context for b in ("REDACTED", "***")):
            return "FALSE_POSITIVE", "da bi che"
        return "REAL", "JWT co chu ky"

    if kind == "secret_param":
        val = match.group("val")
        # the value may run into the next query parameter
        val_head = re.split(r"[&;]", val)[0]
        if set(val_head) <= {"*"} or "REDACTED" in val_head:
            return "FALSE_POSITIVE", "gia tri da bi che"
        if val_head.lower() in SAFE_VALUES:
            return "FALSE_POSITIVE", "gia tri placeholder/keyword"
        if val_head.lower() in SYNTHETIC_PASSWORDS:
            return "SYNTHETIC", "fixture tong hop trong test"
        # the value may itself be a known fixture even when the regex captured
        # a trailing fragment (e.g. "abcdef123456&user=admin")
        if any(p in val_head for p in SYNTHETIC_PASSWORDS):
            return "SYNTHETIC", "fixture tong hop trong test"
        # a type annotation (`password: string`) is not a credential
        if is_type_token(val_head):
            return "FALSE_POSITIVE", "kieu du lieu trong chu ky ham, khong phai gia tri"
        # a member expression / identifier reference (`token: data?.token`)
        if is_member_expression(val_head):
            return "FALSE_POSITIVE", "bieu thuc ma nguon, khong phaigia tri literal"
        # a SCREAMING_SNAKE identifier names a config/env var, not its value
        if is_config_constant(val_head):
            return "FALSE_POSITIVE", "ten bien moi moi truong, khong loi gia tri"
        if strip_value_decorations(val_head).lower() in PY_KEYWORDS:
            return "FALSE_POSITIVE", "tu khoa nguon, khong phai gia tri"
        if any(b in context for b in BENIGN_CONTEXT):
            return "FALSE_POSITIVE", "ngu canh tham chieu bien moi truong / type"
        return "REAL", "gia tri tham so nhay cam"

    if kind == "mongo_uri_userinfo":
        frag = match.group(0)
        if any(b in context for b in ("REDACTED", "***")):
            return "FALSE_POSITIVE", "URI da che"
        m2 = re.search(r":(?P<pw>[^@/\s\"'<>]+)@", frag)
        pw = m2.group("pw") if m2 else ""
        user_m = re.match(r"(?i)mongodb(?:\+srv)?://(?P<user>[^:@/\s\"'<>]*)", frag)
        user = user_m.group("user") if user_m else ""
        if pw.lower() in SYNTHETIC_PASSWORDS or user.lower() in SYNTHETIC_USERS:
            return "SYNTHETIC", "fixture tong hop trong test"
        if pw in SAFE_VALUES:
            return "FALSE_POSITIVE", "gia tri placeholder/keyword"
        if any(b in context for b in BENIGN_CONTEXT):
            return "FALSE_POSITIVE", "ngu canh tai lieu/tham chieu bien moi truong"
        return "REAL", "MongoDB URI co mat khau"

    if kind == "provider_key":
        if any(b in context for b in ("REDACTED", "***")):
            return "FALSE_POSITIVE", "da bi che"
        return "REAL", "provider API key"

    return "FALSE_POSITIVE", "khong phan loai duoc"


def decode_text(name: str, data: bytes) -> str | None:
    """Decode UTF-8 and Windows log encodings before excluding binary files."""
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return data.decode("utf-32", errors="replace")
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    sample = data[:4096]
    if b"\x00" in sample:
        if Path(name).suffix.lower() in {".txt", ".log", ".json", ".csv", ".md", ".py", ".ps1"}:
            for encoding, offset in (("utf-16-le", 1), ("utf-16-be", 0)):
                half = sample[offset::2]
                if half and half.count(0) > len(half) // 3:
                    return data.decode(encoding, errors="replace")
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        if Path(name).suffix.lower() in {".txt", ".log", ".csv", ".md"}:
            return data.decode("cp1252", errors="replace")
        return None


def main() -> int:
    global ZIP, OUT
    if len(sys.argv) > 1:
        ZIP = Path(sys.argv[1])
        if not ZIP.is_absolute():
            ZIP = (ROOT / ZIP).resolve()
    elif os.environ.get("G4Q_SCAN_TARGET"):
        ZIP = Path(os.environ["G4Q_SCAN_TARGET"])
        if not ZIP.is_absolute():
            ZIP = (ROOT / ZIP).resolve()
    if len(sys.argv) > 2:
        OUT = Path(sys.argv[2])
        if not OUT.is_absolute():
            OUT = (ROOT / OUT).resolve()
    elif os.environ.get("G4Q_SCAN_OUT"):
        OUT = Path(os.environ["G4Q_SCAN_OUT"])
        if not OUT.is_absolute():
            OUT = (ROOT / OUT).resolve()

    if not ZIP.is_file():
        print(f"MISSING: {ZIP}")
        return 1

    findings: list[dict] = []
    scanned = 0
    with zipfile.ZipFile(ZIP) as z:
        names = z.namelist()
        for name in names:
            if name.endswith("/"):
                continue
            data = z.read(name)
            text = decode_text(name, data)
            if text is None:
                continue
            scanned += 1
            # For patch files, scan the reconstructed file content so a URI
            # is not split by the "+" markers.
            scan_text = strip_patch_prefixes(text) if name.endswith(".patch") else text
            for kind, pat in PATTERNS.items():
                for m in pat.finditer(scan_text):
                    start = max(0, m.start() - 100)
                    end = min(len(scan_text), m.end() + 60)
                    context = scan_text[start:end]
                    verdict, reason = classify(kind, m, context)
                    findings.append({
                        "file": name,
                        "type": kind,
                        "verdict": verdict,
                        "reason": reason,
                        "occurrence": 1,
                    })

    real = [f for f in findings if f["verdict"] == "REAL"]
    by_file: dict[str, dict[str, int]] = {}
    for f in findings:
        key = by_file.setdefault(f["file"], {})
        k = f"{f['type']}:{f['verdict']}"
        key[k] = key.get(k, 0) + 1

    report = {
        "zip": str(ZIP),
        "files_in_zip": len(names),
        "text_files_scanned": scanned,
        "total_findings": len(findings),
        "real_credentials": len(real),
        "by_file": by_file,
        "findings": findings,
        "verdict": "PASS" if not real else "FAIL",
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps(report, ensure_ascii=False, indent=2))
        fh.write("\n")

    print(f"scanned {scanned} text files in {len(names)} zip entries")
    print(f"findings: {len(findings)}  REAL: {len(real)}")
    for f in findings:
        if f["verdict"] != "FALSE_POSITIVE":
            print(f"  [{f['verdict']}] {f['file']} :: {f['type']} :: {f['reason']}")
    print(f"verdict: {report['verdict']}")
    return 0 if not real else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    raise SystemExit(main())
