"""彻底重写 utils.js 步骤 7 表格块 (步骤 129..141) 为纯单行实现."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/utils.js")
data = p.read_bytes()

marker = b"  // 7) \xe8\xa1\xa8\xe6\xa0\xbc"
start = data.find(marker)
assert start != -1, "table comment not found"

end_marker = b"  });"
end = data.find(end_marker, start + len(marker))
assert end != -1, "block terminator not found"

new_block = (
    b"  // 7) \xe8\xa1\xa8\xe6\xa0\xbc\r\n"
    b"  s = s.replace(/(\\|[^\\n]*\\|)\\n\\|(?:[-:\\s]+\\|)+\\n([\\s\\S]*?)(?=\\n\\n|$)/g, "
    b"(_, headerLine, bodyBlock) => {\r\n"
    b"    const html = _renderTable(`${headerLine}\\n${bodyBlock.replace(/^[\\s\\S]*?\\n\\|/, '|')}`);\r\n"
    b"    if (!html) return _;\r\n"
    b"    return `\\n${html}\\n`;\r\n"
    b"  });"
)

data = data[:start] + new_block + data[end + len(end_marker):]
p.write_bytes(data)
print(f"rewrote table block bytes {start}..{end + len(end_marker)}")
