"""qwen-vl 图像分析助手: python tmp-ui-qa/qwen_vl.py <图片路径...> <提示词文件或 -p 内联>"""
import base64, json, os, sys, time, urllib.request

API_KEY = os.environ.get("DASHSCOPE_API_KEY", "")
URL = "https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation"


def analyze(image_paths, prompt, model="qwen-vl-max", max_tokens=4000, retries=4):
    content = []
    for p in image_paths:
        with open(p, "rb") as f:
            b64 = base64.b64encode(f.read()).decode()
        content.append({"image": f"data:image/png;base64,{b64}"})
    content.append({"text": prompt})
    payload = {
        "model": model,
        "input": {"messages": [{"role": "user", "content": content}]},
        "parameters": {"max_tokens": max_tokens, "result_format": "message"},
    }
    for attempt in range(retries):
        req = urllib.request.Request(
            URL,
            data=json.dumps(payload).encode(),
            headers={"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                resp = json.load(r)
            return resp["output"]["choices"][0]["message"]["content"][0]["text"]
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="replace")
            if e.code == 429 or e.code >= 500:
                print(f"[retry {attempt+1}] HTTP {e.code}: {body[:120]}", file=sys.stderr)
                time.sleep(5 * (attempt + 1))
                continue
            raise
    raise RuntimeError("rate-limited after retries")


if __name__ == "__main__":
    args = sys.argv[1:]
    # 最后一个参数是提示词, 前面是图片
    prompt = args[-1]
    images = args[:-1]
    if not images or not prompt:
        print("usage: qwen_vl.py <img1> [img2...] '<prompt>'")
        sys.exit(1)
    out = analyze(images, prompt)
    print(out)
