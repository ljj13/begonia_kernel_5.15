# P2.12 Clock Provider 与 UART 完整适配（clk-uart 交付）

任务：`task-24`（P2.12）。工程根 `/home/Fog/projects/begonia-gki-5.15`，内核树 `sources/gki/common`（5.15.216，HEAD `afaaa030ccf44c4ee1b97f22b8e463db7257ee7c`，分支 `port/begonia-5.15-bringup`）。
状态：**PARTIAL**。代码侧完成且单文件编译验证过；UART0 bus clock 与 CLK_OF_DECLARE 三分类有实证结论；DT 落地（dts-audit 独占写作用域）、平台驱动化、开机验证不在本任务可完成范围内（且宿主 MCE 纪律禁止整树构建/开机），故不标 CLOSED。
本报告为 2026-12-12 19:39 宿主 MCE 重启后**重写版**：已按 4.14 活分支逐个复核行号，修正了第一版里引用死分支（`#if MT_CCF_BRINGUP`）行号的错误。

## 0. 结论速览

| 项 | 结论 |
|---|---|
| UART0 bus clock | **已解决**：`<&infracfg_ao INFRACFG_AO_UART0_CG>`（id 21，0x10001080 bit22），父 mux `uart_sel`（id 6）→ `univpll_d3_d8` / `clk26m`。不是 clk26m shim，不是 fixed-clock。 |
| `clk-mt6785.c` 表数据 vs 4.14 | 17 张表 / 393 clock **零差异**（脚本 fielddiff=0、top_muxes structural mismatches=0、width violations=0，见 §5）。无 gate bit / mux 表 / PLL 参数 bug。 |
| 本轮改了什么 | 仅 1 类：14 个 init 函数加 `if (!clk_data) return;`（OOM 空指针防护）。文件 3516 行。 |
| `mt6785_clk_probe` | **不存在**。当前注册 = 28 个 `CLK_OF_DECLARE_DRIVER` + `arch_initcall`，**不可模块化**（Kconfig 虽 tristate，但 `CLK_OF_DECLARE` 只对 built-in 生效，且没有 MODULE_* / platform_driver）。 |
| CLK_OF_DECLARE_DRIVER 三分类 | (1) 必须早期内建：**当前 0 项**（有证据：无早期消费者）；(2) 可重构为 platform_driver：**14/14**（mt6779 同族先例）；(3) 暂不可判断：3 项具体风险（§3.4）。 |
| 未做 / 交出去 | 11 个 provider + sleep 节点 DT、UART/MMC 消费者 clocks 片段 → `proposal_clk.txt`（dts-audit）；开机实测 → 无硬件，留给 lead。 |

## 1. 交付物

- 代码：`sources/gki/common/drivers/clk/mediatek/clk-mt6785.c`（本轮唯一改动 = 14 处空指针防护；`git status` 显示该文件与 `include/dt-bindings/clock/mt6785-clk.h` 为 untracked，Kconfig/Makefile 为 M，均无 commit）
- 交接件：`docs/_parts/proposal_clk.txt`（provider DT 片段、compatible↔of_match 表、UART/MMC/PMIC 消费者 clocks、clock ID 抽样表）
- 本报告：`docs/_parts/p2_clk2.md`

## 2. UART0 bus clock（问题 1）

### 2.1 证据链（全部活分支）

- 4.14 原厂 DTS（权威）：`sources/ref/begonia-dev_14.0/arch/arm64/boot/dts/mediatek/mt6785.dts:2091-2100`，`apuart0: serial@11002000`：
  ```
  clocks = <&clk26m>, <&infracfg_ao INFRACFG_AO_UART0_CG>;   // :2095
  clock-names = "baud", "bus";                                // :2096
  ```
- ID：`INFRACFG_AO_UART0_CG = 21`（5.15 `include/dt-bindings/clock/mt6785-clk.h:236`；4.14 头文件同值）。
- 4.14 驱动活分支：`ref/.../drivers/clk/mediatek/clk-mt6785.c:2090-2091`
  ```
  GATE_INFRA0(INFRACFG_AO_UART0_CG, "infra_uart0",
      "uart_sel", 22),
  ```
  （:1857 的 `GATE_INFRA0_DUMMY` 在 `#if MT_CCF_BRINGUP` 死分支，`MT_CCF_BRINGUP=0` 定义在 :28；第一版报告误引 1857/2089，已更正。）
- 5.15 移植：`clk-mt6785.c:1618-1620` 同 gate、父名 `uart_sel`、bit 22；gate 寄存器组 `infra0_cg_regs` = set/clr/sta `0x80/0x84/0x90`（`clk-mt6785.c:1481-1485`，4.14 :1720-1724 同），绝对地址 `0x10001080/84/90`。
- 父 mux：`clk-mt6785.c:1095-1098`
  ```
  MUX_GATE_CLR_SET_UPD(TOP_MUX_UART, "uart_sel", uart_parents,
      CK_CFG_5, CK_CFG_5_SET, CK_CFG_5_CLR,
      0, 1, 7,
      0x004, 20),
  ```
  字段：shift 0、width 1、gate bit 7、更新寄存器 `CLK_CFG_UPDATE=+0x004` bit20；`CK_CFG_5=0x70 / SET=0x74 / CLR=0x78`（`clk-mt6785.c:271-273`）。4.14 活分支同参：`:1331-1335`（`MUX_CLR_SET_UPD` 在 4.14 已含 gate 字段，5.15 对应宏改名 `MUX_GATE_CLR_SET_UPD`）。
- `uart_parents = {"clk26m","univpll_d3_d8"}`：5.15 `:729`，4.14 `:701`（同名同序）；`univpll_d3_d8` factor：5.15 `:363`，4.14 `:335`。
- 8250 驱动：`drivers/tty/serial/8250/8250_mtk.c` 的 `"baud"`（:483，可缺省）、`"bus"`（:498，必需）；bus 在 `startup` 使能（:444）/`shutdown` 关闭（:428）；`uartclk = clk_get_rate(baud)`（:569）；of_match 仅 `"mediatek,mt6577-uart"`（:663-664），现有 DT compatible 已满足。

### 2.2 修正与 DT 片段

bus clock 的 phandle 在 **infracfg_ao**，不是 topckgen：
```dts
serial0: serial@11002000 {
    ...
    clocks = <&clk26m>, <&infracfg_ao INFRACFG_AO_UART0_CG>;
    clock-names = "baud", "bus";
};
```
- 打开后使能链：`clk26m`（26MHz fixed-clock）→ `uart_sel` mux → `infra_uart0` gate（0x10001080 bit22）→ 8250。
- 4.14 用同一条链跑通（同 gate bit、同父 mux、同 26MHz），5.15 侧 8250 只读 uartclk 算分频、不调 `clk_set_rate`，所以不需要任何 rate 传播或 fixed-clock 补丁。
- 现状 `<&clk26m>, <&clk26m>` 的问题：bus 拿到的是 26MHz 固定时钟（无 gate ops），`infra_uart0` 永远不会被 enable；只有 bootloader 已开 gate 时才「碰巧能用」，`clk_disable_unused` 或任何 shutdown 后即失效。

## 3. CLK_OF_DECLARE_DRIVER 三分类（问题 3）

### 3.1 注册事实

`clk-mt6785.c` 共 28 个 `CLK_OF_DECLARE_DRIVER`：
- 14 个 4.14 原样 compatible（`mediatek,topckgen` 等）：2499 / 2538 / 2721 / 2755 / 2784 / 2813 / 2845 / 2873 / 2904 / 2935 / 2966 / 2996 / 3026 / 3056
- 14 个 SoC 前缀 compatible（`mediatek,mt6785-*`）：3464-3491（逐条见 proposal §F）
- 另有 `arch_initcall(clk_mt6785_init)`（3493-3514）：只做 SPM 基址解析（先 `mediatek,mt6785-sleep` 后 `mediatek,sleep`），不注册 clock，缺失只告警。

框架语义：`CLK_OF_DECLARE_DRIVER` 与 `CLK_OF_DECLARE` 的区别只在后者由 `of_clk_init` 置 `OF_POPULATED`（`include/linux/clk-provider.h:1300-1306`），即前者允许后续 platform device 再绑定同一节点。两者都只对 built-in 生效（`of_clk_init` 只遍历链接进 vmlinux 的 `__clk_of_table`，`drivers/clk/clk.c:5327` 起）。4.14 是同一套机制。

### 3.2 分类 1：确实必须早期内建 —— 当前 0 项

判据：是否存在 `time_init()` 期间就必需 clk 的消费者。实测：
- arm64 `of_clk_init(NULL)` 在 `arch/arm64/kernel/time.c:59`（`time_init` 内、`timer_probe()` 之前）。
- timer 是 `arm,armv8-timer`（`mt6785.dtsi` timer 节点），频率来自 CNTFRQ，DT 无 `clocks`；无 `mediatek,mt6577-timer`/apxgpt 节点。
- 5.15 `mt6785.dtsi` 全部 `clocks =` 仅 3 处：pwrap（:348）、uart0（:363）、uart1（:373），均为 platform device，probe 晚于 `of_clk_init`。
- `grep -rn 'assigned-clocks\|assigned-clock-rates' arch/arm64/boot/dts/mediatek/mt6785*.dts*` → 0 条。
- `clk26m` 由独立 fixed-clock 驱动提供，不依赖本文件。

结论：**当前没有任何 provider 必须在早期注册**。保留 `CLK_OF_DECLARE_DRIVER` 的理由仅是 4.14 写法延续 + 无可开机硬件时不动启动顺序，不是框架需求。若将来加入需要 clk 的 early timer 或 earlycon 依赖 clk，需要重新评估（这一条是条件性结论，不是永久真理）。

### 3.3 分类 2：可重构为 platform_driver —— 14/14

先例与机制证据：
- `drivers/clk/mediatek/clk-mt6779.c:1231-1306`：`mtk_topckgen_probe` / `mtk_infracfg_probe` / `mtk_apmixedsys_probe` 用 `devm_platform_ioremap_resource` + `mtk_alloc_clk_data`（NULL 检查）+ `of_clk_add_provider`；`of_match` 1275-1295；`platform_driver` + `arch_initcall` 1308-1318；**无** `CLK_OF_DECLARE`。
- `arch/arm64/boot/dts/mediatek/mt6779.dtsi:151-190` 的 topckgen/infracfg_ao 用 `"mediatek,mt6779-topckgen","syscon"`，与 mt6785 现有节点同构。
- syscon 驱动无 `of_match_table`，只有 `id_table "syscon"`（`drivers/mfd/syscon.c:302-337`，`postcore_initcall`）；platform bus 对 DT 设备命名 `<addr>.<nodename>`（`drivers/of/platform.c:74-90`），`platform_match` 只比对 `pdev->name` 与 id_table（`drivers/base/platform.c:1322-1344`）→ 节点名 `syscon@...` 与 compatible 里的 `"syscon"` 都不会阻止 clk 的 platform_driver 绑定，也不会被 syscon 抢注。
- 父名惰性解析：`clk_core_get_parent_by_index` → `clk_core_lookup`（`drivers/clk/clk.c:523-559`），父 provider 晚注册不失败；消费者 `__of_clk_get_from_provider` 遇未注册 clock 返回 `-EPROBE_DEFER`（`:4551-4553`）。
- 逐个：topckgen/infracfg_ao/apmixed 可直接套 mt6779 probe；audio/camsys/imgsys/mfgcfg/mmsys/vdec/venc/apu_conn/apu0/apu1/apu_vcore 用自己的节点 + of_match 即可（`device_node_to_regmap` 在 probe 中同样可用）。mmsys 4.14 的自引用 clocks hack（4.14 dts:3079-3084）是 display 驱动用的，转 platform_driver 时可保留可删，不阻塞 clock 注册。

### 3.4 分类 3：暂不可判断 —— 3 项（UNVERIFIED，不编造）

1. bootloader/ATF 是否在 Linux `of_clk_init` 之前置位并依赖某些 gate 保持（如 `INFRA_CG0=0x03aff900` 含 UART0 bit21）。无硬件无法证伪；转 platform_driver 会把 provider 注册从 `time_init` 挪到 `arch_initcall`，窗口期内 CCF 看不到这些 clock（只要无消费者在窗口期使用即无影响）。
2. `clk_disable_unused`（`drivers/clk/clk.c:1412-1451`；4.14 `ref/.../clk.c:818-852` 同语义，`late_initcall_sync`）与 8250 `startup` 使能 bus（:444）的先后：前者早于 8250 probe，理论上可能关掉未被 claim 的 UART gate。4.14 也存在同样机制，实际是否出问题**无法开机验证**。候选缓解（未实施，不拍脑袋改）：bootargs `clk_ignore_unused` 或给 `infra_uart0` 加 `CLK_IS_CRITICAL`。
3. `TOP_MUX_AXI` 的 `CLK_IS_CRITICAL`（5.15 `:1022`，4.14 活分支 `:1256`，两侧同标）是否足以避免 DRAM/emmc 降频：无硬件不可验证。

### 3.5 建议

保留现状是 bringup 风险最小选择（与 4.14 同序，`_DRIVER` 变体又给未来转换留门）。要模块化时：删 `CLK_OF_DECLARE_DRIVER` 行、`of_iomap` → `devm_platform_ioremap_resource`、加 `MODULE_DEVICE_TABLE`/`module_platform_driver`，并把 `clk_mt6785_init` 的 SPM 解析逻辑并入 probe（或保留 arch_initcall）。此改动需整树构建 + 开机，交 lead。

## 4. clock ID ↔ 寄存器 ↔ parent 树（问题 2，抽样 14 条）

完整表在 `proposal_clk.txt` §A/§C。抽样（4.14 行号=活分支）：

| clock | id | 4.14 | 5.15 | 寄存器/参数 | 一致 |
|---|---|---|---|---|---|
| TOP_MUX_UART | 6 | :1331 | :1095 | CK_CFG_5 0x70，shift 0，width 1，gate 7，upd 0x004 bit20 | 是 |
| INFRACFG_AO_UART0_CG | 21 | :2090 | :1619 | 0x10001080 bit22 | 是 |
| INFRACFG_AO_UART1_CG | 22 | :2092 | :1621 | 0x10001080 bit23 | 是 |
| TOP_MUX_MSDC50_0_HCLK | 8 | :1341 | :1105 | CK_CFG_5 0x70，shift 16，width 2，gate 23，upd bit22 | 是 |
| TOP_MUX_MSDC50_0 | 9 | :1347 | :1111 | CK_CFG_5 0x70，shift 24，width 3，gate 31，upd bit23 | 是 |
| TOP_MUX_AXI | 1 | :1256 | :1022 | flags CLK_IS_CRITICAL（两侧） | 是 |
| INFRACFG_AO_MSDC0_CG | 29 | :2107 | :1635 | 0x10001088 bit2 | 是 |
| INFRACFG_AO_MSDC0_SCK_CG | 32 | :2113 | :1641 | 0x10001088 bit6 | 是 |
| INFRACFG_AO_AES_UFSFDE_CG | 80 | :2212 | :1741 | 0x100010a4 bit29（INFRA2） | 是 |
| INFRACFG_AO_MSDC0_SELF_CG | 82 | :2219 | :1748 | 0x100010c0 bit0（INFRA3） | 是 |
| APMIXED_MAINPLL | 1 | :3351 | :2588 | 0x1000c230/23c bit0，PCW 0x234 bit24，rsel 22，flags PLL_AO\|HAVE_RST_BAR | 是 |
| APMIXED_UNIV2PLL | 2 | :3358 | :2595 | 0x1000c240/24c，PCW 0x244 bit24，flags HAVE_RST_BAR | 是 |
| APMIXED_MSDCPLL | 7 | :3372 | :2609 | 0x1000c260/26c，PCW 0x264 bit24，flags 0 | 是 |
| TOP_CLK26M（fixed） | 0 | :273 | :301 | 父 "clk26m"，26,000,000 Hz | 是 |

寄存器组：infra0 `0x80/0x84/0x90`、infra1 `0x88/0x8c/0x98`、infra2 `0xa4/0xa8/0xac`、infra3 `0xc0/0xc4/0xc8`（5.15 `clk-mt6785.c:1481-1503`，4.14 `:1720-1736`，逐值相同）。

**未发现不一致。** 两个「看起来像问题但不是」的点：
- 4.14 死分支（`#if MT_CCF_BRINGUP`，991-1253）里 48 个 top mux 全带 `CLK_IS_CRITICAL` 且用 `_FLAGS` 宏；活分支（1254+）只有 AXI 带，其余用不带 flags 的宏。5.15 移植的是活分支（48 项 `MUX_GATE_CLR_SET_UPD`，仅 AXI 用 `_FLAGS`），**不是 bug**。第一轮我误判为「47 个 mux 丢 CLK_IS_CRITICAL」，本轮已用活分支证据推翻，未按错误结论改代码。
- 21 条父名（`clk26m`/`osc`/`osc2`/`fmem`/`msdc30_2_sel` 等）两侧都解析不到，属跨 provider/缺失 mux，不是本轮范围。

## 5. 客观比对（可重跑，本轮 19:54 重跑）

脚本 `D:\Project\REDMI\__cmpclk.py`（Python 正则解析宏调用、展开括号、按 ID 比对字段，并识别 `MT_CCF_BRINGUP` 活/死分支）：
- 17 张表全部覆盖：fixed_clks 1、top_divs 78、top_muxes 48、top_audmuxes 13、infra 110、mfg 1、apmixed 11、audio 28、cam 10、img 10、mm 49、vdec 2、venc 4、apu_conn 8、apu0 3、apu1 3、apu_vcore 4、plls 10。
- 结果：每张表 `common == 两侧数量`、`fielddiff=0`；`top_muxes structural mismatches: 0`；`width violations: 0`；`name count 4.14=393 5.15=393 only5.15=[] only4.14=[]`；`unresolved parents: 21 / 21`（同一批名字）。
- 输出：`/tmp/clkcmp.txt`（6,018 B）+ `/tmp/clkcmp.json`（181,402 B），rc=0。
- 局限：脚本只验证表项字段一致（4.14 是权威，脚本是复读机），寄存器地址与硬件语义另由 §4 手工抽样核对；PLL 行号取活分支 `#else`（4.14 :3351 起），两个分支的 10 条 PLL 有差异（死分支带 PLL_AO），脚本按活分支比。

## 6. 本轮实际改动（逐条）

唯一改动：14 个 init 函数中 `clk_data = mtk_alloc_clk_data(NR_CLK);` 之后插入
```c
	if (!clk_data)
		return;
```
位置（`clk-mt6785.c`）：2433、2514、2672、2738、2769、2798、2828、2859、2888、2919、2950、2980、3010、3040（`grep -n 'if (!clk_data)'` 实测 14 条）。
理由：`mtk_alloc_clk_data()` 返回 NULL 表示 kzalloc 失败；原代码未检查就传给 `of_clk_add_provider()`，之后 `clk_*` 会解引用 NULL —— 低概率 OOM 空指针。不改任何正常路径行为。
**未改**：表数据、gate bit、mux、PLL 参数、Kconfig、Makefile、任何 DTS。第一轮误报未落地为改动。

## 7. 编译验证（非整树，遵守宿主 MCE 约束）

14:29（MCE 重启前）实跑：
```
make O=/tmp/kb-mt6785 ARCH=arm64 CROSS_COMPILE=aarch64-linux-gnu- defconfig
scripts/config --file /tmp/kb-mt6785/.config -e COMMON_CLK -e COMMON_CLK_MTK -e COMMON_CLK_MT6785
make O=/tmp/kb-mt6785 -j1 drivers/clk/mediatek/clk-mt6785.o
→ rc=0，产物 /tmp/kb-mt6785/drivers/clk/mediatek/clk-mt6785.o（222,192 B）
```
这是单目标编译（非整树 make、非 bazel）。19:29 重启后 `/tmp` 被清空，产物已不在；按 lead「只做 clang -fsyntax-only 或留统一构建」的纪律，本轮**没有**重跑编译（改动仅 14 处三行 guard，语义为零风险，但严格说编译证据是重启前的）。

## 8. MMC / PMIC / UART 时钟依赖链（问题 5）

| 消费者 | 5.15 驱动要的 clock | DT 现况 | 缺口 |
|---|---|---|---|
| UART0 | `baud`（8250_mtk.c:483，可缺省）+ `bus`（:498，必需） | `mt6785.dtsi:363` baud=clk26m 对、bus=clk26m **假** | bus 改 `<&infracfg_ao INFRACFG_AO_UART0_CG>`；provider 注册后 `clk_get` 才成功 |
| UART1 | 同上 | `:373` 同假 | id 22 |
| console 存活 | earlycon 用 bootloader 初始化的 UART；登录要 8250 probe 成功 | — | §3.4 风险 2（`clk_disable_unused`），候选缓解未实施 |
| MMC0 | `source`（必需，mtk-sd.c:2569 的 devm_clk_get("source")）、`hclk`（2573，"hclk"），可选 `bus_clk`/`source_cg`/`sys_cg`（2583/2587/2591），可选批量 `pclk_cg`/`axi_cg`/`ahb_cg`（2596-2600）；of_match 已含 `"mediatek,mt6785-mmc"`（:629，表 604-618） | `mt6785.dtsi:385-410` mmc0 **无 clocks 属性** | 加 `clocks = <&topckgen TOP_MUX_MSDC50_0>, <&infracfg_ao INFRACFG_AO_MSDC0_CG>; clock-names = "source","hclk";`；4.14 `msdc0-aes-clock` 对应 5.15 `source_cg`（AES_UFSFDE gate id 80），是否必需由 mmc probe 决定 |
| PMIC(pwrap) | `spi`、`wrap`（mtk-pmic-wrap.c:2213/2220/2227/2231） | `mt6785.dtsi:343-345` = clk26m+clk26m，与 4.14 `mt6785.dts:623-624` 完全一致 | 无时钟缺口（pwrap 还需 pmic 子节点/pinctrl，属 PMIC 任务） |

结论：UART/MMC 的 probe 缺口都只是 **DT clocks 属性 + provider 节点注册**；驱动侧无需新代码，不需要任何 fixed-clock。

## 9. 交接与未决

- → dts-audit：`docs/_parts/proposal_clk.txt`。三条重点：同一节点只用一种 compatible；provider 节点不加 `clocks`；sleep 节点不加 `#clock-cells`；vdec/venc 的额外 reg 窗口保留但 clk 驱动只用第一段。
- → lead：是否平台驱动化（需整树构建 + 开机）；`CONFIG_COMMON_CLK_MT6785` tristate 在 `CLK_OF_DECLARE` 下实际只能 built-in，若要模块化必须转 `module_platform_driver`。
- UNVERIFIED：§3.4 三项，均需开机验证，不编造结论。
