# VS2008 + VS2022 双环境工作方式

## 推荐分工

```text
VS2022：日常写代码、调试、单元测试、Git
   ↓ 共享 .cs 源文件
VS2008 + Crestron S# Plugin：打开旧版部署工程、生成兼容 .clz
   ↓
SIMPL Windows：引用 .clz，编译 SIMPL+ 包装模块
```

## 能不能互相打开

- 普通 `.cs` 源文件可以被两个版本编辑。
- VS2022 通常可以打开旧版 VS2008 工程，但第一次保存可能升级 `.sln/.csproj`；升级后 VS2008 可能打不开。
- VS2008 不能打开 VS2022 的 SDK-style `.csproj`，也不能理解现代 C# 语法和 .NET 10 目标框架。
- 不要用 VS2022 打开并保存用于 S# Plugin 的 VS2008 `.sln`。为两个版本保留两个解决方案/工程文件，或者只在 VS2022 编辑共享 `.cs` 文件。

## 适合本实验的目录

- `src/RoomLibrary`：VS2022 的现代测试工程；当前只用于 Windows 编译检查。
- `src/RoomLibrary3`（待安装 S# Plugin 后建立）：VS2008 的 SIMPL# Library 工程；引用相同的共享 `.cs` 文件，目标为 Crestron 3-Series/兼容 CLZ。
- `RoomControlModule.usp`：放在 SIMPL+ 工程中，由 SIMPL Windows 编译。

## 代码约束

共享代码必须使用旧版编译器能理解的 C# 语法和 Crestron 支持的 API。暂时不要在共享库里使用 `net10.0` 专属 API、顶级语句、文件范围命名空间、模式匹配或异步新特性。

## 安全规则

VS2022 只编辑 `.cs`；VS2008 只打开/编译它自己的旧版部署工程。编译前先复制一份 VS2008 工程，避免 IDE 自动迁移原工程。
