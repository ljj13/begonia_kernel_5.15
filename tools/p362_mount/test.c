// SPDX-License-Identifier: GPL-2.0-only
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <linux/mount.h>
typedef uint64_t u64;
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#include "begonia_e9_mount.h"
int main(void)
{
 const unsigned long reject[]={MS_BIND,MS_MOVE,MS_REMOUNT,MS_SHARED,MS_PRIVATE,MS_SLAVE,MS_UNBINDABLE};
 assert(e9_target(1,NULL,0)<0 && e9_target(1,"/",0)<0);
 for(unsigned i=0;i<ARRAY_SIZE(e9_targets);i++){
  char path[64];const char *s=e9_targets[i];
  snprintf(path,sizeof(path),"%s/sub",s);assert(e9_target(1,path,0)<0);
  assert(e9_target(2,s,0)<0 && e9_target(0,s,0)<0);
  for(unsigned j=0;j<128;j++){
   unsigned long flags=MS_RDONLY|MS_NOSUID;
   for(unsigned k=0;k<7;k++)if(j&(1U<<k))flags|=reject[k];
   assert(e9_target(1,s,flags)==(j?-1:(int)i));
  }
 }
 for(unsigned bits=0;bits<65536;bits++){
  struct e9_mount_row row={0};unsigned ok=0,err=0,first_ok=0,first_err=0;
  for(unsigned n=1;n<=16;n++){
   int rc=(bits&(1U<<(n-1)))?-(int)n:0;
   bool emit=e9_update(&row,rc,n);
   if(rc){assert(emit==(!err));if(!err)first_err=n;err++;}
   else {assert(emit==(!ok));if(!ok)first_ok=n;ok++;}
   assert(row.first_ok_ns==first_ok&&row.first_err_ns==first_err);
   assert(row.first_errno==-(int)first_err&&row.last_ns==n&&row.last_rc==rc);
   assert(row.successes==ok&&row.failures==err);
  }
 }
 struct e9_mount_row full={.successes=UINT64_MAX,.failures=UINT64_MAX};
 assert(!e9_update(&full,0,1)&&!e9_update(&full,-5,2));
 assert(full.successes==UINT64_MAX&&full.failures==UINT64_MAX);
 puts("PASS 11 targets x 128 flags, PID and descendant exclusions, 65536 histories, saturated counts");
}
