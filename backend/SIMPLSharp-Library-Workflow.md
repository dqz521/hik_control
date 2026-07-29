# SIMPL# Library 的工作流

SIMPL# Library 不是独立运行的 Crestron 程序，而是一组编译后的公开 C# 类。它通常通过 SIMPL+ 包装成带有数字量、模拟量和字符串信号的模块，然后像普通模块一样放进 SIMPL Windows。

```text
按钮/滑杆/串口信号
        ↓
SIMPL+ wrapper (.usp)
        ↓  调用 public 方法
SIMPL# Library (.clz)
        ↓
Crestron 设备控制逻辑
```

## 第一个练习

本实验的 `src/RoomLibrary` 用一个会议室对象演示：

- `PowerOn()` / `PowerOff()`：电源动作
- `SelectSource(SimplSharpString)`：选择信号源
- `SetVolume(int)`：设置 0–100 音量
- `GetPowerState()` / `GetSource()` / `GetVolume()` / `GetStatus()`：反馈读取

先做同步 getter，比较容易看懂和排错；等闭环跑通，再把真实投影机、矩阵、DSP 的通信类接到这些动作里。

## `.clz` 和 `.usp` 的关系

`.clz` 是库，`.usp` 是信号适配层。将库放到 `.usp` 所在目录，并在 `.usp` 顶部写：

```c
#USER_SIMPLSHARP_LIBRARY "RoomLibrary"
```

然后直接声明类并调用公开成员：

```c
RoomLibrary room;
room.PowerOn();
```

名称必须区分大小写，而且库文件名不能与 SIMPL+ 模块同名。详见 Crestron 官方文档：

- https://help.crestron.com/cds/main/Importing_SIMPL_Sharp_Libraries_in_Crestron_Studio.htm
- https://help.crestron.com/cds/main/User_Modules/SIMPLP_Module_Program_Structure.htm
- https://help.crestron.com/SimplSharp/html/1f059f82-fa4a-4f5b-fcb6-0d31ea7f8671.htm

## 3-Series / 4-Series 注意事项

这套接口概念相同，但部署工具链不同。3-Series 使用旧版 SIMPL# 插件和 Compact Framework；4-Series 使用新的 C#/.NET 工具链。不要把本机的 `net10.0` 测试输出直接上传处理器；它只是为了在 Windows 上先验证代码结构。真正生成 `.clz` 时，应使用目标系列对应的 Crestron 模板/编译器，并把依赖库按该 SDK 的规则一起打包。
