#!/usr/bin/env python3
"""Generate a self-contained HTML verification report from the offline suite.

This intentionally reports test results and scope only. It does not infer code
coverage from a slow or incomplete line tracer.
"""
from __future__ import annotations

import html
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "docs" / "audit_report.html"


def main() -> int:
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        env={**__import__("os").environ, "PYTHONDONTWRITEBYTECODE": "1", "KH_AUDIT_OFFLINE": "1"},
    )
    output = (proc.stdout or "") + (proc.stderr or "")
    summary = next(
        (line.strip() for line in reversed(output.splitlines()) if re.search(r"\b(in\s+[\d.]+s|no tests ran)\b", line)),
        "No pytest summary was emitted.",
    )
    counts = {"passed": 0, "failed": 0, "skipped": 0, "errors": 0}
    for name in counts:
        match = re.search(rf"\b(\d+)\s+{name}\b", summary)
        if match:
            counts[name] = int(match.group(1))
    modules = sorted(
        p.relative_to(ROOT / "src" / "khdiamon").as_posix()
        for p in (ROOT / "src" / "khdiamon").rglob("*.py")
    )
    timestamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    status = "PASS" if proc.returncode == 0 else "FAIL"
    safe_summary = html.escape(summary)
    module_rows = "".join(f"<li><code>{html.escape(m)}</code></li>" for m in modules)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text(
        f'''<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Khdiamon Downloader Premium — Offline Verification</title>
<style>body{{font:16px/1.55 system-ui,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;color:#202124}}h1{{font-size:1.5rem}}.status{{font-weight:700;color:{'#137333' if proc.returncode == 0 else '#b3261e'}}}table{{border-collapse:collapse}}td,th{{border:1px solid #ddd;padding:.45rem .8rem;text-align:left}}code{{background:#f3f4f6;padding:.1rem .25rem;border-radius:3px}}.note{{color:#555}}</style></head>
<body><h1>Khdiamon Downloader Premium — Offline Verification</h1>
<p class="note">Generated {html.escape(timestamp)} from this source checkout.</p>
<p class="status">Result: {status}</p>
<table><tr><th>Metric</th><th>Count</th></tr>
{''.join(f'<tr><td>{name.title()}</td><td>{counts[name]}</td></tr>' for name in counts)}
</table>
<p><strong>Pytest summary:</strong> <code>{safe_summary}</code></p>
<h2>Verification scope</h2>
<p>The suite uses offline fixtures/stubs and does not authenticate to or download from the live site. Passing tests verify the covered local behaviours only. They are not proof of complete security, live-site compatibility, account entitlement, or support for unsupported HLS formats.</p>
<p>Not verified: live WordPress/player/CDN markup, live account login, provider-specific stream behaviour, DNS rebinding resistance, cross-process queue locking, or encrypted credential storage.</p>
<h2>Python package modules</h2><ul>{module_rows}</ul>
<p class="note">This report contains no credential values, session data, captured account pages, or machine-specific absolute paths. No code-coverage percentage is claimed.</p>
</body></html>''',
        encoding="utf-8",
    )
    print(f"verification report written -> {REPORT}")
    print(summary)
    return proc.returncode


if __name__ == "__main__":
    raise SystemExit(main())
