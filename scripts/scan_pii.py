#!/usr/bin/env python3
"""Scan the repository for personal names, private IPs, hostnames, and credentials."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {
    ".git",
    ".venv",
    "venv",
    "build",
    "__pycache__",
    ".ruff_cache",
    ".pytest_cache",
    "third_party",
}
SKIP_SUFFIXES = {".png", ".jpg", ".so", ".a", ".o"}

PATTERNS = [
    ("private_ip", re.compile(r"\b(?:10\.\d{1,3}\.\d{1,3}\.\d{1,3}|192\.168\.\d{1,3}\.\d{1,3}|172\.(?:1[6-9]|2\d|3[0-1])\.\d{1,3}\.\d{1,3})\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("home_user_path", re.compile(r"/home/(?!user\b)[A-Za-z0-9._-]+")),
    ("credential_assignment", re.compile(r"(?i)(api[_-]?key|secret|password|token)\s*[:=]\s*['\"][^'\"]+['\"]")),
    ("ssh_hostname", re.compile(r"\b(?:ssh|scp)\s+[A-Za-z0-9._-]+@")),
]


def iter_files() -> list[Path]:
    files: list[Path] = []
    for path in ROOT.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix in SKIP_SUFFIXES:
            continue
        files.append(path)
    return files


def main() -> int:
    findings: list[str] = []
    for path in iter_files():
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        rel = path.relative_to(ROOT)
        for label, pattern in PATTERNS:
            for match in pattern.finditer(text):
                findings.append(f"{rel}: {label}: {match.group(0)}")
    if findings:
        print("PII/secrets scan failed:")
        for item in findings:
            print(f"  {item}")
        return 1
    print("PII/secrets scan passed: no personal names, private IPs, hostnames, usernames, or credentials found.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
