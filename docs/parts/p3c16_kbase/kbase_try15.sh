#!/bin/bash
set -u
D=/mnt/d/Project/REDMI/__wsl/p33
K=/home/Fog/projects/kbase_attempt/midgard
cat > $K/platform/mtk_platform_common/mtk_vendor_stubs_5_15.c <<'EOF'
/* Compile-only stubs for MTK vendor GPU power/DVFS hooks absent in 5.15 GKI.
 * No GPU power management is implemented here; module is compile-validation only.
 */
#include <linux/kernel.h>
#include <linux/errno.h>
#include <platform/mtk_platform_common.h>
#include <platform/mtk_mfg_counter.h>
#include <mtk_gpu_utility.h>
#include <ged_dvfs.h>

void mt_gpufreq_power_control_enable(bool cg, bool mtcmos, bool buck) { }
void mt_gpufreq_power_control_disable(bool cg, bool mtcmos, bool buck) { }
unsigned int mt_gpufreq_get_cur_freq(void) { return 0; }
void mtk_notify_gpu_power_change(int power_on) { }

int (*mtk_get_gpu_pmu_init_fp)(GPU_PMU *pmus, int pmu_size, int *ret_size);
int (*mtk_get_gpu_pmu_deinit_fp)(void);
int (*mtk_get_gpu_pmu_swapnreset_fp)(GPU_PMU *pmus, int pmu_size);
int (*mtk_get_gpu_pmu_swapnreset_stop_fp)(void);
unsigned int (*mtk_get_gpu_memory_usage_fp)(void);
bool (*mtk_dump_gpu_memory_usage_fp)(void);

bool mtk_register_gpu_power_change(const char *name, gpu_power_change_notify_fp callback) { return false; }
bool mtk_unregister_gpu_power_change(const char *name) { return false; }
unsigned long ged_dvfs_get_last_commit_idx(void) { return 0; }
EOF
P=/home/Fog/projects/begonia-gki-5.15
CL=$P/sources/gki/prebuilts/clang/host/linux-x86/clang-r487747c/bin
O=$P/sources/gki/out/cache/f875bc12/common
make -C $P/sources/gki/common O=$O ARCH=arm64 LLVM=1 CC=$CL/clang LD=$CL/ld.lld AR=$CL/llvm-ar NM=$CL/llvm-nm OBJCOPY=$CL/llvm-objcopy OBJDUMP=$CL/llvm-objdump STRIP=$CL/llvm-strip CLANG_TRIPLE=aarch64-linux-gnu- CROSS_COMPILE=aarch64-linux-gnu- M=$K CONFIG_MTK_PLATFORM=mt6785 CONFIG_MALI_MIDGARD=m modules -j8 > $D/kbase_logs/kbase_round14.log 2>&1
rc=$?
echo "ROUND14_RC=$rc"
grep -n "error:" $D/kbase_logs/kbase_round14.log | head -60
grep -n "ERROR: modpost\|WARNING: modpost" $D/kbase_logs/kbase_round14.log | head -60
tail -n 30 $D/kbase_logs/kbase_round14.log
ls -la $K/mali_kbase.ko 2>/dev/null