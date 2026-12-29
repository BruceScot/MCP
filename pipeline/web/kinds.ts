// Knowledge kinds in priority order: the order the platform puts them into a prompt (workflow/context.py)
export const KINDS = [
  { value: "rule", label: "规范" },
  { value: "module", label: "模块卡片" },
  { value: "funclib", label: "函数库" },
  { value: "api", label: "CATIA API" },
  { value: "errorfix", label: "修复经验" },
  { value: "recipe", label: "操作配方" },
  { value: "case", label: "案例" },
  { value: "code", label: "代码" },
  { value: "doc", label: "文档" },
];
export const kindLabel = (k: string) => KINDS.find((x) => x.value === k)?.label ?? k;
export const kindRank = (k: string) => {
  const i = KINDS.findIndex((x) => x.value === k);
  return i < 0 ? KINDS.length : i;
};
