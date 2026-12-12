# Muyu 24A446：P0-A 单核验收

依据 2026-12-11《Muyu iPadOS 27 全问题修复步骤与实机验收文档》第二、四、十三节。原文档 SHA-256：`7bb3841443ca61ba626951591f3e4433c82597b031e14a5e102e624d90fb82fa`。

## 本轮边界

- 每轮只改一个主要变量。本轮只观测单核；不启用次级核或 IPI 自测，不猜测或改写 MPIDR、GIC 路由、Timer、寄存器地址或设备树。不混改触摸、显示策略、Data Seed、认证、GPU 或 Thermal/DVFS。
- 只在机主当次确认后，使用通过验包的镜像做一次 Fastboot 临时启动。不刷写、不擦除、不格式化、不改槽位或 GPT；保留 `unixnu`、HyperOS 和现有数据。遇到 panic、重启循环、异常发热，或失去已验证的 Fastboot 返回路径，停止该轮并保留现场，不自动重试。当前温度未验证，不做无人值守或持续高负载测试。
- 构建、封包、实机是三个独立门槛。未知或未观测字段不填零，不从静态配置信息推断实机稳定性。仅归档诊断读数，不收集密码或发布实机原始寄存器地址和设备标识。

## 不可覆盖的回退

- `D:/muyu/artifacts/smp-s0-base-m6e-48787710953/`：原装 M6E 镜像 `smp-s0-base-m6e-48787710953.img`，104767488 字节，SHA-256 `1e3fcbd02b5fad5fa88208a2b18817e3b0319edd9553cbe8755591d8970836c9`。它在 2026-12-11 21:37 已到锁屏和密码提示；不是已经解决触摸延迟或通过五次冷启动验收的镜像。
- `manifest.json` 和 `SHA256SUMS.txt` 保存设备提交、核心和 ArmCpu pin、[构建 48787710953/1](https://github.com/Echo76945/UniXNU-muyu/actions/runs/48787710953/attempts/1)、Artifact `16526224682`、封装与链接内核、UEFI、ADT、信任缓存、根策略及 Data Seed 的哈希。实际启动菜单是 `unixnu.toml`；`uefi/boot.json` 是匹配 UEFI 制品的来源记录。另有本地 Git 标签 `smp-s0-base-m6e-48787710953` 指向设备构建提交 `c532c03`。
- 实际默认项 `xnu-console` 含 `sheng-smp=0 armcpu-spi-ipi=0`，没有 `smp=`。固定 ArmCpu `5f3702697ed8…` 只读 `smp`，未传时默认拒绝次级核；`armcpu-spi-ipi=0` 禁用该 SPI 路径。ADT 的八个节点是拓扑声明，不代表八核在线。S0 不重写这组参数。
- `unixnu` 是独立系统根；CPU 驱动、启动配置和临时内存 Data Seed 来自启动包。暂不更新根分区。上游 `FETCH_HEAD` `7b1237932be1…` 比 M6E 核心 pin 分别多 1143／28 个独有提交，本轮不混入上游更新。本地 `origin/main` 当时有锁，未删除锁或强行更新；上游对齐另行回归。

## 诊断镜像与门槛

1. 从固定的 M6E 代码构建诊断内核，CI 需通过 `--s0-cpu-probe` 链接校验。只从已验 artifact 组包。`scripts/prepare-muyu-s0-observe.py` 独立输出 `smp-s0-stages-24A446.img`，只在默认启动项追加 `muyu-s0-diag=1`；天马固件、UEFI、ADT、信任缓存、根策略、原 Data Seed 和其他启动参数均须与基线一致。核对运行号、Artifact ID、ZIP 摘要、最终镜像和内核哈希后才能上机。旧版 `smp-s0-observe-24A446.img` 和其关闭采样对照保留，不重试。
2. 下一轮从临时启动前开始录屏幕。在同一计时基准记 `Booting OKAY`、UEFI 顶部绿条、`MUYU S0 XNU: text console ready`、Apple Logo、`MUYU S0 A: first observed GOP copy, waiting for B` 和锁屏首现，各标记没拍到就记为未观测。XNU 字样在文字控制台已启用时输出一次，兼容延后的屏幕接管。A 提示只在取样开启后成功的非空 GOP 拷贝上绘制，最多 8 次、限于首次观测后 2 秒，不依赖触摸；它不能确定首帧实际上屏的时刻，也不证明 CPU 字段已通过验收。无 A/B 的停滞画面不能替代有效读数，不为补拍自动重启。
3. 若到锁屏，记下时间并空闲至少三分钟（不输入密码）。从底边上滑一次。样本 A 来自初期已拷贝画面，B 来自初次合格触点后的下一次已拷贝画面；内核另外要求 A 到该触点至少间隔 180 秒的单调时钟。屏幕左侧会出现 `MUYU S0 CPU` 两组读数，最多重绘 48 帧或在 12 秒窗口内重绘。若正常息屏，电源键只用于唤醒，不代替该次触点；黑屏、无新拷贝、时间不足或无法拍到报表时记录未观测及最后画面，不追加盲测。两样本不是同一触摸事件的时延证明；报表绘制后的体感不能用于比较触摸性能。
4. 每冷启动记入时间、镜像哈希、Fastboot 结果、锁屏到达与三分钟空闲、异常／温度状况和录像路径。A、B 都应显示 `online=1`、启动核与取样核一致、`ArmCpu/GIC=1/1`、`SMP/secondary=0/0`、有效的 MPIDR、VBAR、TTBR1、CPU 数据和两种栈顶。核对 `CNTVCT`、启动核 Timer IRQ 都向前变化，检查 IRQ drain、未处理 SPI、IPI 和已观察到的异常。`IRQ phase=0` 只是前台取样时无 IRQ 处理状态，不能证明 EOI 闭合或排除中间卡顿；此项留给后续 GIC/Timer 基线。任一关键信号不符就停在 P0-A。
5. 第一次先验证取样通道与 Fastboot 返回路径，再单次安排余下四轮。五次都到同一阶段且上述条件满足才验收 P0-A。**当前受控冷启动验收：0/5，待实机。**

## 后续顺序

- P0-B：已有 11 月 6 日 `u7` 的 [IRQ 返回处 PAC 异常屏幕转录](IPADOS27-MIGRATION.md#643-u7-pac-失败终于有可读的-esr--far)，本机未找到原图或完整转储。缺 CPU/MPIDR、完整回溯和中断上下文；转录的 FAR 宽度也不可信。`u9` 同时关闭两个开关后不再报告该异常，不能隔离根因。原照片线索见 [旧交接](HANDOFF-2026-11-06-EVENING.md)。先找回原始证据，必要时单独审查无分配、无锁的首异常记录；本轮不主动重现崩溃。
- P0-C／D：先在单核验证 GIC、Timer 与异常返回，再单独验证受控 IPI，不启动 CPU1。其后只让 CPU1 在最小入口停驻，依次检验其 IPI、Timer，最后才考虑双核调度。
- P1 起：内存／DMA、UnixNU／APFS、Data Seed、显示黑屏与触摸端到端时间线；再单独验证 dyld、GPU、Thermal/DVFS。密码页按正常首启和存储来源排查，不清除、跳过或硬编码认证。单核可能放大延迟，目前没有 CPU 争用或硬件故障的实机结论。
