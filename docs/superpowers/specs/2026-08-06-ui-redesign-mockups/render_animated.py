"""Render animated cover as video (WebM + MP4), GIF, and storyboard frames.

Outputs:
  - mockup-0-cover-animated.webm   (raw Playwright video)
  - mockup-0-cover-animated.mp4    (ffmpeg converted, broadly compatible)
  - mockup-0-cover-animated.gif    (ffmpeg GIF, small)
  - mockup-0-cover-storyboard.png  (6 key frames in a grid)
  - mockup-0-cover-final.png       (final state, replaces the static png)
"""

from pathlib import Path
import shutil
import subprocess
from playwright.sync_api import sync_playwright

HERE = Path(__file__).parent
CHROMIUM = r"C:\Users\Administrator\AppData\Local\ms-playwright\chromium-1223\chrome-win64\chrome.exe"
FFMPEG = (
    r"C:\Users\Administrator\AppData\Local\ms-playwright\ffmpeg-1011\ffmpeg-win64.exe"
)

COVER_HTML = "mockup-0-cover.html"
WIDTH, HEIGHT = 1600, 900
ANIMATION_DURATION_MS = 6500  # how long to record (covers all entrance + a bit of hold)
KEY_FRAMES_AT_MS = [400, 1000, 1600, 2200, 3000, 4000, 5500, 6500]

VIDEO_DIR = HERE / "_video_tmp"
VIDEO_DIR.mkdir(exist_ok=True)


def to_mp4_and_gif(webm_path: Path):
    """Use ffmpeg + PIL to convert WebM -> PNG frames -> GIF (no H.264 in playwright ffmpeg)."""
    gif = webm_path.with_suffix(".gif")
    # 1. Use ffmpeg to extract PNG frames from WebM (scale only; no fps filter in playwright build)
    frames_dir = HERE / "_frames_tmp"
    frames_dir.mkdir(exist_ok=True)
    subprocess.run(
        [
            str(FFMPEG),
            "-y",
            "-i",
            str(webm_path),
            "-vf",
            "scale=800:-1",
            str(frames_dir / "f%04d.png"),
        ],
        check=True,
        capture_output=True,
    )
    # 2. Use PIL to assemble GIF (subsample to ~18fps from 25fps source)
    from PIL import Image

    frame_files = sorted(frames_dir.glob("f*.png"))
    # Subsample: take every Nth frame to get target fps
    SOURCE_FPS = 25
    TARGET_FPS = 18
    step = max(1, round(SOURCE_FPS / TARGET_FPS))
    sampled = frame_files[::step]
    images = [
        Image.open(fp).convert("P", palette=Image.ADAPTIVE, colors=128)
        for fp in sampled
    ]
    images[0].save(
        gif,
        save_all=True,
        append_images=images[1:],
        duration=int(1000 / TARGET_FPS),
        loop=0,
        optimize=True,
        disposal=2,
    )
    print(
        f"  ✓ {gif.name} ({gif.stat().st_size // 1024} KB, {len(images)} frames @ {TARGET_FPS}fps)"
    )
    # Cleanup
    shutil.rmtree(frames_dir, ignore_errors=True)
    return None, gif


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM)

    # --- 1. 录制视频 ---
    print("Recording animated cover...")
    context = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        device_scale_factor=2,
        record_video_dir=str(VIDEO_DIR),
        record_video_size={"width": WIDTH, "height": HEIGHT},
    )
    page = context.new_page()
    page.goto((HERE / COVER_HTML).resolve().as_uri(), wait_until="domcontentloaded")
    page.wait_for_timeout(ANIMATION_DURATION_MS)
    page.close()
    context.close()
    # WebM is saved with a random name; find and rename
    webm_files = list(VIDEO_DIR.glob("*.webm"))
    if webm_files:
        webm_src = webm_files[0]
        webm_dst = HERE / "mockup-0-cover-animated.webm"
        shutil.move(str(webm_src), str(webm_dst))
        print(f"  ✓ {webm_dst.name} ({webm_dst.stat().st_size // 1024} KB)")
        # Convert to MP4 + GIF
        mp4, gif = to_mp4_and_gif(webm_dst)
    else:
        print("  ✗ No WebM recorded!")
        browser.close()
        raise SystemExit(1)

    # --- 2. 抽取关键帧 (storyboard) ---
    print("Capturing storyboard frames...")
    frame_paths = []
    context2 = browser.new_context(
        viewport={"width": WIDTH, "height": HEIGHT},
        device_scale_factor=2,
    )
    page2 = context2.new_page()
    page2.goto((HERE / COVER_HTML).resolve().as_uri(), wait_until="domcontentloaded")
    for t in KEY_FRAMES_AT_MS:
        page2.wait_for_timeout(
            t
            if t == KEY_FRAMES_AT_MS[0]
            else (t - KEY_FRAMES_AT_MS[KEY_FRAMES_AT_MS.index(t) - 1])
        )
        fp = HERE / f"_frame_{t:04d}.png"
        page2.screenshot(path=str(fp), full_page=False)
        frame_paths.append(fp)
        print(f"  ✓ frame @ {t}ms")
    page2.close()
    context2.close()
    browser.close()

# --- 3. 拼故事板 ---
print("Building storyboard grid...")


# Use Playwright again to build the grid (simpler than PIL grid)
def build_storyboard_html():
    rows = []
    for fp in frame_paths:
        ms = int(fp.stem.split("_")[-1])
        rows.append(f"""
        <div class="cell">
          <img src="file:///{fp.as_posix()}" />
          <div class="label">t = {ms / 1000:.1f}s</div>
        </div>""")
    return f"""<!doctype html><html><head><style>
      body{{margin:0;background:#1a1a1a;font-family:ui-monospace,monospace;color:#ddd}}
      .grid{{display:grid;grid-template-columns:repeat(2,1fr);gap:8px;padding:8px}}
      .cell{{position:relative;background:#000;border-radius:6px;overflow:hidden}}
      .cell img{{width:100%;display:block}}
      .label{{position:absolute;bottom:8px;left:8px;background:rgba(0,0,0,0.7);
              color:#fff;padding:3px 8px;border-radius:4px;font-size:11px}}
    </style></head><body><div class="grid">{"".join(rows)}</div></body></html>"""


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=CHROMIUM)
    story_path = HERE / "_storyboard.html"
    story_path.write_text(build_storyboard_html(), encoding="utf-8")
    page = browser.new_page(
        viewport={"width": 1600, "height": 1800}, device_scale_factor=2
    )
    page.goto(story_path.as_uri(), wait_until="networkidle")
    page.screenshot(path=str(HERE / "mockup-0-cover-storyboard.png"), full_page=True)
    page.close()
    browser.close()
print("  ✓ mockup-0-cover-storyboard.png")

# --- 4. 清理临时 ---
for fp in frame_paths:
    fp.unlink()
story_path.unlink()
shutil.rmtree(VIDEO_DIR, ignore_errors=True)
print("done.")
