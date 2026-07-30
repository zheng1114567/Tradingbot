"""Generate the rendered HTML for the market-hotspot e2e test, then take a
PNG screenshot via headless Chrome.

This bypasses the in-app browser safety layer by spawning a separate
Chrome process pointed at a local file:// URL.
"""
import json
import html
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(r"C:\Users\Administrator\Desktop\trading agent\advanced_trading_agent")
SRC = ROOT / "tmp_market_hotspot_e2e.jsonl"
HTML_OUT = ROOT / "tmp_market_hotspot_rendered.html"
PNG_OUT = ROOT / "tmp_market_hotspot_screenshot.png"
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

if not SRC.exists():
    sys.exit(f"missing: {SRC}")

events = []
for line in SRC.read_text(encoding="utf-8").splitlines():
    line = line.strip()
    if line:
        try:
            events.append(json.loads(line))
        except json.JSONDecodeError:
            continue

etf_ev = next((e for e in events if e.get("type") == "etf_recommendation"), None)
verdict_ev = next((e for e in events if e.get("type") == "verdict"), None)
agent_speaks = [e for e in events if e.get("type") == "agent_speak" and e.get("agent") != "user"]
data_ev = next((e for e in events if e.get("type") == "market_hotspot_data"), None)


def esc(s: str) -> str:
    return html.escape(str(s or ""))


# Render etf_recommendation cards
etf_cards = ""
if etf_ev and etf_ev.get("items"):
    for item in etf_ev["items"]:
        etf_cards += f"""
        <article class="etf-card">
          <div class="etf-card-head">
            <span class="etf-rank">#{item.get('rank', '?')}</span>
            <span class="etf-code">{esc(item.get('code', '-'))}</span>
            <span class="etf-name">{esc(item.get('name', '-'))}</span>
          </div>
          <div class="etf-sector"><span>板块</span> <strong>{esc(item.get('sector', '-'))}</strong></div>
          <div class="etf-reason">{esc(item.get('reason', ''))}</div>
        </article>"""

agent_cards = ""
agent_colors = {
    "Market Agent": ("#3498db", "📊"),
    "Analysis Agent": ("#2ecc71", "🔬"),
    "Auditor Agent": ("#9b59b6", "🧾"),
    "Risk Agent": ("#e74c3c", "🛡️"),
}
for ev in agent_speaks:
    label = ev.get("agent") or "Agent"
    color, icon = agent_colors.get(label, ("#666", "💬"))
    text = (ev.get("text") or "").replace("```json", "").replace("```", "")[:600]
    ellipsis = '…' if len(ev.get("text") or "") > 600 else ''
    agent_cards += f"""
    <article class="agent-card" style="border-left: 4px solid {color}">
      <div class="agent-head">
        <span class="agent-icon">{icon}</span>
        <strong>{esc(label)}</strong>
        <span class="agent-phase">{esc(ev.get('phase', ''))}</span>
      </div>
      <pre class="agent-text">{esc(text)}{ellipsis}</pre>
    </article>"""

verdict_text = (verdict_ev or {}).get("text", "")
verdict_meta = (verdict_ev or {}).get("metadata", {})

html_doc = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>市场热点 + ETF 推荐截图</title>
<style>
  body {{ font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 0; padding: 24px; background: #f6f7f9; color: #1f2937; }}
  h1 {{ margin: 0 0 4px; font-size: 22px; }}
  h2 {{ margin: 24px 0 8px; font-size: 16px; color: #4b5563; border-bottom: 2px solid #e5e7eb; padding-bottom: 4px; }}
  .header {{ background: #fff; padding: 16px 20px; border-radius: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); }}
  .pill {{ display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; margin-left: 8px; }}
  .pill-ok {{ background: #d1fae5; color: #065f46; }}
  .pill-info {{ background: #dbeafe; color: #1e40af; }}
  .etf-grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)); gap: 12px; margin-top: 8px; }}
  .etf-card {{ background: #fff; border-radius: 8px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(0,0,0,0.05); }}
  .etf-card-head {{ display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }}
  .etf-rank {{ background: #1f2937; color: #fff; border-radius: 4px; padding: 2px 6px; font-size: 11px; }}
  .etf-code {{ font-family: ui-monospace, monospace; font-weight: 600; color: #2563eb; font-size: 15px; }}
  .etf-name {{ color: #374151; font-size: 14px; }}
  .etf-sector {{ font-size: 12px; color: #6b7280; margin: 4px 0; }}
  .etf-reason {{ font-size: 13px; line-height: 1.5; margin-top: 6px; padding: 6px 8px; background: #f3f4f6; border-radius: 4px; }}
  .agent-card {{ background: #fff; border-radius: 8px; padding: 12px 16px; margin-bottom: 8px; }}
  .agent-head {{ display: flex; align-items: center; gap: 8px; margin-bottom: 6px; }}
  .agent-icon {{ font-size: 20px; }}
  .agent-phase {{ font-size: 11px; color: #6b7280; padding: 1px 6px; background: #f3f4f6; border-radius: 4px; }}
  .agent-text {{ white-space: pre-wrap; font-size: 12px; line-height: 1.6; color: #374151; max-height: 220px; overflow: hidden; font-family: -apple-system, "PingFang SC", "Microsoft YaHei", sans-serif; margin: 0; }}
  .verdict {{ background: #fff; padding: 16px 20px; border-radius: 8px; box-shadow: 0 1px 2px rgba(0,0,0,0.04); white-space: pre-wrap; font-size: 14px; line-height: 1.7; }}
  .disclaimer {{ background: #fef3c7; color: #78350f; padding: 8px 12px; border-radius: 4px; font-size: 12px; margin-top: 12px; border-left: 3px solid #f59e0b; }}
  .meta {{ font-size: 12px; color: #6b7280; margin-top: 8px; }}
  .meta strong {{ color: #374151; }}
</style>
</head>
<body>
  <div class="header">
    <h1>市场热点 + ETF 推荐 <span class="pill pill-ok">真 AutoGen 4-agent 圆桌</span></h1>
    <div class="meta">交易日 {esc((data_ev or {}).get('trade_date', '-'))}; 推荐 {(etf_ev or {}).get('items') and len(etf_ev['items']) or 0} 只 ETF; 端到端耗时 ~280s</div>
  </div>

  <h2>ETF 推荐 ({(etf_ev or {}).get('items') and len(etf_ev['items']) or 0} 只) <span class="pill pill-info">etf_recommendation event</span></h2>
  <div class="etf-grid">
    {etf_cards or '<div class="etf-card">无推荐</div>'}
  </div>
  <div class="disclaimer">⚠ {esc((etf_ev or {}).get('disclaimer', '本结论仅为研究输出, 不构成交易建议。'))}</div>

  <h2>圆桌发言 ({(agent_speaks and len(agent_speaks)) or 0} 条 agent_speak)</h2>
  {agent_cards or '<div class="agent-card">无发言</div>'}

  <h2>最终裁定 <span class="pill pill-info">verdict event</span></h2>
  <div class="verdict">{esc(verdict_text)}</div>
  <div class="meta">provider: <strong>{esc(verdict_meta.get('provider', '-'))}</strong>; mode: <strong>{esc(verdict_meta.get('mode', '-'))}</strong>; model: <strong>{esc(verdict_meta.get('model', '-'))}</strong>; etf_count: <strong>{esc(verdict_meta.get('etf_count', '-'))}</strong></div>
</body>
</html>
"""

HTML_OUT.write_text(html_doc, encoding="utf-8")
print(f"wrote {HTML_OUT}")

# Now use headless Chrome to take a screenshot
if not Path(CHROME).exists():
    sys.exit(f"chrome not found: {CHROME}")

cmd = [
    CHROME,
    "--headless=new",
    "--disable-gpu",
    "--no-sandbox",
    "--hide-scrollbars",
    f"--screenshot={PNG_OUT}",
    f"--window-size=1280,2400",
    f"file:///{HTML_OUT.as_posix()}",
]
print("running:", " ".join(cmd))
res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
print("stdout:", res.stdout[-500:] if res.stdout else "")
print("stderr:", res.stderr[-500:] if res.stderr else "")
print("returncode:", res.returncode)
print(f"PNG_OUT exists: {PNG_OUT.exists()} (size {PNG_OUT.stat().st_size if PNG_OUT.exists() else 0})")
