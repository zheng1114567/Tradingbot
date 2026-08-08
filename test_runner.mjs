// test_runner.mjs — jsdom-based test runner for static JS modules. Invoked by pytest.
// 必须位于仓库根: eval 内 `await import('./src/...')` 的相对路径以此文件为基准。
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!DOCTYPE html><html><body></body></html>', { url: 'http://localhost/' });
globalThis.window = dom.window;
globalThis.document = dom.window.document;
globalThis.HTMLElement = dom.window.HTMLElement;
globalThis.CSS = dom.window.CSS;
if (!globalThis.CSS || typeof globalThis.CSS.escape !== 'function') {
  // jsdom 部分版本未实现 CSS.escape — 退化实现（测试数据均为简单标识符）
  globalThis.CSS = { escape: (s) => String(s).replace(/[^a-zA-Z0-9_-]/g, '\\$&') };
}

const script = process.argv[2];
const result = await eval(`(async () => { ${script} })()`);
process.stdout.write(JSON.stringify(result));
