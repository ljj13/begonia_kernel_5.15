# SPDX-License-Identifier: GPL-2.0-only
"""Exercise real CSOT teardown paths using a faulting DCS transport."""
import subprocess, tempfile
from pathlib import Path
src=(Path(__file__).resolve().parents[2]/'kernel/src/drivers/gpu/drm/panel/panel-csot-nt36672a.c').read_text()
code=src[src.index('static int csot_disable('):src.index('static int csot_get_modes(')]
pre='''
#include <stdbool.h>
#include <assert.h>
#include <errno.h>
#define IS_ENABLED(x) 1
#define ARRAY_SIZE(x) 1
struct drm_panel { int id; };
struct csot_nt36672a { bool prepared; int bias_bl; } ctx0;
#define dev_err(...) ((void)0)
static int backlight_set_blank_checked(int unused, bool blank){assert(blank);return 0;}
static int invalidated, calls, error, csot_suspend_cmds;
static struct csot_nt36672a *panel_to_csot(struct drm_panel *p){assert(p->id==3);return &ctx0;}
static void csot_invalidate(struct csot_nt36672a *p){assert(p==&ctx0 && p->prepared);invalidated++;}
static int csot_send_cmds(struct csot_nt36672a *p,int c,int n){assert(p==&ctx0 && !c && n==1 && invalidated==1);calls++;return error;}
static void msleep(int n){assert(n==10);}
'''
post='''
int main(void){struct drm_panel p={3};
for(int i=0;i<8;i++){
 invalidated=calls=0;error=(i&1)?-EIO:0;ctx0.prepared=!!(i&2);
 int expected=ctx0.prepared?error:0;
 if(i&4){assert(csot_disable(&p)==expected);expected=0;}
 assert(csot_unprepare(&p)==expected);assert(!ctx0.prepared);
 assert(!csot_unprepare(&p));assert(!csot_disable(&p));
 assert(calls==!!(i&2) && calls==invalidated);
}}
'''
with tempfile.TemporaryDirectory() as d:
    out=Path(d)/'test'
    subprocess.run(['cc','-x','c','-std=c11','-Wall','-Werror','-o',out,'-'],input=(pre+code+post).encode(),check=True)
    subprocess.run([out],check=True)
print('PASS CSOT 8 teardown combinations including skipped disable and DCS failure')
