# P2.31-4 UFS 复核报告

范围：`sources/gki/common`（port/begonia-5.15-bringup，HEAD 49b2f247c）与 `sources/ref`（4.14）；只做静态源码/DTS/配置核对，不改内核源码。结论：A 补丁在其单目标范围内基本正确，但作用域、错误处理和 pinctrl 前提不完整；B 资源链静态大体齐备，真正阻断在 TF-A/PMIC 运行期；C 的 18 条关闭与启动无冲突。

## A. device_rename 兼容补丁

### A.1 作用域与副作用

- 绑定面：`drivers/ufs/host/ufs-mediatek.c:1507-1524` 的 `ufs_hba_mtk_vops` 只由 `ufs_mtk_probe()`（`:1532`）安装；`ufs_mtk_of_match`（`:44-47`）只有 `mediatek,mt8183-ufshci`。因此凡用该 compatible 的板子（begonia mt6785 及 mt8183 类板）都会走 `:1572`，mt8196/mt8192 不在此 5.15 树（无对应驱动），不会被改名。
- 本树实际 DTS 使用：`arch/arm64/boot/dts/mediatek/mt6785.dtsi:637` 与 `mt6785-begonia.dts:81-88` 是唯一命中；其他 SoC 字符串只在 `mt6785.dtsi:637/663` 作为 UFS/PHY compatible 出现，不是时钟/pinctrl provider。
- 副作用：`/sys/devices/platform/bootdevice` 会变（kobject 改名）；但 `bus_add_device()`（`drivers/base/bus.c:453-454`）创建的 `/sys/bus/platform/devices/<旧名>` 不会更新，`device_rename()` 只处理 class link（`drivers/base/core.c:4278-4284`）；`bus_remove_device()`（`drivers/base/bus.c:466`）与 `driver_sysfs_remove()`（`drivers/base/dd.c:456`）又按新名删除，结果是旧 bus/driver symlink 残留、新名缺失。内核自己在上游注释里就称这种 late rename 是 “complete mess”（`drivers/base/core.c:4254-4257`）。`KOBJ_MOVE`（`lib/kobject.c:545`）还会让 ueventd 重跑；对 UFS 功能本身无影响，但写死旧名的脚本/属性/`by-path` 会失效。
- 无 boot-type 门控：vendor 4.14 在 `sources/ref/begonia-dev_14.0/drivers/scsi/ufs/ufs-mtk.c:2706-2713` 只有 `get_boot_type()==BOOTDEV_UFS` 才 probe；5.15 的 `ufs_mtk_probe()` 无此判断。若某板 eMMC 才是 boot、UFS 只是数据盘，5.15 仍会把 UFS 命名为 `bootdevice`，与 fstab 的启动盘语义冲突。
- 同名冲突：`device_rename()` 经 `kobject_rename()`→`sysfs_rename_dir_ns()`→`kernfs_rename_ns()`（`fs/kernfs/dir.c:1635-1643`）；同父同名返回 0，已有同名则 `-EEXIST`。`:1573-1575` 只 `dev_warn` 后继续，probe 不失败，结果是旧路径 + fstab 找不到分区。

### A.2 生命周期与名称所有权

- `device_rename()` 实现：`drivers/base/core.c:4260-4297`，`get_device()`、`kstrdup(old_name)`、class 设备才做 `sysfs_rename_link_ns()`（platform device 无 class）、`kobject_rename()`、`put_device()`、`kfree(old_name)`。
- `kobject_rename()`：`lib/kobject.c:498-555`；`:509-512` 要求 `kobj->parent`；`:528` 对 new_name 做 `kstrdup_const()`；`:534` `sysfs_rename_dir_ns()` 完成 sysfs 改名后才在 `:540` 把 `kobj->name` 指向新串；`:539` 保存旧串，`:548` 释放旧串；`:545` 发 `KOBJ_MOVE`。
- 因此 rename 成功后，旧名字符串已由 kobject 释放；`pdev->name` 默认在 `drivers/of/device.c:43` 被设为 `dev_name(&ofdev->dev)`，即别名 `kobj.name`，若不更新就是悬空指针。补丁 `:1576` 的 `pdev->name = dev->kobj.name;` 是**必需且正确**的，与 vendor `ufs-mtk.c:883-884` 的 “backup pdev->name” 一致。
- 新名字的生命周期：`kstrdup_const("bootdevice")` 对 `.rodata` 字面量直接返回原指针，不分配；即使将来改为动态串，也归 kobject 所有，device release 时 `kfree_const(kobj->name)`。`pdev->name` 只是别名，不再单独拥有；`devres_release_all()` 与 `ufs_mtk_remove()`（`:1595-1602`）都不依赖旧名字符串，不冲突。
- 失败路径：`kobject_rename()` 失败时 `kobj->name` 保持旧串，`:1576` 不执行，`pdev->name` 仍有效；不会悬空。`kobject_rename()` 对无 parent 返回 `-EINVAL`（`:509-512`）；本 platform device 有 parent，不触发。
- pinctrl 前提：`drivers/base/dd.c:572` 在 probe 前执行 `pinctrl_bind_pins(dev)`，`create_pinctrl()` 会缓存 `dev_name()` 旧指针；若 DTS 加 `pinctrl-0`，`:1572` 释放旧名后即 UAF。vendor 在 `ufs-mtk.c:859-875` 明确注释了这个 panic，并要求删除 DT 默认 pin state。当前 `mt6785.dtsi:636-654` 无 pinctrl 属性，暂安全；**不能在不改 rename 位置的前提下给 UFS 加 pinctrl**。

### A.3 错误处理、顺序与回滚

- 错误处理不完整：`:1573-1575` 失败只告警，`:1579` 的 `ufshcd_pltfrm_init()` 会覆盖 `err`，probe 继续成功；没有“rename 失败即失败”的回退，也没有旧名 fallback。若目标是保证 Android 挂载，rename 失败应 `return err`（probe 失败，至少可诊断），或让 userspace 走 by-name。
- 顺序：`ufs_mtk_probe()` 先做 reset supplier 查找（`:1540-1562`）和 rename（`:1572`），再 `ufshcd_pltfrm_init()`（`:1579`）；后者才 `devm_ioremap_resource()`、申请 IRQ、`scsi_host_alloc()`（`drivers/ufs/core/ufshcd.c` 内）并创建 scsi/block 子设备。故 scsi_host、`sdX`、`/dev/block/platform/bootdevice/by-name` 看到的是新名字；rename 的 `KOBJ_MOVE` 发生在子设备 add 之前，ueventd 不会先建旧路径再补建。
- 回滚：若 rename 成功而 `ufshcd_pltfrm_init()` 失败，名字保留为 `bootdevice`，没有子设备/分区，只是 sysfs 残留；devres 在 probe 失败时释放，不会访问旧名。若 rename 成功而后续 `ufs_mtk_init()` 失败，同理；没有名字回滚，但无 UAF。
- 设备模型残留：`device_rename()` 只改 kobject/class link，不改 `bus_add_device()` 的 bus symlink 和 `driver_sysfs_add()` 的 driver symlink；故 `/sys/bus/platform/devices/bootdevice`、`/sys/bus/platform/drivers/ufshcd-mtk/bootdevice` 不保证存在，旧名 symlink 可能残留。P3-C 检查以 `/sys/devices/platform/bootdevice` 为准。
- `ufs_mtk_remove()` 不恢复旧名；unbind/rebind 时 `device_rename()` 对同名返回 0，重复无害；设备销毁时 kobject 释放名字，`pdev` 随之释放，无 double free。

### A.4 更符合设备模型的长期方案与代价

| 方案 | 改法 | 代价/风险 |
|---|---|---|
| fstab 改 `PARTUUID=` | 改 boot ramdisk 的 fstab；GPT 分区 UUID 稳定 | 需重打包 boot/AVB 重签；动态分区（system/vendor）无 PARTUUID；每台机器/重分区后 UUID 变 |
| fstab 改 `/dev/block/by-name/` | 依赖 ueventd 的全局 by-name 或加 symlink | 只需 ramdisk 改动；须确认该 ROM 的 ueventd 生成全局 by-name；AVB 重签 |
| ueventd 规则加 symlink | 在 ramdisk `ueventd.rc` 给 platform 设备加 `symlink` | 内核零改动、最小；需 ramdisk 可改；SELinux 标签/路径兼容要验证 |
| udev `/dev/disk/by-*` | Linux 下用 udev 规则按 UUID/PARTUUID 建 by-* 链接 | Android 没有 udev（只有 ueventd），只适用 Linux；不解决 Android fstab |
| DT `aliases` | 给 UFS 节点加 alias | 对 platform device 名**无效**：`of_device_make_bus_id()`（`drivers/of/platform.c:74-98`）只用 reg/节点名，不读 alias；零收益 |
| 核心 `bus_id`/DT 属性 | 让 `of_device_alloc()` 的 `bus_id`（`drivers/of/platform.c:146-149`）来自 `linux,device-name` 或 auxdata，在 `device_add` 前定名 | 5-10 行核心 + binding；无 UAF、无 `KOBJ_MOVE`、无 bus/driver symlink 残留；最符合设备模型，但需上游接受，GKI 合并成本最高 |
| 保留 scoped rename | 仅对 `mediatek,ufs-bootdevice` 属性/启动类型为 UFS 的板 rename；失败即 probe 失败 | 改动小、可回退；仍非上游风格；pinctrl 约束仍在；bus/driver symlink 残留仍在；多 SoC 需逐板属性 |

上游态度：`drivers/base/core.c:4254-4257` 明确写 “Make up a real name ... never rename kernel devices later, it's a complete mess”；因此 `device_rename` 只能作为 bring-up 临时补丁，长期应把名字放到 `device_add` 前（`bus_id`/DT 属性）或交给 userspace 的 by-name 解析。

建议：能改 ramdisk 就优先“fstab by-name + ueventd symlink”（内核零改动）；必须内核侧解决则走 `bus_id`/DT 属性，而不是无条件 rename；`DT aliases` 不要选。

### A.5 “源码出现 device_rename” 与 “运行期已验证” 必须分开

- 源码事实：`drivers/ufs/host/ufs-mediatek.c:1572` 是 5.15 树内唯一 `device_rename` 调用（`grep -rn device_rename drivers/ufs/` 仅此一处）；提交 `14e1dad3a66e5456cb8af09248f11b7d890d41c3` 正文自述 “Verified only to compile and to match the vendor behaviour; runtime sysfs path is not yet verified on hardware (P3-C)”。
- 文档事实：`docs/_parts/p2_ufs20.md`、`docs/_parts/p2_ufs_port.md` 只有静态推演；`docs/P2_STORAGE_HOST_FINAL.md` 的 P2.21/P2.22 也没有 5.15 实机日志。唯一的 `bootdevice` 运行期证据来自 4.14 原厂日志/`fstab.mt6785`，不能外推到 5.15。
- 运行期**未验证**：`/dev/block/platform/bootdevice/by-name`、`/sys/devices/platform/bootdevice` 在 5.15 上是否出现，尚无证据。P3-C 需实机核对：`dmesg | grep -i "failed to rename\|ufshcd"`、`ls -l /sys/devices/platform/bootdevice`、`ls -l /dev/block/platform/bootdevice/by-name`、`ls /dev/block/by-name`、`cat /proc/cmdline`（`androidboot.boot_devices`）；另查 `ls -l /sys/bus/platform/devices | grep -E "bootdevice|ufshci"` 与 `ls -l /sys/bus/platform/drivers/ufshcd-mtk`，确认是否出现 A.1 的 bus/driver symlink 残留。`/sys/bus/platform/devices/bootdevice` 不能作为唯一判据。
- 结论表述：源码层面“已改名为 bootdevice”成立；运行期“by-name 路径可用”不成立（未验证）。两者不能混写。

## B. UFS 真实运行期依赖链

### B.1 调用顺序（按 5.15 实际代码）

`ufs_mtk_probe()`（`ufs-mediatek.c:1532`）→ reset supplier 查找/`device_link_add`（`:1540-1562`）→ rename（`:1572`）→ `ufshcd_pltfrm_init()`（`:1579`）→ `ufshcd_init()`（`drivers/ufs/core/ufshcd.c`）→ 核心 `ufshcd_init_clocks()`/`ufshcd_init_vreg()`（`ufshcd.c:9208-9223`）→ `vops->init` 即 `ufs_mtk_init()`（`ufs-mediatek.c:856`）。

注意：任务文字写的顺序 `probe→init→pltfrm` 与 5.15 实际不符；`ufs_mtk_init()` 是 `vops->init`，由 `ufshcd_init()` 调用，故在 `ufshcd_pltfrm_init()` 之后。静态依赖仍要按实际顺序核。

- `ufshcd_pltfrm_init()`：`drivers/ufs/host/ufshcd-pltfrm.c:337-380`，依次 `devm_ioremap_resource()`、`platform_get_irq()`、`ufshcd_alloc_host()`、挂 vops、`ufshcd_parse_clock_info()`、`ufshcd_parse_regulator_info()`、`ufshcd_init_lanes_per_dir()`、`ufshcd_init()`。
- `ufs_mtk_init()`：`:856-933`，顺序为 `ufs_mtk_init_host_caps()`、`ufs_mtk_bind_mphy()`、`ufs_mtk_init_reset()`、caps、`ufs_mtk_init_clocks()`、`ufs_mtk_mphy_power_on(true)`、`ufs_mtk_setup_clocks(true, POST_CHANGE)`、读 `REG_UFS_MTK_IP_VER`、`cpu_latency_qos_add_request()`。
- 关键点：核心在 `ufs_mtk_init()` 之前已 `devm_clk_get()` 并 `clk_prepare_enable()` 4 路 clock（`ufshcd.c:9208-9215`、`:9066`），`ufs_mtk_init()` 里再按 `ufs_sel` 缺失清 CLK_SCALING；reset/PHY 的 `-EPROBE_DEFER` 由 `ufs_mtk_probe()` 原样返回。

### B.2 逐项对照（5.15 代码 + mt6785 DTS + 结论）

结论列用三档：已满足 / 缺失 / 无法静态判断；“不需要”表示 5.15 驱动不请求该资源，不等于缺失。

| 资源 | 5.15 代码位置 | mt6785 DTS/配置 | 结论 |
|---|---|---|---|
| clock（4 路） | `ufs-mediatek.c:909,919,744-777`；`ufshcd-pltfrm.c:22-70` | `mt6785.dtsi:642-647`（`ufs`/`unipro`/`mp`/`aes`，freq 全 0）；provider `:293-335`；`COMMON_CLK_MT6785=y`（r8:5351） | 已满足；freq=0 跳过 `clk_set_rate`（`ufshcd.c:9149-9158`），仅 CLK_SCALING 关闭 |
| reset（3 路） | `ufs-mediatek.c:178-200` `hci_rst/unipro_rst/crypto_rst` | `mt6785.dtsi:649-651`；`infracfg_rst:316-331`（ti,syscon-reset，3 组 reset-bits）；`RESET_TI_SYSCON=y`（r8:6077）、`MFD_SYSCON=y`（r8:3354） | 已满足；probe 对 `ti,syscon-reset` provider 做 `device_link_add`（`:1540-1562`），DORMANT→EPROBE_DEFER |
| regulator vcc | `ufs-mediatek.c:780-820`；`ufshcd-pltfrm.c:123-160` | `mt6785-begonia.dts:86` `vcc-supply=<&mt_pmic_vemc_ldo_reg>`；`mt6359.dtsi:223-228`；`REGULATOR_MT6359=y`（r8:3442） | 已满足（静态）；VEMC 运行期由 PMIC/I2C 提供，未实机验证 |
| regulator vccq/vccq2 | `ufs-mediatek.c:822-844`；`ufshcd-pltfrm.c:163-192` 仅可选 | DTS 无 `vccq`/`vccq2`；vendor 注释称 VCCQ2 外部常开、VCCQ 不支持 | 不适用/无法静态判断；`ufs_mtk_vreg_fix_vccqx()` 无 supply 时 no-op，不阻断 |
| PHY | `ufs-mediatek.c:237-273`（`devm_of_phy_get_by_index(np,0)` :244）；`phy-mtk-ufs.c:171-200` | `mt6785.dtsi:662-670`（`mediatek,mt8183-ufsphy`，reg 0x11fa0000/0xc000，clocks unipro/mp，status 由 `mt6785-begonia.dts:81` 打开）；`PHY_MTK_UFS=y`（r8:6107） | 已满足；`-EPROBE_DEFER` 透传（:246-254），`-ENODEV` 容忍但本 DTS 有 PHY |
| power-domain | 驱动未请求（无 `dev_pm_domain_attach`） | `mt6785.dtsi` 无 `power-domains`（grep 0） | 不需要（5.15 驱动不消费）；硬件若需，属未建模风险 |
| interconnect | 驱动未请求（无 `interconnect` 调用） | DTS 无 `interconnects` | 不需要 |
| SMC 固件 | `ufs-mediatek.h:83-90/193-200/205-226`，FID `MTK_SIP_UFS_CONTROL=MTK_SIP_SMC_CMD(0x276)` | 无 DTS 资源可查；TF-A 实现见 docs | 无法静态判断（bit0/1 有 4.14 证据；bit3 无；2/5/6/7 未知） |
| GPIO | 驱动无 `gpio`/`gpiod` 调用 | DTS 无 `gpios` | 不需要 |
| pinctrl | 驱动无 `devm_pinctrl_get`；DTS 无 `pinctrl-0` | `mt6785.dtsi:636-654` 无 pinctrl | 不需要；但一旦添加即触发 A.2 的 UAF |
| syscon | `ufs-mediatek.c:1540-1562` 找 `ti,syscon-reset` | `mt6785.dtsi:299-332` `infracfg_ao` 为 `syscon`+`simple-mfd`，`:316-331` 子节点 | 已满足；`simple-mfd` 缺失时子 reset 不会 populate（本 DTS 有） |

`MTK_SIP_UFS_CONTROL` 的位：bit0 VA09、bit1 device reset、bit2 crypto、bit3 refclk、bit5 host pwr、bit6 VCC num、bit7 device pwr（`ufs-mediatek.h:83-90`；调用点 `ufs-mediatek.c:151-161/1131-1157/1216-1223/1266-1334`）。TF-A 侧只有 bit0/bit1 在 4.14 有直接证据；bit3 无证据，bit2/5/6/7 的语义需 P3-C 实测。

### B.3 MT6785 未被显式覆盖的分支

1. `ufs_mtk_get_controller_version()`（`:709-732`）由 DME `PA_LOCALVERINFO` 决定 `hw_ver`（无 MT6785 表）；`ufs_mtk_pre_pwr_change()`（`:955-1007`）只在 `hw_ver.major>=3` 调 `ufshcd_dme_configure_adapt()`（`:1001-1005`），因此该分支是数据驱动，未按 MT6785 显式覆盖。
2. `ufs_mtk_dbg_sel()`（`:338-351`）按 `IP_VER>=0x36` 分流；MT6785 未在代码中命名，靠寄存器值命中。
3. `ufs_mtk_init_host_caps()`（`:602-623`）的五个 DT 属性（boost-crypt/va09/disable-ah8/broken-vcc/pmc-via-fastauto）DTS 全无；vendor 4.14 的对应能力未建模。
4. `ufs_mtk_vreg_fix_vcc()`（`:780-820`）无 `mediatek,ufs-vcc-by-num/ver` 时 `:801-802` 直接返回 0；vendor `vcc-voltage=3000000`（4.14 `mt6785.dts:2962`）未解析。
5. `ufs_mtk_vreg_fix_vccqx()`（`:822-844`）无 vccq/vccq2 时 no-op；vendor 的“VCCQ2 外部常开”未体现。
6. `ufs_mtk_setup_ref_clk()`（`:275-321`）用 SMC bit3；vendor 4.14 走 clk_buf，未见 bit3 证据；失败返回 `-ETIMEDOUT` 但 `ufs_mtk_pwr_ctrl()`（`:642-657`）不接收，`ufs_mtk_setup_clocks()`（`:667-707`）也不接收，最终 `ufs_mtk_init()`（`:918-919`）忽略。
7. suspend/resume 的 SMC bit5/bit7（`:1266-1334`）在 vendor 无对应证据；`ufs_mtk_vsx_set_lpm()`（`:1216-1223`）使用 `device_pwr_ctrl`，不是 boot 路径但语义需确认。
8. `ufs_mtk_init()` 无条件置 `UFSHCD_CAP_WB_EN` 和 `SKIP_MANUAL_WB_FLUSH_CTRL`（`:898-904`）；MT6785 为 UFS2.1 平台，若设备不支持 WriteBooster，依赖 `ufshcd` 的 device 检查，属未显式覆盖风险；`mediatek,auto-hibern8-timer`（vendor `:2977`=10）未被解析，但 `post_link` 硬编码 10/scale3（`:1104-1106`），值一致。
9. `lanes-per-direction`（vendor `:2974`=1）未被 5.15 解析；该属性只有 `ufs-qcom.c:169` 消费，mtk 不消费，故无功能影响，但 DTS 与 vendor 描述不一致。

### B.4 运行期阻断排序（静态可判）

1. TF-A/refclk：SMC bit3 无 4.14 证据，若 TF-A 未实现 `ufs_mtk_ref_clk_notify`，refclk ACK 超时（`:294-311`），链路起不来；且错误被上层忽略，表现是 link 超时而非 probe 报错。
2. PMIC/VEMC：`vcc-supply` 依赖 `mt6359` regulator + I2C/pwrap；`REGULATOR_MT6359=y`、`MTK_PMIC_WRAP=y`（r8:3442/5490）静态齐，但 PMIC probe 失败会使 UFS `-EPROBE_DEFER`/无电。
3. reset supplier：`device_link_add()` 在 probe 早期，若 `infracfg_rst` 未就绪则永久 DEFER；`RESET_TI_SYSCON/MFD_SYSCON=y` 静态齐，运行期仍需确认 `simple-mfd` 子节点已 probe。
4. rename 失败：只告警，内核仍 boot，但 Android fstab 找不到 `platform/bootdevice/by-name`，表现为 mount 失败（非 UFS 驱动失败）。
5. MT6785 未覆盖分支：refclk/device_reset/crypto/host-pwr 的 SMC 语义、VCCQ2/VA09、WriteBooster 均无 MT6785 显式表；需 P3-C 实机逐项确认。

## C. D 类配置最终审核

审核对象：`sources/gki/common/arch/arm64/configs/begonia_gki_defconfig:69-86` 的 18 条 `# ... is not set`，对照 `artifacts/dist_begonia_r8_repro/.config`（18 条均为 n）与 `docs/_parts/p2_config_review.md`。18 条在 `drivers/clk/mediatek/Kconfig`/`drivers/pinctrl/mediatek/Kconfig` 均无 `select`（grep 结果 `NO_SELECT`），故不会出现“被 select 又显式 off”的 Kconfig 冲突；真正启动依赖的 `SCSI_UFS_MEDIATEK`、`PHY_MTK_UFS`、`COMMON_CLK_MT6785`、`PINCTRL_MT6785`、`RESET_TI_SYSCON`、`MFD_SYSCON`、`MFD_MT6397`、`REGULATOR_MT6359`、`MTK_PMIC_WRAP` 在 r8 `.config` 均为 y。

| 行 | 符号 | 不冲突理由（逐条） | 恢复? |
|---|---|---|---|
| 69 | COMMON_CLK_MT2712 | begonia 三份 DTS 无 mt2712 时钟节点/消费者；无 select；r8=n | 不恢复 |
| 70 | COMMON_CLK_MT6797 | 同上（mt6797 不在本板 DTS）；r8=n | 不恢复 |
| 71 | COMMON_CLK_MT7622 | 无 mt7622 DTS；r8=n | 不恢复 |
| 72 | COMMON_CLK_MT8167 | 无 mt8167 DTS；r8=n | 不恢复 |
| 73 | COMMON_CLK_MT8173 | 无 mt8173 DTS；r8=n | 不恢复 |
| 74 | COMMON_CLK_MT8183 | `mt6785.dtsi:637/663` 仅用 mt8183 的 UFS/PHY **compatible 字符串**，没有 mt8183 时钟 provider 节点；UFS 时钟由 `COMMON_CLK_MT6785` 提供；r8=n | 仅当内核复用到 mt8183 时钟控制器时恢复 |
| 75 | COMMON_CLK_MT8192 | 无 mt8192 DTS；r8=n | 不恢复 |
| 76 | COMMON_CLK_MT8516 | 无 mt8516 DTS；r8=n | 不恢复 |
| 77 | PINCTRL_MT2712 | 无 mt2712 pinctrl 消费者；无 select；r8=n | 不恢复 |
| 78 | PINCTRL_MT6397 | PMIC `mt6359.dtsi` 无 pinctrl/gpio 子节点（grep 0），`MFD_MT6397=y` 只提供 MFD/RTC/regulator；r8=n | 仅当后续给 PMIC 加 pinctrl/按键时恢复 |
| 79 | PINCTRL_MT7622 | 无 mt7622 DTS；r8=n | 不恢复 |
| 80 | PINCTRL_MT8167 | 无 mt8167 DTS；r8=n | 不恢复 |
| 81 | PINCTRL_MT8173 | 无 mt8173 DTS；r8=n | 不恢复 |
| 82 | PINCTRL_MT8183 | 仅 UFS/PHY compatible 字符串，无 pinctrl 节点；UFS 引脚由 `PINCTRL_MT6785` 覆盖；r8=n | 仅当复用到 mt8183 pinctrl 时恢复 |
| 83 | PINCTRL_MT8192 | 无 mt8192 DTS；r8=n | 不恢复 |
| 84 | PINCTRL_MT8195 | 无 mt8195 DTS；r8=n | 不恢复 |
| 85 | PINCTRL_MT8365 | 无 mt8365 DTS；r8=n | 不恢复 |
| 86 | PINCTRL_MT8516 | 无 mt8516 DTS；r8=n | 不恢复 |

结论：18 条与启动需求**无冲突**，不需要恢复任何一行；上面三处“条件恢复”只在未来复用到对应 SoC/PMIC 功能时生效。`PINCTRL_MT6397` 被关掉不影响 `MFD_MT6397` 的 RTC/regulator（`drivers/mfd/Kconfig:931-939` 只 select MFD_CORE/IRQ_DOMAIN），但若后续启用 PMIC GPIO/按键，必须恢复 :78。`COMMON_CLK_MT8183` 与 `PINCTRL_MT8183` 的 off 不影响 `mediatek,mt8183-ufshci`/`mediatek,mt8183-ufsphy` 字符串匹配（驱动不按 SoC 选 clock provider）。

## D. 结论

- A：补丁对“单 UFS、UFS 启动”的 begonia 目标成立；`pdev->name` 更新是防 UAF 的必要修复。不足：作用域无 boot-type/DT 门控，rename 失败只告警，pinctrl 加入即 UAF，且 5.15 运行期路径未验证；不建议作为长期/上游方案。
- B：静态资源链（clock/reset/vcc/PHY/syscon）已满足；SMC 的 TF-A 语义、PMIC/VEMC 运行期、MT6785 未覆盖分支是剩余风险；按 B.4 顺序做 P3-C 实机验证。
- C：18 条 D 类关闭均无冲突，r8 `.config` 18 n + 9 个关键依赖 y；不需要恢复；仅保留三处条件恢复。
- 证据边界：本报告全部为源码/DTS/配置静态核对；`/dev/block/platform/bootdevice/by-name` 在 5.15 上**未运行期验证**。
