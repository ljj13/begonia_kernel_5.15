// SPDX-License-Identifier: GPL-2.0
/*
 * gki_probe.c - device-independent GKI vendor-module smoke test.
 *
 * 目的（只有一个）：证明"一个未签名的外部 .ko 能在标准 GKI 5.15 内核上
 * 编译并通过 modpost / vermagic / modversions CRC / protected-exports
 * 四道闸门加载起来"。
 *
 * 它刻意与 MT6785 无关：不引用任何 mediatek 私有符号、不碰 DT、不注册
 * platform_driver、不要求早启动。所以它能加载 == GKI 外部模块通路是通的；
 * 它不能加载 == 先修工具链/符号面，别谈驱动适配。
 *
 * 反向命题同样重要：本模块编译+加载成功 **不等于** MT6785 任何驱动适配成功
 * （见 tools/example_module/README.md 的"边界"一节）。
 *
 * 用到的符号全部在 android14-5.15 的 KMI 里（已核对
 * sources/gki/common/android/abi_gki_aarch64.stg）：
 *   proc_create, proc_remove, single_open, single_release, seq_read,
 *   seq_lseek, seq_printf, seq_puts, ktime_get, init_uts_ns,
 *   jiffies_64, get_random_u32(GPL-only), _printk
 */

#include <linux/module.h>
#include <linux/kernel.h>
#include <linux/init.h>
#include <linux/proc_fs.h>
#include <linux/seq_file.h>
#include <linux/ktime.h>
#include <linux/jiffies.h>
#include <linux/utsname.h>
#include <linux/version.h>
#include <linux/random.h>

#define GKI_PROBE_PROCNAME	"gki_probe"

/* 模块参数：证明 module_param / /sys/module/<name>/parameters 通路正常。 */
static int gki_probe_magic = 0x6785;	/* 默认值只是致敬 MT6785，无功能含义 */
module_param_named(magic, gki_probe_magic, int, 0444);
MODULE_PARM_DESC(magic, "Echoed back by /proc/gki_probe; default 0x6785");

static unsigned long gki_probe_opens;
static u32 gki_probe_nonce;		/* 每次 insmod 不同，用于区分多次加载 */

static int gki_probe_show(struct seq_file *m, void *v)
{
	seq_puts(m, "gki_probe: loaded\n");
	seq_printf(m, "module     : %s\n", KBUILD_MODNAME);
	seq_printf(m, "uts_release: %s\n", init_uts_ns.name.release);
	seq_printf(m, "ver_code   : %u\n", LINUX_VERSION_CODE);
	seq_printf(m, "magic      : 0x%08x\n", gki_probe_magic);
	seq_printf(m, "nonce      : 0x%08x\n", gki_probe_nonce);
	seq_printf(m, "opens      : %lu\n", gki_probe_opens);
	seq_printf(m, "jiffies_64 : %llu\n", (unsigned long long)jiffies_64);
	seq_printf(m, "ktime_get  : %lld\n", (long long)ktime_get());
	return 0;
}

static int gki_probe_open(struct inode *inode, struct file *file)
{
	gki_probe_opens++;
	return single_open(file, gki_probe_show, NULL);
}

static const struct proc_ops gki_probe_proc_ops = {
	.proc_open	= gki_probe_open,
	.proc_read	= seq_read,
	.proc_lseek	= seq_lseek,
	.proc_release	= single_release,
};

static struct proc_dir_entry *gki_probe_entry;

static int __init gki_probe_init(void)
{
	gki_probe_nonce = get_random_u32();	/* EXPORT_SYMBOL_GPL：验证 GPL-only 通路 */

	gki_probe_entry = proc_create(GKI_PROBE_PROCNAME, 0444, NULL,
				      &gki_probe_proc_ops);
	if (!gki_probe_entry) {
		pr_err("gki_probe: proc_create(/proc/%s) failed\n",
		       GKI_PROBE_PROCNAME);
		return -ENOMEM;
	}

	pr_info("gki_probe: loaded, see /proc/%s (kernel %s)\n",
		GKI_PROBE_PROCNAME, init_uts_ns.name.release);
	return 0;
}

static void __exit gki_probe_exit(void)
{
	proc_remove(gki_probe_entry);
	gki_probe_entry = NULL;
	pr_info("gki_probe: unloaded\n");
}

module_init(gki_probe_init);
module_exit(gki_probe_exit);

MODULE_LICENSE("GPL");
MODULE_DESCRIPTION("Device-independent GKI 5.15 vendor-module smoke test");
MODULE_AUTHOR("begonia-gki-5.15 project");
MODULE_VERSION("1.0");
