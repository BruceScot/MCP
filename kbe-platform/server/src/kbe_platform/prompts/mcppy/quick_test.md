## 快速验证：测试模型和调用参数随代码给出
平台不再单独设计测试：按你给出的步骤新建测试模型，调用一次新工具，工具运行成功即通过，返回值交给设计师查看。
代码块之后再输出一个 ```json 块：
```json
{{"setup": [{{"tool": "catia_new_part", "args": {{}}}}], "tool": "新工具名", "inputs": {{"参数名": "值"}}}}
```
- setup：用下面的 catia-mcp 工具新建工具需要的测试模型，第一步是 catia_new_part 或 catia_new_product。
- tool：模块中注册的、要测试的工具名；inputs：调用它的参数。
可用的建模工具：
{tools}
{note}
