// 独立单元测试: expandInlineList 把单行连续有序列表展开成多行
// node tests/test_inline_list.js
const expandInlineList = (text) => {
  if (!text) return '';
  return String(text).split('\n').map(line => {
    const matches = [...line.matchAll(/(\d+)\.\s+([^\d.][^\n]*?)(?=\s+\d+\.\s+|$)/g)];
    if (matches.length < 2) return line;
    let count = 0;
    return line.replace(/(\d+)\.\s+/g, (m) => {
      count += 1;
      return count === 1 ? m : '\n' + m;
    });
  }).join('\n');
};

const cases = [
  {
    name: '单行三连',
    in: '1. 推荐: 半导体板块资金净流入 2. 风险: 估值分位偏高 3. 条件: 需人工审批',
    expect: '1. 推荐: 半导体板块资金净流入 \n2. 风险: 估值分位偏高 \n3. 条件: 需人工审批',
  },
  {
    name: '已经是多行',
    in: '1. 推荐: 半导体板块资金净流入\n2. 风险: 估值偏高\n3. 条件: 需人工审批',
    expect: '1. 推荐: 半导体板块资金净流入\n2. 风险: 估值偏高\n3. 条件: 需人工审批',
  },
  {
    name: '单条不展开',
    in: '1. 只有一条',
    expect: '1. 只有一条',
  },
  {
    name: '数字 + 点的非列表',
    in: '当前价格 12.5 美元',
    expect: '当前价格 12.5 美元',
  },
  {
    name: '混合: 段开头普通 + 后半段连续列表',
    in: '结论如下 1. 买入 2. 持有 3. 卖出',
    expect: '结论如下 1. 买入 \n2. 持有 \n3. 卖出',
  },
  {
    name: '空字符串',
    in: '',
    expect: '',
  },
];

let pass = 0, fail = 0;
for (const c of cases) {
  const got = expandInlineList(c.in);
  if (got === c.expect) {
    pass += 1;
    console.log(`✓ ${c.name}`);
  } else {
    fail += 1;
    console.log(`✗ ${c.name}`);
    console.log(`  in:     ${JSON.stringify(c.in)}`);
    console.log(`  expect: ${JSON.stringify(c.expect)}`);
    console.log(`  got:    ${JSON.stringify(got)}`);
  }
}
console.log(`\n${pass} pass, ${fail} fail`);
process.exit(fail > 0 ? 1 : 0);
