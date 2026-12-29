# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
root = Path(sys.argv[1]) / 'drivers/gpu/drm'
s = (root / 'mediatek/mtk_dsi.c').read_text()
panel = (root / 'panel/panel-csot-nt36672a.c').read_text()
mode = panel[panel.index('.clock = 172623'):panel.index('.width_mm = 69')]
pre = r'''
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <string.h>
struct drm_display_mode { int clock, hdisplay, hsync_start, hsync_end, htotal, hskew, vdisplay, vsync_start, vsync_end, vtotal, vscan; unsigned flags; };
struct drm_display_info { int unused; };
struct mtk_dsi { int strict, transfer_lock; struct drm_display_mode vm; };
struct drm_bridge {struct mtk_dsi *d;};
enum drm_mode_status {MODE_OK, MODE_CLOCK_RANGE, MODE_BAD_HVALUE, MODE_BAD_VVALUE, MODE_BAD};
#define bridge_to_dsi(b) ((b)->d)
#define mtk_dsi_strict(dsi) ((dsi)->strict)
#define mutex_lock(m) assert(!(*(m))++)
#define mutex_unlock(m) assert(--(*(m))==0)
#define drm_display_mode_to_videomode(m,v) (*(v)=*(m))
'''
code = pre + s[s.index('static enum drm_mode_status mt6785_csot_mode'):s.index('static void mtk_dsi_bridge_atomic_disable')] + 'static struct drm_display_mode good={'+mode+'};\n' + r'''
int main(void){
 struct mtk_dsi d={.strict=1};struct drm_bridge b={&d};
 assert(mtk_dsi_bridge_mode_valid(&b,NULL,&good)==MODE_OK);
 assert(mtk_dsi_bridge_mode_fixup(&b,&good,&good));
 for(int field=0;field<11;field++)for(int v=0;v<65536;v++){
  struct drm_display_mode m=good;
  int *ptr[]={&m.clock,&m.hdisplay,&m.hsync_start,&m.hsync_end,&m.htotal,&m.hskew,&m.vdisplay,&m.vsync_start,&m.vsync_end,&m.vtotal,&m.vscan};
  int ok=(*ptr[field]==v || (field==10 && v==1));*ptr[field]=v;
  assert(mtk_dsi_bridge_mode_fixup(&b,&good,&m)==ok);
  assert(mtk_dsi_bridge_mode_fixup(&b,&m,&good)==ok);
  mtk_dsi_bridge_mode_set(&b,&good,&good);
  mtk_dsi_bridge_mode_set(&b,&good,&m);
  assert(!d.transfer_lock && d.vm.clock==(ok?good.clock:0));
 }
 for(int bit=0;bit<32;bit++){
  struct drm_display_mode m=good;m.flags=1U<<bit;d.strict=1;
  assert(mtk_dsi_bridge_mode_valid(&b,NULL,&m)==MODE_BAD);
  d.strict=0;assert(mtk_dsi_bridge_mode_fixup(&b,&m,&m));
  assert(mtk_dsi_bridge_mode_valid(&b,NULL,&m)==MODE_OK);
  mtk_dsi_bridge_mode_set(&b,&m,&m);assert(d.vm.flags==m.flags);
 }
 puts("PASS panel source mode, 720896 timing cases, 32 flag cases and non-strict passthrough");
}
'''
with tempfile.TemporaryDirectory() as t:
    exe=Path(t)/'test'
    subprocess.run(['gcc','-Wall','-Werror','-O2','-no-pie','-fsanitize=address,undefined','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
