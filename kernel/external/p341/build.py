#!/usr/bin/env python3
"""Compile a clean p337-patched lab copy, never the frozen module directory."""
import pathlib,sys,subprocess,shlex,shutil
P=pathlib.Path
lab=P(__file__).resolve().parent
prepare_only = sys.argv[1:2] == ['--prepare-only']
original,out,dest=map(lambda a:P(a).resolve(),sys.argv[2:] if prepare_only else sys.argv[1:])
assert not dest.exists() and not dest.is_relative_to(original)
shutil.copytree(original,dest,symlinks=True)
subprocess.run(['git','apply',str(lab.parent/'p337/midgard.patch')],cwd=dest,check=True)
plat='platform/mtk_platform_common/'
f=dest/(plat+'mtk_vendor_stubs_5_15.c');s=f.read_text()
s=s[:s.index('/* ---- MFG power control')]+'#include <linux/pm_qos.h>\n#include <bkg_provider.inc>\n\n'+s[s.index('/* Vendor ABI: void.'):]
s='/* SPDX-License-Identifier: GPL-2.0-only */\n/* Lab PM backend; legacy Kbase probe remains closed. */\n'+s[s.index('#include'):]
f.write_text(s)
f=dest/'platform/mt6785/mali_kbase_config_mt6785.c';s=f.read_text().replace('static void __mtk_check_MFG_bus_idle(void)','''#include <linux/iopoll.h>
static int __mtk_check_MFG_bus_idle(void)''')
s=s[:s.index('\tdo {\n\t\tval = readl(g_MFG_base + 0x178)')]+'''\treturn readl_poll_timeout(g_MFG_base + 0x178, val, val & 4, 10, 20000);\n'''+s[s.index('\n}',s.index('while ((val & 0x4)')):]
s=s.replace('\tmt_gpufreq_power_control_enable(true, true, true);','''\tif (!g_MFG_base || mtk_gpu_power_control_apply(true, true, true, true)) {
\t\tpr_err_ratelimited("MFG: failed power request, skipping MMIO\\n");
\t\treturn -EIO;
\t}''')
def once(before,after):
 global s
 if s.count(before)!=1:raise ValueError('unexpected platform source: '+before)
 s=s.replace(before,after)
once('static int pm_callback_power_on_nolock(struct kbase_device *kbdev)\n{', '''static int mfg_shutdown_error;
static int pm_callback_power_on_nolock(struct kbase_device *kbdev)
{
\tif (mfg_shutdown_error)
\t\treturn mfg_shutdown_error;''')
once('static void pm_callback_power_off_nolock(struct kbase_device *kbdev)\n{', '''extern int begonia_mfg_idle_transition(bool begin, int idle_rc);
static int pm_callback_power_off_nolock(struct kbase_device *kbdev)
{
\tint rc;''')
i=s.index('static int pm_callback_power_off_nolock(');j=s.index('static int pm_callback_power_on(',i)
off=s[i:j].replace('return ;','return 0;').replace('return;','return 0;')
s=s[:i]+off+s[j:]
once('\tmali_pr_debug("@%s: power off ...\\n", __func__);','''\tif (!g_MFG_base)
\t\treturn -ENODEV;
\trc = begonia_mfg_idle_transition(true, 0);
\tif (rc)
\t\treturn rc;''')
once('\t__mtk_check_MFG_bus_idle();','\trc = __mtk_check_MFG_bus_idle();')
once('\tmt_gpufreq_power_control_disable(true, true, true);','''\trc = begonia_mfg_idle_transition(false, rc);
\tif (rc) {
\t\tmfg_shutdown_error = rc;
\t\tpr_err_ratelimited("MFG: shutdown quarantined: %d\\n", rc);
\t\treturn rc;
\t}''')
j=s.index('static int pm_callback_power_on(',i);k=s.rindex('\n}',i,j)
s=s[:k]+'\n\treturn 0;'+s[k:]
once('\t\tpm_callback_power_off_nolock(kbdev);','''\t\tif (pm_callback_power_off_nolock(kbdev)) {
\t\t\tmutex_unlock(&g_mfg_lock);
\t\t\treturn;
\t\t}''')
once('static void pm_callback_power_suspend(struct kbase_device *kbdev)\n{\n\tmutex_lock(&g_mfg_lock);', '''static void pm_callback_power_suspend(struct kbase_device *kbdev)
{
\tmutex_lock(&g_mfg_lock);
\tif (mfg_shutdown_error) {
\t\tmutex_unlock(&g_mfg_lock);
\t\treturn;
\t}''')
f.write_text(s)
if prepare_only:
 # No old Kbuild state is consumed by the full external build.
 for p in dest.rglob('*'):
  if p.is_file() and (p.name.endswith(('.cmd','.o','.o.d','.ko','.mod','.mod.c')) or
                      p.name in ('Module.symvers','modules.order')):
   p.unlink()
 sys.exit(0)
objects=[]
for stem in ['mali_kbase_core_linux',plat+'mtk_vendor_stubs_5_15',plat+'mtk_platform_common','platform/mt6785/mali_kbase_config_mt6785']:
 p=dest/(stem+'.o'); cmd=p.with_name('.'+p.name+'.cmd').read_text().splitlines()[0].split(' := ',1)[1]
 assert str(original) in cmd
 args=shlex.split(cmd.replace(str(original),str(dest)))
 assert args[args.index('-o')+1]==str(p)
 if not objects:
  clang=args[0]
 assert P(clang).is_absolute() and 'clang-r487747c' in clang
 args[0]=clang
 args.append('-I'+str(lab))
 subprocess.run(args,cwd=out,check=True);objects.append(str(p))
subprocess.run([str(P(args[0]).with_name('ld.lld')),'-r','-o',str(dest/'c341-linked.o'),*objects],check=True)
