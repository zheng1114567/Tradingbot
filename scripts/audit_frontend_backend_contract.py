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
ROUTERS_DIR = REPO / "src/advanced_trading_agent/web/routers"


def _extract_endpoint_from_call(call_text: str, text: str, endpoints: set[str]) -> None:
    """从 fetch/apiFetch/connectSSE 的参数文本中提取端点 (支持常量与模板串).

    识别:
      - 字面量: fetch('/x') / fetch(`/x/${id}`)
      - 常量:   fetch(CONST) 其中 CONST 在文件内定义
      - 模板串: fetch(`${CONST}/${id}`) 其中 CONST 在文件内定义
    命中即写入 *endpoints* (已剥离查询串/路径参数段)。
    """
    arg = call_text.strip()
    path: str | None = None
    if (arg.startswith("`") or arg.startswith("'")) and "${" not in arg:
        # 字符串/模板字面量 (无常量): 取引号内内容
        quote = arg[0]
        inner = arg[1:].split(quote)[0]
        path = inner
    elif arg.startswith("`") and "${" in arg and not re.match(r"`\s*\$\{", arg):
        # 2026-08-09 (审计盲区修复): 字面量开头 + 路径参数模板串
        # ``/api/v1/roundtable/conversations/${id}`` — 旧逻辑只解析常量开头
        # 的模板串, 漏检 main.js 的 conversations 调用。常量开头的
        # ```${CONST}/...``` 仍走下方 else (变量解析)。
        inner = arg[1:].split("`")[0]
        path = inner
    else:
        # 常量引用: CONST 或 `${CONST}...` 或 `...${CONST}...`
        # 剥掉外层反引号再解析
        inner = arg
        if inner.startswith("`") and inner.endswith("`"):
            inner = inner[1:-1]
        m = re.match(r"^\$?\{?\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}?", inner)
        if not m:
            return
        var = m.group(1)
        const_pattern = re.compile(
            rf"const\s+{re.escape(var)}\s*=\s*['\"`]([^'\"`]+)['\"`]"
        )
        cm = const_pattern.search(text)
        if not cm:
            return  # 变量定义在本文件之外 (import) 或非端点 — 静默跳过
        suffix = inner[m.end() :].strip()
        path = cm.group(1) + suffix

    if path is None:
        return
    # 剥离路径参数段 / 动态查询: ${...} 与 ?...
    path = re.sub(r"\$\{[^}]+\}", "", path)
    path = re.sub(r"\?.*", "", path)
    path = path.strip().strip('"').strip("'").strip("`")
    # 剥离模板路径参数段剥离后残留的尾斜杠: /api/.../conversations/
    path = path.rstrip("/")
    if not path.startswith("/") or path.startswith("//"):
        return
    endpoints.add(path)


def extract_js_endpoints():
    """Find all endpoints called from JS via fetch / apiFetch / connectSSE.

    支持: 字面量 URL、同文件常量 (fetch(CONST))、模板串 (`${CONST}/...`)、
    查询串剥离。跨文件 import 的常量 (如 api.js 内部) 由 api.js 自身
    的调用覆盖, 此处只解析调用点所在文件能解析的常量。
    """
    call_pattern = re.compile(
        r"""(?:fetch|apiFetch|connectSSE)\s*\(\s*((?:[^,()]|\([^)]*\)|`[^`]*`)*)"""
    )
    endpoints: set[str] = set()
    for js_file in sorted(JS_DIR.glob("*.js")):
        if js_file.name in {"console.legacy.js", "api.js"}:
            continue
        text = js_file.read_text(encoding="utf-8")
        for match in call_pattern.findall(text):
            _extract_endpoint_from_call(match, text, endpoints)
    return endpoints


def extract_py_routes():
    """Find all ``@app.{method}`` routes in console.py and ``@router.{method}``
    routes in web/routers/*.py (prefix included)."""
    route_pattern = re.compile(
        r"""@(?:app|router)\.(?:get|post|put|delete|patch)\(\s*['"]([^'"`]+)['"]"""
    )
    prefix_pattern = re.compile(r"""APIRouter\(\s*prefix\s*=\s*['"]([^'"]+)['"]""")
    routes: set[str] = set()
    for path, is_console in ((PY_FILE, True),):
        text = path.read_text(encoding="utf-8")
        if is_console:
            routes.update(route_pattern.findall(text))
    for router_file in sorted(ROUTERS_DIR.glob("*.py")):
        text = router_file.read_text(encoding="utf-8")
        prefix = prefix_pattern.search(text)
        prefix = prefix.group(1) if prefix else ""
        for route in route_pattern.findall(text):
            routes.add(prefix + route)
    return routes


def _normalize_path(path: str) -> str:
    """Normalize path params (``{conversation_id}`` vs ``${...}``) to ``{id}``."""
    return re.sub(r"\{[^}]+\}", "{id}", path)


def main():
    js_eps = extract_js_endpoints()
    py_eps = extract_py_routes()

    # Compare on normalized path-param form so template URLs like
    # ``/api/v1/roundtable/conversations/${id}`` match ``/{conversation_id}``.
    js_norm = {_normalize_path(p) for p in js_eps}
    py_norm = {_normalize_path(p) for p in py_eps}

    # JS 端点 ``/api/v1/x/conversations`` 用变量拼接子路径 (``/api/v1/x/conversations/${id}``),
    # 剥掉参数段后等于父路径; 若它是某个 Python 端点 (含路径参数) 的前缀, 视为匹配。
    py_prefix_norm = {p for p in py_norm}
    js_matched_by_prefix: set[str] = set()
    for jp in js_norm:
        for pp in py_prefix_norm:
            if jp != pp and pp.startswith(jp + "/"):
                # 2026-08-09 (审计 bug 修复): 前缀匹配应把 **py 端点** (带路径
                # 参数, 如 /roundtable/conversations/{id}) 加入 matched — 旧代码
                # 误加 jp (JS 端点, 已在前缀本身), 导致带参数的 py 端点永远
                # 报 unused。
                js_matched_by_prefix.add(pp)
                break

    matched = (js_norm & py_norm) | js_matched_by_prefix
    missing = js_norm - matched
    unused = py_norm - matched

    print("=" * 60)
    print("Frontend ↔ Backend Contract Audit · 2026-08-06")
    print("=" * 60)
    print(
        f"JS files scanned:   {len(list(JS_DIR.glob('*.js'))) - 1} (excl. console.legacy.js)"
    )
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
