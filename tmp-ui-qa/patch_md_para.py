"""utils.js md(): 重写段落处理 (干净 <p> 包裹, 无孤儿 </p>) + 块级元素识别."""
from pathlib import Path

p = Path("src/advanced_trading_agent/web/static/utils.js")
text = p.read_text(encoding="utf-8")

old = """  // 12) 段落与换行
  s = s.replace(/\\n{2,}/g, '</p><p>');
  s = s.replace(/\\n/g, '<br>');


  // 12.5) ETF 代码内联高亮 (513090.SH → chip; 在代码块还原前, 避免误伤 <pre>)
  s = s.replace(/\\b(\\d{6}\\.(?:SZ|SH))\\b/g, '<span class="etf-code-chip">$1</span>');
  // 13) 还原代码块"""

new = """  // 12) 段落与换行: \\n\\n → 段落边界; 行内 \\n → <br>
  //     (块级元素如 h1-6/ul/ol/blockquote/table/hr 不包 <p>, 避免孤儿 </p>)
  s = s.replace(/\\n{2,}/g, '\\u0001');
  s = s.replace(/\\n/g, '<br>');
  s = s.split('\\u0001').map((seg) => {
    const t = seg.trim();
    if (!t) return '';
    if (/^(?:<h[1-6][ >]|<ul[ >]|<ol[ >]|<blockquote[ >]|<table|<pre|<hr|<div|\\u0000CODE)/.test(t)) return seg;
    return `<p>${t}</p>`;
  }).join('');

  // 12.5) ETF 代码内联高亮 (513090.SH → chip; 在代码块还原前, 避免误伤 <pre>)
  s = s.replace(/\\b(\\d{6}\\.(?:SZ|SH))\\b/g, '<span class="etf-code-chip">$1</span>');
  // 13) 还原代码块"""

assert old in text, "md paragraph block not found"
text = text.replace(old, new, 1)
p.write_text(text, encoding="utf-8")
print("md paragraph rewrite applied")
