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
