#!/usr/bin/env python3
"""Audit frontend ↔ backend contract: scan JS fetch calls and compare to FastAPI routes.

Outputs:
- Endpoints called from JS but not defined in Python (missing)
- Endpoints defined in Python but not called from JS (unused — candidates for removal)

Usage:
    python scripts/audit_frontend_backend_contract.py
"""
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
JS_DIR = REPO / "src/advanced_trading_agent/web/static"
PY_FILE = REPO / "src/advanced_trading_agent/web/console.py"


def extract_js_endpoints():
    """Find all fetch('...') URLs and connectSSE('...') calls in JS files."""
    # Match: fetch('...') or connectSSE('...') or `fetch(`${VAR}...`)` template literals
    patterns = [
        re.compile(r"""fetch\(\s*['"`]([^'"`]+)['"`]"""),
        re.compile(r"""fetch\(\s*`\$\{([^}]+)\}([^`]+)`"""),
        re.compile(r"""connectSSE\(\s*['"`]([^'"`]+)['"`]"""),
        re.compile(r"""connectSSE\(\s*`\$\{([^}]+)\}([^`]+)`"""),
    ]
    endpoints = set()
    for js_file in JS_DIR.glob("*.js"):
        if js_file.name == "console.legacy.js":
            continue
        text = js_file.read_text(encoding="utf-8")
        for pat in patterns:
            for match in pat.findall(text):
                # Handle both single-string matches and (var, suffix) tuples
                if isinstance(match, tuple):
                    var, suffix = match
                    # Find the value of the variable in the same file
                    var_pattern = re.compile(rf"{re.escape(var)}\s*=\s*['\"]([^'\"]+)['\"]")
                    var_match = var_pattern.search(text)
                    if var_match:
                        path = var_match.group(1) + suffix
                    else:
                        continue
                else:
                    path = match
                # Strip query string
                path = path.split("?")[0]
                # Skip external URLs
                if path.startswith("http") or path.startswith("//"):
                    continue
                endpoints.add(path)
    return endpoints


def extract_py_routes():
    """Find all @app.{method}('/...') routes in console.py."""
    route_pattern = re.compile(r"""@app\.(?:get|post|put|delete|patch)\(\s*['"]([^'"`]+)['"]""")
    text = PY_FILE.read_text(encoding="utf-8")
    return set(route_pattern.findall(text))


def main():
    js_eps = extract_js_endpoints()
    py_eps = extract_py_routes()

    missing = js_eps - py_eps
    unused = py_eps - js_eps
    matched = js_eps & py_eps

    print("=" * 60)
    print("Frontend ↔ Backend Contract Audit · 2026-08-06")
    print("=" * 60)
    print(f"JS files scanned:   {len(list(JS_DIR.glob('*.js'))) - 1} (excl. console.legacy.js)")
    print(f"JS endpoints:      {len(js_eps)}")
    print(f"Python routes:     {len(py_eps)}")
    print(f"Matched:            {len(matched)}")
    print(f"Missing in backend: {len(missing)}")
    print(f"Unused in frontend: {len(unused)}")
    print()

    if missing:
        print("❌ Missing in backend (JS calls but no Python route):")
        for ep in sorted(missing):
            print(f"   {ep}")
        print()

    if unused:
        print("⚠️  Unused in frontend (Python defines but JS doesn't call):")
        for ep in sorted(unused):
            print(f"   {ep}")
        print()

    if not missing and not unused:
        print("✅ All endpoints aligned.")

    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
