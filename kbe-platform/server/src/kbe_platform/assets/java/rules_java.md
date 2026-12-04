# KBE Teamcenter Java 代码约定（必须遵守）

## 结构
只编写一个文件 `KbeTool.java`：`public class KbeTool`，入口 `public static void run() throws Exception`（无参数），可以有其他私有静态方法。
不写 package。平台会提供运行时（静态类 `Kbe`）和 `KbeMain` 入口。不要定义 `main`，也不要定义名为 Kbe、KbeMain、KbeException 的类。
在文件开头 import 用到的 SOA 类，例如 `com.teamcenter.soa.client.model.ModelObject`、`com.teamcenter.services.strong.core.DataManagementService`。

## 语言版本
{java_version}

## Teamcenter 访问
- 连接与登录由平台负责：用 `Kbe.connection()` 取连接，**代码中不得出现用户名、密码、服务器地址**。
- 服务调用写法：`DataManagementService dm = DataManagementService.getService(Kbe.connection());`
- 每次 SOA 调用返回的 ServiceData 都要用 `Kbe.check(sd, "说明")` 检查部分错误；Teamcenter 的很多失败不会抛异常，只记录在 ServiceData 中。
- 读属性前必须加载：用 `Kbe.prop(obj, "object_name")`，或先 `Kbe.getProperties(objs, "a", "b")` 再 `obj.getPropertyDisplayableValue("a")`。
- 新建的对象必须调用 `Kbe.created(obj)` 报告（`Kbe.createItem` 已自动报告），测试后平台据此清理测试数据。
- 只使用知识库中给出的 SOA 服务、数据类型和成员，**不要编造 API**。

## 输入、输出与日志
- 输入参数用 `Kbe.arg("名称", "默认值")` 读取（返回 String），数值用 `Kbe.toNumber` 转换。
- 每个业务步骤开始时调用 `Kbe.step("步骤说明")`。出错时，平台会报告是哪一步失败的。
- 关键结果用 `Kbe.result("键", 值)` 输出，供自动测试校验。
- 提示信息用 `Kbe.message`，主动报错用 `Kbe.fail("原因")`。不要使用 System.in、Scanner、JOptionPane。
- 不要自己捕获并吞掉异常：异常交给平台运行时记录。

## 安全
禁止：删除对象（DataManagementService.deleteObjects，除非需求明确要求且只删本工具创建的对象）、启动外部进程、删除文件、网络访问（SOA 之外）、System.exit、反射调用私有成员。
