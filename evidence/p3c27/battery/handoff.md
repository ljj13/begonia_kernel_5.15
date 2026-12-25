# P3C27 电池 / MT6360 只读离线交接

## 结论与范围

- 全程未调用 `adb/fastboot`、未打开真实串口/设备、未启动实验 runner、未申请或消耗 E4/E5、未写设备或分区、未提交 git，也未改公共 BUILD/Kconfig/config/DT 或 `docs/TASK_REPORT.md`。修改只在 `drivers/power/supply` 归属文件、驱动自有头和新 tools 测试中。
- Lead 在 m00482 确认：QEMU smoke 已 `BUILD_OK`，包含本次修改的 `begonia_battery.c` / `begonia_mt6360_vbus.c`（既有 diag 配置）。这是 lead 提供的编译结果；我本地清理后的树没有生成 `.config/autoconf.h`，因此没有独立跑内核对象构建。
- 本次交付是源码与离线 host 证据，不代表实机校准完成，也不表示 MT6360 已在实机上 attach。所有无证据的量保持 `not_calibrated` / `LIVE_HW_UNVERIFIED` / `UNKNOWN`，未按 stock 数值硬编码。

## E4 与 stock 数值解释

E4：77%，4114000 uV，-92720 uA，温度原始 tenths 295，CHARGE_COUNTER 3465616 uAh，design 4466000 uAh。

- E4 `3465616 / 4466000 = 0.776`，即 77.6%；旧驱动 CAPACITY 仅由 COUNTER 与设计容量做整数比例/截断得到 77%。这不能证明存量是生产标定值。
- Stock 仅给出了：97%，4218000 uV，-288000 uA，末尾 344；若字段顺序一致，344 是 34.4°C（仅按 tenths 推定，缺失的 COUNTER、design、时间戳未补猜）。
- 差值不是校准量：容量 +20 个百分点（stock−E4），电压 +10.4 mV，电流 -195.28 mA（stock 的放电更深；旧驱动 E4 电流为 -92.72 mA），温度若 344=tenths 则 +4.9°C。它们是不同时刻/负载/温度下的测量。负载越高 IR 压降越大，释放电量更快；OCV 与库仑计数是不同状态量，老化、温度和 profile 选择又会影响两者，禁止把差值写成补偿。
- 供应商 4.14 的 MT6359 FG 有符号原始电流：正为充电、负为放电。4.14 `UNIT_FGCURRENT=610352` 且注释 610.352 uA，后续乘除 610352/100000；现有 GKI 转换是 `raw_signed*610 uA`，两者可能相差约 1000 倍。当前只在 diag 将 `current_uA` 标为 `LIVE_HW_UNVERIFIED`，不据此修改电池模型或保护阈值。
- 原始 CAR 为 32 位回绕计数，delta 用有符号差；以 `begonia_bat_car_to_uah` 的 0.085 uAh/LSB × 50/R_FG 换算，禁止用两个时刻的库存百分比直接相减标定。
- 初始锚定现由 `begonia_bat_model_anchor` 管：仅在电压/OCV、电流、CAR 均成功读取、电流绝对值 ≤20000 uA、有效 profile 下建立临时参考；不改变 `calibrated=false`。之后必须时间前进、CAR 样本间隔 ≤10000 ms、锚点寿命 ≤300000 ms、最新样本年龄 ≤30000 ms（冻结前若 CAR 已旧则 eval 返回 `-ESTALE`）、有符号 delta 不超设计容量，否则 invalid/stale/ERANGE/ENODATA。新锚点可清理 invalid。未完成或非法状态绝不产出可信容量。

## 代码改动

以下 tracked diff 统计基于本次开始时的 common HEAD `a712b6be6`（观察到；最终以 `battery_evidence.json` SHA256 为准）。

| 文件（相对 `/home/Fog/projects/begonia-gki-5.15`） | 状态 | 行数/改动 | 内容 |
|---|---|---|---|
| `sources/gki/common/drivers/power/supply/begonia_battery.c` | 修改 | +251/-142，最终 678 行 | 真原始读取记录、单调时间戳、暂存诊断、未校准 fail-closed、CAR 稳定读取、互斥/移除保护 |
| `sources/gki/common/drivers/power/supply/begonia_mt6360_vbus.c` | 修改 | +48/-27，最终 522 行 | 真实两消息只读路径、参数/短传输拒绝、nr+OF 身份门禁 |
| `sources/gki/common/drivers/power/supply/begonia_battery_model.h` | 新增 | 162 行 | 纯头状态模型：锚定、连续性、TTL、wraparound、OCV/库仑分算、永久未校准 |
| `sources/gki/common/drivers/power/supply/begonia_mt6360_txn.h` | 新增 | 66 行 | 无内核依赖的完整只读 wire 事务及 adapter 身份 predicate，驱动与 mock 共用 |
| `tools/battery_test/battery_model_test.c` | 新增 | 79 行 | 直接编译 production model header 的 host 测试 |
| `tools/battery_test/mt6360_txn_mock_test.c` | 新增 | 85 行 | 可执行内存 mock I2C + 真实 adapter predicate 测试 |

- 原 `tools/battery_test/shim/linux/errno.h` 曾临时试改，现已恢复原内容；新 model 测试自行定义所需 errno，不依赖修改旧文件。`tools/battery_test/Makefile`、旧 `battery_test.c`、mirrored `begonia_battery_calc.h` 未改。
- `make check` 会重建本来已存在的 ignored `tools/battery_test/battery_test` 二进制；它不是新增源码交付，也不是冻结产物。请 lead 决定是否保留/清理该构建物。
- 所有 `evidence/p3c27/battery/__*.py` 编辑临时脚本及 /tmp 测试二进制已清理；Windows 工作目录下本次 `__*` scratch 也清理。未改其他 agent 的文件。

## 电池运行时行为

- 寄存器读取保留实际 word 和 `ktime_get_ns()` 毫秒（单调时钟，非实时日历）：ADC0 的完整 word/ready/raw/毫秒/voltage_mv；ADC3 完整 word/ready/raw/毫秒/名义 tenths；CUR_CON0 raw/signed/毫秒/换算 uA；CAR hi/lo/拼合原值/毫秒/R_FG/profile qmax。
- `battery_diag` 为新增只读 sysfs 属性（`/sys/kernel/begonia_power/battery_diag`，实际挂载取决于已有 kobject），永远报告 `calibration=not_calibrated`、原因、原始值、时间戳、模型 flags、anchor/base/delta、有效期/阈值、最后错误、`register_writes=0`。没有采样时返回显式 `no_sample`。
- OCV：ADC raw→nominal mV→`battery0_profile_t1` 分段插值，输出为 `ocv_estimate_permille`，只读原始电压近似，无温度补偿/真实 profile 选择，标 `provisional_raw_voltage_no_temp_comp`。
- 库仑计：CAR 读三遍 hi-lo-hi，最多 4 次，仅 hi 不变才接受；delta 独立经 0.085 uAh/LSB×50/R_FG 换算；与 OCV 分开导出，不融合，不把诊断值冒充正式 charge counter。`coulomb_estimate_permille` 在未锚定/非法时输出 0 并给 eval rc，不应误读为真实 0%。
- 标准 power_supply：PRESENT/VOLTAGE_NOW/CURRENT_NOW/STATUS/CHARGEFULLDESIGN/TECH 保留真实读取或既有 nominal；STATUS 正充、负放、±20 mA 内 not-charging。`CAPACITY`、`CHARGE_COUNTER`、`CURRENT_AVG`（只有瞬时值，不能冒充平均）一律返回 `-ENODATA`；`TEMP` 因缺真实 VBIF 校准返回 `-ENODATA`；`HEALTH=UNKNOWN`。这样不发布伪造 77%/97% 或把未校准温度交给上层保护逻辑。
- 新模型恒定 `calibrated=false`；只有锚点随时效/复位失效后重新取得合格临时参考，才可继续提供诊断估算，不能自动变成量产校准。

## AUXADC / VBIF28 / NTC / 热区

- 4.14 `mt635x-auxadc.c` 的 processed 是 raw 比例与完整量程换算，可能调 channel cali 回调；`mt6359/v1/pmic_auxadc.c` 的 legacy `auxadc_get_channel` 会从 IIO 读 VBIF28 processed 供电池 NTC 用，但 cali 回调源码只看到异常/不连续时重试滤波采样，未证实是校准值来源。VBIF28 是标称 2.8 V/电压反馈量，需要真实硬件校准数据或完整可证接口才能称实时校准。
- 当前 GKI 树无对应 auxadc 节点/通道/校准寄存器证据，driver 未读取 VBIF28，也没写校准寄存器；只记录 ADC3 真原始值后采用 10K NTC、24K pull-up、名义 2800 mV。故名义 tenths 仅为 `temp_tenths_nominal`，标 `not_calibrated_vbif28_nominal_2800mV_24000ohm`，低温端会钳到 -40°C/高温 60°C，不能声明实机温度准确。
- MT6359 硬件温度来自 vendor `mtk_ts_6359tsx.c` 的 TSX/PMIC die ADC（注册 `mt6359tsx` thermal zone 等）；与电池 NTC 是不同类型传感器。另有 `mtktspmic/mtktscpu/mtktsbattery` 等可能 zone，thermal_zone0 的真实绑定依注册顺序/runtime DT。没有实机 sysfs evidence，结论是 **UNKNOWN/LIVE_HW_UNVERIFIED**，不能把 thermal_zone0 当电池温度或芯片 TSX 已校准。

## MT6360 对照与安全门禁

- Vendor 4.14 板级 DTS： I2C5 控制器 `i2c@11016000` 下不同地址有 `subpmic@34`（PMU）、`subpmic_pmic@1a`、`subpmic_ldo@64`、`usb_type_c@4e`；驱动只允许 PMU slave `0x34`，没有混用 PMIC/LDO/TCPC。vendor aliases 给 i2c5 是标称意图，不单独作为真实身份证明。
- 当前 GKI 入树 `mt6785.dtsi` 没有 I2C 节点，`mt6785-begonia.dts` 只有 serial0 alias；所以现有精简树下 `i2c_get_adapter(5)` 可能失败/或 runtime OF 身份无法证明。门禁：只有 `adap->nr==5 && of_node_full_name basename in {i2c5@11016000,i2c@11016000,i2c5}` 才创建手动 0x34 client；否则 `ADAPTER_IDENTITY_UNVERIFIED`、`last_error=-ENODEV`、无 client、无 transfer。nr4/nr6、不同控制器同 nr、子节点、伪前后缀均拒绝。没有全总线扫描/fallback probe/备用地址。
- 所有读取均走共享 `begonia_mt6360_read_reg_txn`：仅允许寄存器 `0x0300(DEV_INFO)`、`0x0327(USB_STATUS1)`、`0x034a(CHG_STAT)`、`0x03e7(FOD_STAT)`；帧是两颗 address=0x34 的 I2C 消息：先写 2 字节大端寄存器偏移（这是只读寻址 phase，不是写数据），再读 1 字节；任何 I2C_M_RD 之外的 flag、错误 slave/偏移/NULL 均在传输前拒绝，短读不发布半字节。驱动只读 chip ID/VBUS 等状态，未改充电电流/电压、过温/PMIC 保护或校准参数，也无 register-data write/set_property。
- 16 位逻辑寄存器号到 vendor 物理 page/寄存器的映射尚无代码级完整确证（旧驱动自有 16 位常量）；host mock 验证的是线上真实两消息与 allowlist，不代表对真实芯片页地址已验证。实机身份和地址映射仍为 LIVE_HW_UNVERIFIED。

## 实际测试与日志

均在 WSL `/home/Fog/projects/begonia-gki-5.15/tools/battery_test` 用真实 production 头编译运行（非空壳/复制实现）：

1. `gcc -O2 -g -std=gnu11 -Wall -Wextra -Werror -Ishim -I../../sources/gki/common/drivers/power/supply -o /tmp/begonia_battery_model_test battery_model_test.c` → rc 0；运行 **pass=73 fail=0**。覆盖非法参数/permille/rfg/full/time、±20000 uA 锚定边界、锚点 base 修正后的 CAR delta、0.085 uAh/LSB 与整数换算、OCV/库仑独立输入不互相污染、校准不可变 true、重复/后退时间戳、gap>10s、32 位 wrap、TTL 精确边界与过期、增量超过设计容量拒绝不钳位、重新锚定清 invalid、极端 INT_MIN 电流仅置 invalid 不伪造容量。日志 `battery_model_compile.log`、`battery_model_test.log`。
2. `gcc -O2 -g -std=gnu11 -Wall -Wextra -Werror -Ishim -I../../sources/gki/common/drivers/power/supply -o /tmp/begonia_mt6360_txn_mock_test mt6360_txn_mock_test.c` → rc 0；运行 **pass=35 fail=0**。内存 mock 统计 callback/字节数，验证 0x34 两消息、大端偏移、四 allowlist、每读恰好一次事务、错 slave `0x1a/0x64/0x4e/0x00/0x35`/错寄存器均在 callback 前拒绝、remote error 原样传播、短读 -EIO 且输出不变、NULL 保护、确定性寄存器区分；并测试 production identity predicate 接受 nr5+正确 OF，拒绝 nr4/6、无 OF、不同控制器、子节点、伪后缀。日志 `mt6360_mock_compile.log`、`mt6360_mock_test.log`。
3. 既有 `make check`：`battery_calc tests: pass=82 fail=0`，回归成功，日志 `legacy_calc_test.log`。
4. `git diff --check` 两 tracked 文件 rc0。Lead 的 QEMU `BUILD_OK` 覆盖两个驱动 C 文件（m00482）；无其他 kernel build/run 证据。

证据目录 `/home/Fog/projects/begonia-gki-5.15/evidence/p3c27/battery/`：`battery_evidence.json`（已 JSON 校验）、上述六份 compile/test log、本 `handoff.md`。

## 配置/集成清单（供 lead，不由我修改）

- 既有 feature 入口无需新 Kconfig：`CONFIG_BEGONIA_BATTERY=y`（如已有 `begonia_gki_power_v20.config`、`begonia_gki_v201_power.config`、`begonia_gki_combined_v20.config`）；`CONFIG_BEGONIA_POWER_MON=y` 仅属既有 monitor。`CONFIG_BEGONIA_MT6360_VBUS=y`（已有 `begonia_gki_v27_mt6360.config`）；MT65xx 控制器通用配置 `CONFIG_I2C_MT65XX=y`（既有 v27 i2c/android diag configs）。Makefile/Kconfig 已含条目，本次未改，新头由驱动本地 include，无需新增对象。
- 真实电池必需 runtime DT：`mediatek,mt6359_gauge`（或 `mediatek,mt6359-gauge`）Node、MT6359 PMIC/regmap owner ready、`mediatek,bat_gm30` 的 `R_FG_VALUE` 与 `battery0_profile_t1`（3-tuple q,v tenths,u 表、两行以上）以及正确 ADC/CAR/cur 通道。当前精简 DTS 没这些节点，不能因 BUILD_OK 宣称实机采集成功。
- MT6360 attach 还需要真实 runtime OF adapter5 为 MT6785 I2C5@11016000 且硬件是目标 Begonia；若 bootloader/DT 没有该节点，应保持 UNVERIFIED，而不是放宽门禁或扫总线。集成 owner应决定是否/如何由既有 DT 资产提供节点并用实机只读证据核对，不建议直接 copy vendor regulator/charger nodes 触发写入。
- 下一步实机只读验证（需另行授权，非本轮）：`battery_diag` 原始 ADC/CAR/cur 与 stock vendor sysfs 同刻采样对照、确认 CAR 寄存器高低位 latch 语义、权威数据手册核对逻辑/物理地址、审清电流 610 与 6.10352 单位、量化 VBIF28/温度、确认真实 thermal_zone type；在这些证据前不要开启 calibrated CAPACITY/TEMP/HEALTH 或任何充电/保护寄存器写。

## 未完成 / 阻塞

- 未有授权实机读取，故实机寄存器值、adapter5 attach、芯片具体 register physical pages、电流量级/单位、温度与 thermal_zone0 仍属未验证，不伪造。
- 本次只完成离线可审源码/host 测试/失败关闭行为；生产级 OCV 温度补偿、profile 自动选择、量产 CAR 初始种子和完整实时 VBIF 校准因缺硬件证据/接口仍未实现，由 `not_calibrated` 明确暴露。无其他应在本轮扩展的工作。
