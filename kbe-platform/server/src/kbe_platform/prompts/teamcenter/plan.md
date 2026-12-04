请为下面的 Teamcenter KBE 程序设计实现方案。目标语言：{lang_name}。

## 需求规格
```json
{spec}
```

## 可用的 KBE 运行时函数（Kbe 类，优先使用）
{funclib}

## 相关的 SOA API 文档
{api}

## 相似的历史案例
{cases}

要求：
- steps 中每一步列出要用到的 SOA 服务方法（写成 服务.方法，例如 DataManagementService.getProperties）和 Kbe 函数，只能从上面给出的内容中选择。
- 上面没有列出的 API 如果确实需要，可以写出来，但必须在 risks 中说明“需要确认 API 是否存在”。
- 每次 SOA 调用后都要检查 ServiceData 的部分错误；新建的对象要报告（Kbe.created）。
