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

ref = Path(sys.argv[1])
if subprocess.check_output(['git','hash-object','--no-filters',ref],text=True).strip() != '267f71b974fcdff5ca14895fdae7184e0b01b46d':
    raise SystemExit('unexpected vendor source')
pg = ref.read_text()
smi = (Path(__file__).resolve().parents[2]/'kernel/src/drivers/memory/mtk-smi.c').read_text()
start = smi.index('static int mt6785_mm_ready(')
check = smi[start:smi.index('\n}',start)+2]
macros = '\n'.join(line for line in pg.replace('\\\n','').splitlines() if re.match(
    r'^#define (DIS_PROT_STEP\w+|DIS_SRAM_\w+|DIS_PWR_STA_MASK|PWR_(RST_B|ISO|ON|ON_2ND|CLK_DIS))\s',line))
sequence = pg[pg.index('void enable_mm_clk(void)'):pg.index('int spm_mtcmos_ctrl_mfg0(int state)')]
registers = sorted(set(re.findall(r'(?:spm_read|spm_write|clk_writel)\((\w+)',sequence)))
# Derive offsets independently from the stock header definitions. SI0_CTL_SET
# is the simulated latch; a read is allowed only at SI0_CTL, not its SET alias.
read_map = []
for key in ('PWR_STATUS','PWR_STATUS_2ND','DIS_PWR_CON','INFRA_TOPAXI_PROTECTEN_STA1',
            'INFRA_TOPAXI_PROTECTEN_STA1_1','INFRA_TOPAXI_PROTECTEN_MM_STA1',
            'INFRA_TOPAXI_SI0_CTL','INFRA_TOPAXI_SI2_CTL'):
    (block,offset), = re.findall(r'^#define\s+'+key+r'\s+(SPM|INFRACFG)_REG\((0x[\da-fA-F]+)\)',pg,re.M)
    base = 'spm_base' if block=='SPM' else 'infra_base'
    latch = key+'_SET' if key.endswith('SI0_CTL') else key
    read_map.append(f'    if (addr=={base}+{offset}) return reg[{latch}];')
pre = r'''
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <assert.h>
#include <stdlib.h>
typedef uint32_t u32;
#define BIT(i) (1u<<(i))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
#define __iomem
#define DBG_ID_DIS 1
#define STA_POWER_DOWN 0
#define INCREASE_STEPS (++DBG_STEP)
static int DBG_ID, DBG_STA, DBG_STEP;
static void ram_console_update(void) { abort(); } /* ideal ACKs must never spin */
struct mtk_smi {void *mm_spm,*mm_infra;};
static unsigned char spm_base[4096],infra_base[4096];
static struct mtk_smi dev={spm_base,infra_base};
static u32 readl(void *addr);
'''
model = r'''
static u32 reg[REG_COUNT];
static int writes, stale_clamp;
#define spm_read(a) reg[a]
static u32 readl(void *addr) {
''' + '\n'.join(read_map) + r'''
    abort();
}
static void spm_write(int id,u32 v) {
    ++writes;
    switch(id) {
#define PAIR(name,sta) case name##_SET: reg[sta]|=v; break; case name##_CLR: reg[sta]&=~v; break
    PAIR(INFRA_TOPAXI_PROTECTEN_MM,INFRA_TOPAXI_PROTECTEN_MM_STA1);
    PAIR(INFRA_TOPAXI_PROTECTEN_1,INFRA_TOPAXI_PROTECTEN_STA1_1);
    PAIR(INFRA_TOPAXI_PROTECTEN,INFRA_TOPAXI_PROTECTEN_STA1);
    PAIR(INFRA_TOPAXI_SI0_CTL,INFRA_TOPAXI_SI0_CTL_SET);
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
main = r'''
int main(void) {
    reg[DIS_PWR_CON]=PWR_ON|PWR_ON_2ND|PWR_RST_B;
    reg[PWR_STATUS]=reg[PWR_STATUS_2ND]=DIS_PWR_STA_MASK;
    reg[INFRA_TOPAXI_SI0_CTL_SET]=BIT(6); reg[INFRA_TOPAXI_SI2_CTL]=BIT(5);
    for(stale_clamp=0;stale_clamp<=1;stale_clamp++) {
        writes=0;
        assert(mt6785_mm_ready(&dev)==0);
        assert(!spm_mtcmos_ctrl_dis(0) && mt6785_mm_ready(&dev)==-EHOSTDOWN);
        assert(writes==13 && reg[SMI_COMMON_SMI_CLAMP]==DIS_PROT_STEP2_0_MASK);
        reg[MM_CG_CLR0]=0;
        assert(!spm_mtcmos_ctrl_dis(1) && mt6785_mm_ready(&dev)==0);
        assert(writes==26 && reg[MM_CG_CLR0]==0x3ff);
        assert(!!reg[SMI_COMMON_SMI_CLAMP]==stale_clamp);
        printf("26 transition points: stale_clamp=%d clamp=0x%x ready=0; not proof of retention\n",
               stale_clamp,reg[SMI_COMMON_SMI_CLAMP]);
    }
}
'''
code = '\n'.join((pre,macros,'enum {'+','.join(registers)+',REG_COUNT};',check,model,sequence,main))
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'dis'
    subprocess.run(['cc','-std=gnu11','-Wall','-Werror','-fsanitize=undefined','-fno-sanitize-recover=all',
                    '-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],timeout=4,check=True)
