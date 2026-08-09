"""Fix broken multi-line regex in utils.js — byte-level, CRLF-safe."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/utils.js")
data = p.read_bytes()

broken = (
    b"s = s.replace(/(\\|[^\r\n]*\\|)\r\n\\|(?:[-:\\s]+\\|)+\r\n"
    b"([\\s\\S]*?)(?=\r\n\r\n|$)/g, (_, headerLine, bodyBlock) => {"
)
fixed = (
    b"s = s.replace(/(\\|[^\\n]*\\|)\\n\\|(?:[-:\\s]+\\|)+\\n"
    b"([\\s\\S]*?)(?=\\n\\n|$)/g, (_, headerLine, bodyBlock) => {"
)

if broken in data:
    data = data.replace(broken, fixed)
    print("fixed CRLF-variant")
elif b"([\\s\\S]*?)(?=\\n\\n|$)/g" in data:
    print("already fixed")
else:
    # 兜底: 行级重写 (任意换行风格)
    import re
    pattern = re.compile(
        rb"  // 7\) \xe8\xa1\xa8\xe6\xa0\xbc\r?\n"
        rb"  s = s\.replace\(/\(\\\|\[\^[^\n]*\n[^\n]*"
    )
    m = pattern.search(data)
    if not m:
        raise SystemExit("cannot locate broken block")
    start = m.start()
    # 从 start 找到块尾 "  });"
    end_marker = b"  });"
    end = data.find(end_marker, start)
    assert end != -1
    new_block = (
        b"  // 7) \xe8\xa1\xa8\xe6\xa0\xbc\r\n"
        b"  s = s.replace(/(\\|[^\\n]*\\|)\\n\\|(?:[-:\\s]+\\|)+\\n"
        b"([\\s\\S]*?)(?=\\n\\n|$)/g, (_, headerLine, bodyBlock) => {\r\n"
        b"    const html = _renderTable(`${headerLine}\\n${bodyBlock.replace(/^[\\s\\S]*?\\n\\|/, '|')}`);\r\n"
        b"    if (!html) return _;\r\n"
        b"    return `\\n${html}\\n`;\r\n"
        b"  });"
    )
    data = data[:start] + new_block + data[end + len(end_marker):]
    print("rewrote block byte-level")

p.write_bytes(data)
print("written", len(data), "bytes")
