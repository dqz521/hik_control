# SIMPL# 安装环境与双版本开发记录

记录日期：2026-07-27

## 一、`.clz` 使用什么工具生成

### 3-Series，或需要兼容 3-Series / 4-Series

使用：

- Visual Studio 2008 Professional SP1
- Crestron SIMPL# Plugin
- Crestron SIMPL# Pro Plugin（通常随同一套 Crestron 软件包提供）

在 VS2008 中新建：

```text
Crestron → SIMPL# Library
```

编译项目后，S# Plugin 会生成 SIMPL+ 可以引用的 `.clz` 文件。

### 4-Series 专用的新工程

可以使用 VS2019/VS2022 和对应 Crestron SDK 编译 DLL，但非旧版 S# Plugin 工程需要另外制作 `.clz`，并把所有必需的 DLL 放入归档中。不能简单把 `.dll` 改名为 `.clz`。

## 二、SIMPL# Plugin 能不能安装到 VS2022

不能把传统 Crestron S# Plugin 直接安装到 VS2022。

官方传统工具链针对：

```text
Visual Studio 2008 Professional SP1
```

它不是 VS2022 扩展管理器里的普通插件，而是单独安装到 VS2008 的 Crestron 开发插件。

## 三、推荐的双 VS 工作方式

```text
VS2022
  ├─ 编辑共享 C# 源文件
  ├─ Windows 测试
  └─ 调试和版本管理

VS2008 + S# Plugin
  ├─ 打开专用旧版 SIMPL# Library 工程
  ├─ 使用 Crestron 旧版引用
  └─ 生成兼容的 .clz

SIMPL Windows
  ├─ 引用 .clz
  ├─ 编译 SIMPL+ .usp 包装模块
  └─ 放入 SIMPL 程序
```

## 四、VS2008 和 VS2022 工程兼容性

- 普通 `.cs` 源文件通常可以被两个版本编辑。
- VS2022 通常可以打开旧版 VS2008 工程。
- VS2022 保存旧工程时可能升级 `.sln` 或 `.csproj`，升级后 VS2008 可能无法打开。
- VS2008 不能打开 VS2022 的 SDK-style 工程，也不能编译 `net10.0` 工程。
- 不要让 VS2022 保存用于 S# Plugin 的 VS2008 部署工程。

因此建议保留两个工程：

```text
src/RoomLibrary
  └─ VS2022 现代测试工程

src/RoomLibrary3
  └─ VS2008 SIMPL# Library 部署工程
```

两个工程可以共享同一份 `.cs` 源代码，但工程文件分开保存。

## 五、共享代码限制

如果同一份代码要由 VS2008 编译，避免使用：

- `net10.0` 专属 API
- 顶级语句
- 文件范围命名空间
- 现代模式匹配语法
- 旧版 Crestron 运行时不支持的异步或系统 API

最终必须以 VS2008 的实际编译结果为准。VS2022 能编译通过，不代表 VS2008 一定能编译通过。

## 六、本机检查结果

当前电脑已经发现：

- Visual Studio 2022 Community 17.9.4
- SIMPL Windows 4.3000.01
- Crestron Toolbox 2.1.0.1
- VTPro-e 6.2.02
- Crestron SIMPL# 相关引用 DLL

当前没有发现：

- Visual Studio 2008
- Crestron S# Plugin
- VS2008 或 S# Plugin 安装包

因此暂时不能直接完成 VS2008 + S# Plugin 安装。需要从 Crestron 官方资源或授权经销商取得安装包。

## 七、当前实验目录

实验目录：

```text
E:\crestron\SIMPLSharp-Lab
```

已经建立：

- `src/RoomLibrary/RoomLibrary.cs`：C# Library 示例
- `src/RoomLibrary/RoomControlModule.usp`：SIMPL+ 包装示例
- `src/RoomLibrary/RoomLibrary.csproj`：VS2022 本机测试工程
- `docs/SIMPLSharp-Library-Workflow.md`：SIMPL# Library 工作流
- `docs/Dual-Visual-Studio-Workflow.md`：双 VS 协作规则

当前 `RoomLibrary` 可以在本机用 .NET 10 编译，但这个输出只用于 Windows 学习测试，不能直接上传到 Crestron 处理器。

## 八、安装后的下一步

取得安装包后，按以下顺序安装：

1. Visual Studio 2008 Professional
2. Visual Studio 2008 SP1
3. Crestron Database
4. Crestron SIMPL# / SIMPL# Pro Plugin
5. 打开 VS2008，确认出现 `Crestron → SIMPL# Library` 模板
6. 创建 `RoomLibrary3` 工程
7. 编译并生成 `RoomLibrary3.clz`
8. 将 `.clz` 放到 SIMPL+ `.usp` 所在目录
9. 使用 `#USER_SIMPLSHARP_LIBRARY "RoomLibrary3"` 引用

## 官方资料

- [Crestron SIMPL# / SIMPL# Pro 产品说明](https://www.crestron.com/Products/Catalog/Control-and-Management/Software/Programming-Commissioning/SW-SIMPL-SHARP-PRO)
- [Crestron Driver SDK 安装说明](https://sdkcon78221.crestron.com/sdk/Crestron_Certified_Drivers_SDK/Content/Topics/Quick-Start/Install-Setup.htm)
- [SIMPL# Library 导入说明](https://help.crestron.com/cds/main/Importing_SIMPL_Sharp_Libraries_in_Crestron_Studio.htm)
- [SIMPL 发布说明：4-Series 非 S# Plugin Library 与 CLZ](https://www.crestron.com/release_notes/simpl_release_notes.html)
