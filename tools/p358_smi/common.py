#!/usr/bin/env python3
"""Exercise the actual COMMON resume function without hardware."""
from pathlib import Path
import subprocess, tempfile, sys
root = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src'
s = (root/'drivers/memory/mtk-smi.c').read_text()
start = s.index('static int mt6785_common_clamp(')
body = s[start:s.index('\n}',start)+2]+'\n'
body += s[s.index('static int __maybe_unused mtk_smi_common_resume('):s.index('static int __maybe_unused mtk_smi_common_suspend(')]
fixture = r'''
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#define __maybe_unused
#define BIT(n) (1u<<(n))
#define GENMASK(h,l) ((BIT((h)+1)-1)&~(BIT(l)-1))
#define MTK_SMI_GEN2 2
#define SMI_BUS_SEL 0x220
#define dev_err(...) ((void)0)
typedef unsigned u32;
struct device { struct mtk_smi *data; };
struct plat {unsigned gen,bus_sel;};
struct mtk_smi {struct plat *plat; char *base,*mm_infra;};
#define dev_get_drvdata(d) ((d)->data)
static char base[4096];
static int on,reads,writes,fail;
static unsigned clamp;
static int mtk_smi_clk_enable(struct mtk_smi *m){assert(m && !on);if(fail)return -EIO;on=1;return 0;}
static void mtk_smi_clk_disable(struct mtk_smi *m){assert(m && on);on=0;}
static u32 readl(char *p){assert(on && !writes && p==base+0x3c0);reads++;return clamp;}
static void writel(unsigned v,char *p){assert(on && p==base+SMI_BUS_SEL && v==7);writes++;}
'''
main = r'''
int main(void){
 struct plat p={2,7};struct mtk_smi m={&p,base,base};struct device d={&m};
 for(int native=0;native<=1;native++)for(fail=0;fail<=1;fail++)for(clamp=0;clamp<256;clamp++){
  m.mm_infra=native?base:NULL;reads=writes=0;
  int ret=mtk_smi_common_resume(&d);
  assert(reads==(native&&!fail));
  if(fail)assert(ret==-EIO && !on && !writes);
  else if(native && (clamp&0xdf))assert(ret==-EBUSY && !on && !writes);
  else {assert(!ret && on && writes==1);mtk_smi_clk_disable(&m);}
 }
 puts("PASS COMMON clock failure, all clamp masks, legacy and BUS_SEL ordering");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'common'
    subprocess.run(['cc','-Wall','-Wextra','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=fixture+body+main,text=True,check=True)
    subprocess.run([exe],check=True)
