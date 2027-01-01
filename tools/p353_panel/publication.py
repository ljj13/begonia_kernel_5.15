#!/usr/bin/env python3
"""Compile real CSOT producer callbacks against an offline DSI fault source."""
from pathlib import Path
import subprocess, sys, tempfile
root=Path(sys.argv[1])
s=(root/'drivers/gpu/drm/panel/panel-csot-nt36672a.c').read_text()
s=s[s.index('static DEFINE_MUTEX(csot_lock);'):s.index('\n#endif\n\nstatic int csot_prepare')]
pre=r'''
#include <errno.h>
#include <assert.h>
#include <string.h>
#include <stdio.h>
#define EPROBE_DEFER 517
#define BEGONIA_LOCKDOWN_SIZE 8
typedef unsigned char u8;
struct device_node { int granted, available; struct device_node *next; };
static struct device_node *nodes;
struct device { struct device_node *of_node; };
struct csot_nt36672a { struct device *dev; int *dsi; };
#define DEFINE_MUTEX(n) int n
#define mutex_lock(p) assert(!(*(p))++)
#define mutex_unlock(p) assert((*(p))--==1)
#define of_property_read_bool(n,k) ((n)->granted)
#define for_each_compatible_node(n,t,c) for(n=nodes;n;n=n->next)
#define of_device_is_available(n) ((n)->available)
#define of_node_put(n) ((void)0)
static int calls;
static int mt6785_csot_read_lockdown(int *rc,u8 *out){
 calls++;memset(out,0x35,*rc?3:8);return *rc;
}
'''
post=r'''
int main(void){
 int rc=0; struct device_node np={0};struct device dev={&np};
 struct csot_nt36672a a={&dev,&rc},b={&dev,&rc};u8 out[8];
 assert(!csot_measure(&a)&&!calls);
 assert(begonia_panel_get_lockdown(out,8)==-EPROBE_DEFER);
 struct device_node duplicate={.available=1};
 nodes=&np; np.next=&duplicate; np.granted=np.available=1;
 assert(csot_measure(&a)==-EINVAL && !calls && !csot_owner);
 assert(begonia_panel_get_lockdown(out,8)==-EPROBE_DEFER);
 duplicate.available=0;
 const int faults[]={-EIO,-ETIMEDOUT,-EPROTO,-ENODEV};
 for(int i=0;i<4;i++){
  rc=faults[i]; memset(out,0x77,8);
  assert(csot_measure(&a)==rc && !csot_owner);
  assert(begonia_panel_get_lockdown(out,8)==-EPROBE_DEFER);
  for(int j=0;j<8;j++)assert(out[j]==0x77&&!csot_bytes[j]);
  rc=0;assert(!csot_measure(&a));assert(csot_measure(&b)==-EBUSY);
  csot_invalidate(&b);assert(!begonia_panel_get_lockdown(out,8));
   for(int j=0;j<8;j++)assert(out[j]==0x35);
  rc=faults[i];memset(out,0x77,8);
  assert(csot_measure(&a)==rc && !csot_owner);
  assert(begonia_panel_get_lockdown(out,8)==-EPROBE_DEFER);
  for(int j=0;j<8;j++)assert(out[j]==0x77&&!csot_bytes[j]);
  rc=0;assert(!csot_measure(&a));
  csot_invalidate(&a);assert(begonia_panel_get_lockdown(out,8)==-EPROBE_DEFER);
 }
 assert(calls==16&&!csot_lock);puts("PASS CSOT permission, duplicate node, failed re-read, defer, republish and owner isolation");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe=Path(d)/'check'
    subprocess.run(['cc','-Wall','-Werror','-fsanitize=undefined','-x','c','-','-o',exe],input=pre+s+post,text=True,check=True)
    subprocess.run([exe],check=True)
