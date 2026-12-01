请根据需求规格和实现方案编写 KBE 工具代码。

## 需求规格
```json
{spec}
```

## 实现方案
```json
{plan}
```

## 代码约定（必须遵守）
{rules}

## KBE 函数库（运行时会自动插入，直接调用即可，不要重复定义）
{funclib}

## 可用的 CATIA API
{api}

## 相似的历史案例代码
{cases}

只输出一个 ```vba 代码块，代码中包含 Sub KBEMain() 和需要的辅助过程。每个业务步骤开始时调用 KBE_Step，关键结果用 KBE_Result 输出。
