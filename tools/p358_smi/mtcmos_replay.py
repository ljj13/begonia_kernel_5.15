#!/usr/bin/env python3
"""Replay stock DIS transitions in RAM against the real 5.15 SMI admission check.

Input: WuXing90/begonia_kernel_dev 0d2ec0ae973ec500b559e282fcafb544d295ba5d
drivers/clk/mediatek/clk-mt6785-pg.c. No device, MMIO or kernel headers.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import mm_gate

ref = Path(sys.argv[1])
if subprocess.check_output(['git','hash-object','--no-filters',ref],text=True).strip() != '267f71b974fcdff5ca14895fdae7184e0b01b46d':
    raise SystemExit('unexpected vendor source')
pg = ref.read_text()
drivers = Path(__file__).resolve().parents[2]/'kernel/src/drivers'
smi = (drivers/'memory/mtk-smi.c').read_text()
dt = (drivers/'soc/mediatek/begonia_display_dt.c').read_text()
if (r'common_extra[] = "apb\0smi\0gals0\0gals1"' not in dt or
        'clocks[1] = clocks[3] = cpu_to_be32(MMSYS_SMI_COMMON);' not in dt):
    raise SystemExit('COMMON clock aliases changed')
gate = ('#define writes gate_writes\n' + mm_gate.PRE +
        mm_gate.extract((drivers/'clk/mediatek/clk-mt6785.c').read_text(), False) +
        '\n#undef writes\n')
start = smi.index('static int mt6785_mm_ready(')
check = smi[start:smi.index('\n}',start)+2]
def extract(prefix):
    pos = smi.index(prefix)
    return smi[pos:smi.index('\n}',pos)+2]

resume = '\n'.join(extract(prefix) for prefix in (
    'static int mt6785_smi_live(',
    'static int mt6785_common_clamp(',
    'static int mtk_smi_clk_enable(', 'static void mtk_smi_clk_disable(',
    'static int __maybe_unused mtk_smi_common_resume(',
    'static int __maybe_unused mtk_smi_common_suspend('))
plat = extract('static const struct mtk_smi_common_plat mtk_smi_common_mt6785 =')+';'
clamp_offset, = re.findall(r'^#define\s+SMI_COMMON_SMI_CLAMP\s+SMI_COMMON_REG\((0x[\da-fA-F]+)\)',pg,re.M)
macros = '\n'.join(line for line in pg.replace('\\\n','').splitlines() if re.match(
    r'^#define (DIS_PROT_STEP\w+|DIS_SRAM_\w+|DIS_PWR_STA_MASK|PWR_(RST_B|ISO|ON|ON_2ND|CLK_DIS))\s',line))
sequence = pg[pg.index('void enable_mm_clk(void)'):pg.index('int spm_mtcmos_ctrl_mfg0(int state)')]
registers = sorted(set(re.findall(r'(?:spm_read|spm_write|clk_writel)\((\w+)',sequence)))
requests = ['INFRA_TOPAXI_PROTECTEN','INFRA_TOPAXI_PROTECTEN_1','INFRA_TOPAXI_PROTECTEN_MM']
for key in requests:
    assert 'clk_readl('+key+')' in pg
    if key not in registers:
        registers.append(key)
# Derive offsets independently from the stock header definitions. SI0_CTL_SET
# is the simulated latch; a read is allowed only at SI0_CTL, not its SET alias.
read_map = []
for key in ('PWR_STATUS','PWR_STATUS_2ND','DIS_PWR_CON','INFRA_TOPAXI_PROTECTEN_STA1',
            'INFRA_TOPAXI_PROTECTEN_STA1_1','INFRA_TOPAXI_PROTECTEN_MM_STA1',
            'INFRA_TOPAXI_SI0_CTL','INFRA_TOPAXI_SI2_CTL',*requests):
    (block,offset), = re.findall(r'^#define\s+'+key+r'\s+(SPM|INFRACFG)_REG\((0x[\da-fA-F]+)\)',pg,re.M)
    base = 'spm_base' if block=='SPM' else 'infra_base'
    latch = key+'_SET' if key.endswith('SI0_CTL') else key
    read_map.append(f'    if (addr=={base}+{offset}) return reg[{latch}];')
write_map = []
for key in ('INFRA_TOPAXI_SI0_STA','INFRA_TOPAXI_SI2_STA'):
    offset, = re.findall(r'^#define\s+'+key+r'\s+INFRA_REG\((0x[\da-fA-F]+)\)',pg,re.M)
    read_map.append(f'    if (addr==status_base+{offset}) return spm_read({key});')
for key in ('DIS_PWR_CON','INFRA_TOPAXI_PROTECTEN_CLR','INFRA_TOPAXI_PROTECTEN_1_CLR',
            'INFRA_TOPAXI_SI2_CTL','INFRA_TOPAXI_SI0_CTL_SET',
            'SMI_COMMON_SMI_CLAMP_CLR','INFRA_TOPAXI_PROTECTEN_MM_CLR'):
    (block,offset), = re.findall(r'^#define\s+'+key+r'\s+(SPM|INFRACFG|SMI_COMMON)_REG\((0x[\da-fA-F]+)\)',pg,re.M)
    base = {'SPM':'spm_base','INFRACFG':'infra_base','SMI_COMMON':'common_base'}[block]
    write_map.append(f'    if (addr=={base}+{offset}) id={key};')
pre = r'''
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <assert.h>
#include <stdlib.h>
#include <stdbool.h>
typedef uint32_t u32;
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
#define __iomem
#define DBG_ID_DIS 1
#define STA_POWER_DOWN 0
#define INCREASE_STEPS (++DBG_STEP)
static int DBG_ID, DBG_STA, DBG_STEP;
#include <setjmp.h>
#include <string.h>
static void ram_console_update(void);
#define __maybe_unused
#define MTK_SMI_GEN2 2
#define SMI_BUS_SEL 0x220
#define dev_err(...) ((void)0)
#define dev_get_drvdata(d) ((d)->data)
struct mtk_smi_common_plat {unsigned gen,bus_sel; bool has_gals;};
''' + plat + r'''
struct device {struct mtk_smi *data;};
struct mtk_smi {
    void *mm_spm,*mm_infra,*base;
    const struct mtk_smi_common_plat *plat;
    int clk_dis,clk_apb,clk_smi,clk_gals0,clk_gals1;
};
static unsigned char spm_base[4096],infra_base[4096],common_base[4096];
static struct mtk_smi dev={spm_base,infra_base,common_base,&mtk_smi_common_mt6785,1,2,3,4,5};
static struct device supplier={&dev};
#define CONFIG_BEGONIA_DISPLAY_DT_NATIVE 1
static int held, fail, clamp_reads, drop_way, refs, inherited;
static int __clk_is_enabled(int n) {
    assert(held==5 && !drop_way && n>=2 && n<=5);
    cg0.bit=n<=3?0:n-1;
    return gate_is_enabled(&cg0.hw);
}
static int clk_prepare_enable(int n) {
    assert(n==held+1);
    if(n==fail) return -EIO;
    /* APB and SMI vote separately on a single clk_core. */
    if(n==2 || n==3) {
        cg0.bit=0;
        if(!refs) {
            int rc=gate_enable(&cg0.hw);
            if(rc) return rc;
        }
        refs++;
    } else if(n>=4 && !inherited) {
        cg0.bit=n-1;
        int rc=gate_enable(&cg0.hw);
        if(rc) return rc;
    }
    held++;
    return 0;
}
static void clk_disable_unprepare(int n) {
    assert(held==n);
    if(n==2 || n==3) {
        cg0.bit=0;
        assert(refs>0);
        if(!--refs) gate_disable(&cg0.hw);
    } else if(n>=4 && !inherited) {
        cg0.bit=n-1;
        gate_disable(&cg0.hw);
    }
    held--;
}
#define writel(v,p) abort() /* no BUS_SEL writes on this board */
static u32 readl(void *addr);
'''
model = r'''
static u32 reg[REG_COUNT];
static int writes, stale_clamp;
static int lost;
static unsigned char status_base[4096], top_base[4096];
static u32 top_cfg;
static u32 trace[13];
static int trace_id[13];
static int path_checks,path_fail;
/* Faults affect the vendor poller's observation only, not the independent
 * register model. The four-iteration stop is a host guard, not a SoC delay. */
static const struct ack {int write, id; u32 mask;} waits[] = {
    {1,INFRA_TOPAXI_PROTECTEN_MM_STA1,DIS_PROT_STEP1_0_ACK_MASK},
    {2,SMI_COMMON_SMI_CLAMP,DIS_PROT_STEP2_0_ACK_MASK},
    {3,INFRA_TOPAXI_PROTECTEN_STA1_1,DIS_PROT_STEP3_0_ACK_MASK},
    {4,INFRA_TOPAXI_PROTECTEN_STA1,DIS_PROT_STEP4_0_ACK_MASK},
    {5,INFRA_TOPAXI_SI0_STA,BIT(24)}, {6,INFRA_TOPAXI_SI2_STA,BIT(14)},
    {7,INFRA_TOPAXI_PROTECTEN_STA1,DIS_PROT_STEP5_0_ACK_MASK},
    {8,DIS_PWR_CON,DIS_SRAM_PDN_ACK},
    {13,PWR_STATUS,DIS_PWR_STA_MASK}, {13,PWR_STATUS_2ND,DIS_PWR_STA_MASK},
    {15,PWR_STATUS,DIS_PWR_STA_MASK}, {15,PWR_STATUS_2ND,DIS_PWR_STA_MASK},
    {19,DIS_PWR_CON,DIS_SRAM_PDN_ACK},
    {21,INFRA_TOPAXI_SI2_STA,BIT(14)}, {22,INFRA_TOPAXI_SI0_STA,BIT(24)}
};
static const struct ack *blocked;
static int spins, delayed;
static jmp_buf stop;
static u32 spm_read(int id) {
    if(blocked && writes==blocked->write && id==blocked->id && (!delayed || !spins))
        return reg[id]^blocked->mask;
    return reg[id];
}
static void ram_console_update(void) {
    assert(blocked && writes==blocked->write);
    if(++spins==4) longjmp(stop,1);
}
static u32 readl(void *addr) {
    if(addr==top_base+0x20) return top_cfg;
    if (addr==common_base+''' + clamp_offset + r''') {
        if(path_checks) {
            assert(path_checks!=path_fail && writes>=24 && writes<=26);
            return reg[SMI_COMMON_SMI_CLAMP];
        }
        assert(held==5 && refs==2 && !drop_way && !fail && !fault);
        assert(gate_is_enabled(&cg0.hw));
        clamp_reads++;
        return reg[SMI_COMMON_SMI_CLAMP];
    }
    if (drop_way && held==5 && addr==infra_base+0x234) return 0;
''' + '\n'.join(read_map) + r'''
    abort();
}
static void spm_write(int id,u32 v) {
    if (writes>=13 && writes<26 && !lost) {
        trace_id[writes-13]=id;
        trace[writes-13]=v;
    }
    ++writes;
    switch(id) {
#define PAIR(name,sta) case name##_SET: reg[name]|=v; reg[sta]|=v; break; case name##_CLR: reg[name]&=~v; reg[sta]&=~v; break
    PAIR(INFRA_TOPAXI_PROTECTEN_MM,INFRA_TOPAXI_PROTECTEN_MM_STA1);
    PAIR(INFRA_TOPAXI_PROTECTEN_1,INFRA_TOPAXI_PROTECTEN_STA1_1);
    PAIR(INFRA_TOPAXI_PROTECTEN,INFRA_TOPAXI_PROTECTEN_STA1);
    case INFRA_TOPAXI_SI0_CTL_SET: reg[id]|=v; break;
    case INFRA_TOPAXI_SI0_CTL_CLR: reg[INFRA_TOPAXI_SI0_CTL_SET]&=~v; break;
    case SMI_COMMON_SMI_CLAMP_SET: reg[SMI_COMMON_SMI_CLAMP]|=v; break;
    case SMI_COMMON_SMI_CLAMP_CLR: if(!stale_clamp) reg[SMI_COMMON_SMI_CLAMP]&=~v; break;
    case INFRA_TOPAXI_SI2_CTL: reg[id]=v; break;
    case DIS_PWR_CON:
        reg[id]=(v&~DIS_SRAM_PDN_ACK)|((v&DIS_SRAM_PDN)?DIS_SRAM_PDN_ACK:0);
        reg[PWR_STATUS]=(v&PWR_ON)?DIS_PWR_STA_MASK:0;
        reg[PWR_STATUS_2ND]=(v&PWR_ON_2ND)?DIS_PWR_STA_MASK:0;
        break;
    default: abort();
    }
    reg[INFRA_TOPAXI_SI0_STA]=BIT(24); reg[INFRA_TOPAXI_SI2_STA]=BIT(14);
    int rc=mt6785_mm_ready(&dev);
    if (id==INFRA_TOPAXI_PROTECTEN_MM_CLR) assert(rc==0);
    else assert(rc==-EBUSY || rc==-EHOSTDOWN);
}
static void clk_writel(int id,u32 value) {
    assert(id==MM_CG_CLR0 && value==0x3ff && mt6785_mm_ready(&dev)==0);
    reg[id]=value;
}
'''
native = re.sub(r'^#include .*$', '', (drivers/'soc/mediatek/mt6785-dis-power.h').read_text(), flags=re.M)
bridge = r'''
static void native_write(u32 v, void *addr) {
    int id=-1;
''' + '\n'.join(write_map) + r'''
    assert(id>=0 && writes>=13 && writes<26);
    assert(trace_id[writes-13]==id && trace[writes-13]==v);
    if (++writes==lost) return;
    --writes;
    spm_write(id,v);
}
#undef writel
#define writel native_write
#define readl_poll_timeout(a,v,cond,d,t) ({ int rc_poll=-ETIMEDOUT; \
    for(int k=0;k<4;k++) {v=readl(a); if(cond){rc_poll=0; break;}} rc_poll; })
'''
controller = (drivers/'soc/mediatek/mt6785-dis-controller.c').read_text()
owner = (drivers/'soc/mediatek/mt6785-dis-controller.h').read_text()
shim = r'''
struct clk {int votes, refs;};
static struct clk mux;
static int deny, published;
struct of_phandle_args {void *np; int args_count; u32 args[1];};
#define TOP_MUX_MM 2
#define DEFINE_MUTEX(x) int x
#define lockdep_assert_held(x) ((void)(x))
#define IS_ERR(x) (!(x))
#define PTR_ERR(x) (-ENODEV)
#define GENPD_FLAG_ALWAYS_ON 1
struct generic_pm_domain {const char *name; int flags;};
static struct clk *of_clk_get_from_provider(struct of_phandle_args *args) {
    assert(args->args_count==1 && args->args[0]==2 && !mux.refs);
    mux.refs++; return &mux;
}
#define clk_prepare_enable mux_enable
#define clk_disable_unprepare mux_disable
static int clk_prepare_enable(struct clk *m) {m->votes++; return 0;}
static void clk_disable_unprepare(struct clk *m) {m->votes--;}
static void clk_put(struct clk *m) {m->refs--;}
#define __clk_is_enabled(m) ((m)->votes)
#define clk_get_rate(m) (26000000)
static int pm_genpd_init(struct generic_pm_domain *d,void *gov,bool off) {
    assert(!off && d->flags==GENPD_FLAG_ALWAYS_ON && writes==26 && !mt6785_mm_ready(&dev));
    return 0;
}
static int of_genpd_add_provider_simple(void *np,struct generic_pm_domain *d) {
    if(deny==2) return -EEXIST;
    published++; return 0;
}
static int claim(const struct mt6785_dis_owner *o) {
    assert(mux.votes==1 && writes==13);
    return deny==1 ? -EBUSY : 0;
}
''' + controller[controller.index('static DEFINE_MUTEX'):controller.index('int mt6785_dis_register(')] + r'''
#undef __clk_is_enabled
#undef clk_prepare_enable
#undef clk_disable_unprepare
'''
main = r'''
static int mock_path(struct mt6785_dis_common *path) {
    assert(path->base==common_base);
    return ++path_checks==path_fail ? -EACCES : 0;
}
static void init_dis(void) {
    memset(reg,0,sizeof(reg));
    writes=spins=0;
    reg[DIS_PWR_CON]=PWR_ON|PWR_ON_2ND|PWR_RST_B;
    reg[PWR_STATUS]=reg[PWR_STATUS_2ND]=DIS_PWR_STA_MASK;
    reg[INFRA_TOPAXI_SI0_CTL_SET]=BIT(6); reg[INFRA_TOPAXI_SI2_CTL]=BIT(5);
}
static void run_ack(void) {
    init_dis();
    if(!setjmp(stop)) {
        assert(!spm_mtcmos_ctrl_dis(0));
        assert(!spm_mtcmos_ctrl_dis(1));
        assert(delayed && spins==1 && writes==26 && reg[MM_CG_CLR0]==0x3ff);
    } else {
        assert(!delayed && spins==4 && writes==blocked->write && !reg[MM_CG_CLR0]);
    }
}
int main(void) {
    cg0=(struct mtk_clk_gate){.regmap=1,.sta_ofs=0x100,.bit=0};
    for(blocked=waits;blocked<waits+sizeof(waits)/sizeof(*waits);blocked++)
        for(delayed=0;delayed<=1;delayed++) run_ack();
    printf("DIS poll observations: %zu delayed + stuck, 13 wait sites\n",sizeof(waits)/sizeof(*waits));
    blocked=NULL;
    init_dis();
    assert(mt6785_dis_wake_isolated(spm_base,infra_base)==-EBUSY && !writes);
    assert(!spm_mtcmos_ctrl_dis(0));
    assert(!spm_mtcmos_ctrl_dis(1));
    for(lost=13;lost<=19;lost++) {
        init_dis();
        assert(!spm_mtcmos_ctrl_dis(0));
        int result=mt6785_dis_wake_isolated(spm_base,infra_base);
        assert(lost==13 ? (!result && writes==19) : (result<0 && writes==lost));
        assert(mt6785_dis_isolated(infra_base) && !reg[MM_CG_CLR0]);
        assert(reg[SMI_COMMON_SMI_CLAMP]==DIS_PROT_STEP2_0_MASK);
    }
    printf("native DIS: six vendor writes matched, six lost writes stopped behind barriers\n");
    for(int scenario=19;scenario<=26;scenario++) {
        lost=scenario==19 ? -1 : scenario;
        init_dis();
        assert(!spm_mtcmos_ctrl_dis(0));
        assert(!mt6785_dis_wake_isolated(spm_base,infra_base));
        assert(mt6785_dis_open_ways(spm_base,infra_base,infra_base)==-EINVAL && writes==19);
        if(lost>=25) blocked=&waits[lost-12];
        delayed=0;
        int result=mt6785_dis_open_ways(spm_base,infra_base,status_base);
        if(lost==-1) assert(!result && writes==24);
        else if(blocked) assert(result==-ETIMEDOUT && writes==blocked->write);
        else assert(result<0 && writes==lost);
        blocked=NULL;
        assert(reg[SMI_COMMON_SMI_CLAMP]==DIS_PROT_STEP2_0_MASK && !reg[MM_CG_CLR0]);
        assert(reg[INFRA_TOPAXI_PROTECTEN_MM]==DIS_PROT_STEP1_0_MASK);
        assert(mt6785_mm_ready(&dev)==-EBUSY);
    }
    printf("native WAY: five vendor writes matched, five lost writes and two stuck ACKs stopped before CLAMP\n");
    for(int scenario=0;scenario<=7;scenario++) {
        struct mt6785_dis_common path={common_base,mock_path};
        init_dis();
        lost=scenario==4 ? 25 : scenario==5 ? 26 : -1;
        path_checks=0; path_fail=scenario;
        stale_clamp=scenario==6;
        assert(!spm_mtcmos_ctrl_dis(0));
        assert(!mt6785_dis_wake_isolated(spm_base,infra_base));
        assert(!mt6785_dis_open_ways(spm_base,infra_base,status_base));
        if(scenario==7) path.check_path=NULL;
        reg[SMI_COMMON_SMI_CLAMP]|=BIT(5);
        reg[INFRA_TOPAXI_PROTECTEN_MM]|=BIT(2);
        int rc=mt6785_dis_release_mm(spm_base,infra_base,&path);
        if(!scenario) assert(!rc && writes==26 && !mt6785_mm_ready(&dev));
        else if(scenario<=3) assert(rc==-EACCES && writes==23+scenario);
        else if(scenario==7) assert(rc==-EINVAL && writes==24 && !path_checks);
        else assert(rc==-ETIMEDOUT && writes==(scenario==5 ? 26 : 25));
        assert(reg[SMI_COMMON_SMI_CLAMP]&BIT(5));
        assert(reg[INFRA_TOPAXI_PROTECTEN_MM]&BIT(2));
        assert(!reg[MM_CG_CLR0]);
    }
    path_checks=stale_clamp=0;
    for(lost=14;lost<=27;lost++) {
        struct mt6785_dis_transition tx={0};
        struct mt6785_dis_common path={common_base,mock_path};
        init_dis();
        path_checks=path_fail=0;
        assert(!spm_mtcmos_ctrl_dis(0));
        assert(mt6785_dis_cold_start(&tx,spm_base,infra_base,status_base,NULL)==-EINVAL);
        assert(!tx.phase && writes==13);
        int rc=mt6785_dis_cold_start(&tx,spm_base,infra_base,status_base,&path);
        assert(tx.error==rc && (lost==27 ? !rc : rc<0));
        assert(tx.phase==(lost<=19 ? MT6785_DIS_WAKING : lost<=24 ? MT6785_DIS_OPENING :
                          lost<=26 ? MT6785_DIS_RELEASING : MT6785_DIS_DONE));
        assert(mt6785_dis_cold_start(&tx,spm_base,infra_base,status_base,&path)==-EALREADY);
        assert(tx.error==rc && writes==(lost==27 ? 26 : lost));
    }
    path_checks=0;
    printf("native CLAMP/MM: 13 vendor writes matched; path denial, lost CLR and stale CLAMP stopped\n");
    for(int scenario=0;scenario<6;scenario++) {
        struct mt6785_dis_common path={common_base,mock_path};
        struct mt6785_dis_owner o={.top=top_base,.cfg=infra_base,.spm=spm_base,
            .status=status_base,.common=&path,.claim=claim};
        init_dis();
        dis_mm=NULL; dis_error=published=path_checks=0;
        mux=(struct clk){0}; dis_tx=(struct mt6785_dis_transition){0};
        assert(dis_start(&o)==-EBUSY && !mux.refs && !writes);
        assert(!spm_mtcmos_ctrl_dis(0));
        top_cfg=scenario==0 ? BIT(15) : scenario==1 ? 6<<8 : 0;
        deny=scenario==2 ? 1 : scenario==4 ? 2 : 0;
        lost=scenario==3 ? 21 : -1;
        int rc=dis_start(&o);
        if(scenario<3) assert(rc<0 && !mux.refs && !mux.votes && !dis_mm && writes==13);
        else {
            assert(scenario==5 ? !rc : rc<0);
            assert(dis_start(&o)==(rc ? rc : -EALREADY));
            assert(dis_mm==&mux && mux.refs==1 && mux.votes==1 && writes==(scenario==3 ? 21 : 26));
        }
        assert(published==(scenario==5));
    }
    path_checks=0;
    printf("controller: preclaim unwind, postclaim pin, genpd publication and reentry verified\n");
    init_dis();
    /* Protection requested, but ACK has not caught up. */
    const int req[]={INFRA_TOPAXI_PROTECTEN,INFRA_TOPAXI_PROTECTEN_1,INFRA_TOPAXI_PROTECTEN_MM};
    const u32 masks[]={DIS_PROT_STEP4_0_MASK|DIS_PROT_STEP5_0_MASK,DIS_PROT_STEP3_0_MASK,DIS_PROT_STEP1_0_MASK};
    for(int i=0;i<3;i++) {
        reg[req[i]]=masks[i];
        assert(mt6785_mm_ready(&dev)==-EBUSY);
        assert(mtk_smi_common_resume(&supplier)==-EBUSY && !held && !clamp_reads && !gate_writes);
        reg[req[i]]=~masks[i];
        assert(mt6785_mm_ready(&dev)==0);
        reg[req[i]]=0;
    }
    for(stale_clamp=0;stale_clamp<=1;stale_clamp++) {
        writes=0;
        assert(mt6785_mm_ready(&dev)==0);
        assert(!spm_mtcmos_ctrl_dis(0) && mt6785_mm_ready(&dev)==-EHOSTDOWN);
        assert(writes==13 && reg[SMI_COMMON_SMI_CLAMP]==DIS_PROT_STEP2_0_MASK);
        clamp_reads=0;
        assert(mtk_smi_common_resume(&supplier)==-EHOSTDOWN && !held && !clamp_reads);
        reg[MM_CG_CLR0]=0;
        assert(!spm_mtcmos_ctrl_dis(1) && mt6785_mm_ready(&dev)==0);
        assert(writes==26 && reg[MM_CG_CLR0]==0x3ff);
        assert(!!reg[SMI_COMMON_SMI_CLAMP]==stale_clamp);
        for(fail=1;fail<=5;fail++)
            assert(mtk_smi_common_resume(&supplier)==-EIO && !held && !clamp_reads);
        fail=0;
        for(fault=1;fault<=3;fault++) {
            gate_writes=reads=0;value=UINT32_MAX;
            assert(mtk_smi_common_resume(&supplier)==(fault==3?-EREMOTEIO:-EIO));
            assert(!refs && !held && !clamp_reads && gate_writes==1 && reads==(fault!=1));
        }
        fault=0;drop_way=1;
        assert(mtk_smi_common_resume(&supplier)==-EBUSY && !held && !clamp_reads);
        drop_way=0;gate_writes=0;
        /* External clients already hold COMMON and both GALS clocks. */
        inherited=refs=1;
        for(int i=0;i<3;i++) {
            value=BIT(i?i+2:0);
            assert(mtk_smi_common_resume(&supplier)==-EIO);
            assert(refs==1 && !held && !gate_writes && !clamp_reads);
        }
        fault=3;value=0;
        assert(mtk_smi_common_resume(&supplier)==-EIO);
        assert(refs==1 && !held && !gate_writes && !clamp_reads);
        inherited=refs=fault=0;value=UINT32_MAX;
        int rc=mtk_smi_common_resume(&supplier);
        assert(clamp_reads==1 && rc==(stale_clamp ? -EBUSY : 0));
        if(!rc) assert(held==5 && !mtk_smi_common_suspend(&supplier));
        assert(!held && !refs && gate_writes==3 && value==~(BIT(0)|BIT(3)|BIT(4)));
        printf("26 transition points: clamp=0x%x ready=0 COMMON=%d votes=%d\n",
               reg[SMI_COMMON_SMI_CLAMP],rc,held);
    }
}
'''
code = '\n'.join((gate,pre,macros,'enum {'+','.join(registers)+',REG_COUNT};',check,
                  model,sequence,resume,bridge,native,owner,shim,main))
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'dis'
    subprocess.run(['cc','-std=gnu11','-Wall','-Werror','-fsanitize=undefined','-fno-sanitize-recover=all',
                    '-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],timeout=4,check=True)
