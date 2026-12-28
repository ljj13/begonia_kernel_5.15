# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess,sys,tempfile
root=Path(sys.argv[1]).resolve()/'drivers/power/supply'
subprocess.run([sys.executable,Path(__file__).parents[1]/'fg_seed_test/test.py',sys.argv[1]],check=True)
code=r'''
#include <stdint.h>
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
typedef int64_t s64;
#define div_u64(a,b) ((a)/(b))
#include "begonia_fg_track.h"
int main(void){
    struct bfg_track x={.start_ms=100,.end_ms=105,.max_ua=20000000,.gap_ms=3600000,.burst=65535,.car=0xfffffff0};
    for(u64 dt=5;dt<=3600000;dt+=5){
        u32 bound=(dt+1)*20000000ULL/306000+65536;
        for(int sign=-1;sign<=1;sign+=2){
            struct bfg_track y=x;
            assert(!bfg_track_sample(&y,x.car+sign*bound,105,100+dt,21000000));
            assert(y.delta_nah==sign*85LL*bound);
            y=x;assert(bfg_track_sample(&y,x.car+sign*(bound+1),105,100+dt,21000000)==-ERANGE);
            assert(!memcmp(&x,&y,sizeof(x)));
        }
    }
    assert(bfg_track_sample(&x,x.car+0x80000000U,105,106,4000000)==-ERANGE);
    assert(bfg_track_sample(&x,x.car,105,3600101,4000000)==-ESTALE);
    assert(bfg_track_sample(&x,x.car,104,106,4000000)==-ESTALE);
    assert(bfg_track_sample(&x,x.car,106,105,4000000)==-ESTALE);
    assert(bfg_track_sample(&x,x.car+12,106,106,1)==-ERANGE);
    for(int i=0;i<100000;i++)assert(!bfg_track_sample(&x,x.car+1,106+i,106+i,4000000));
    assert(x.delta_nah==8500000);
    for(int i=0;i<100000;i++)assert(!bfg_track_sample(&x,x.car-1,100106+i,100106+i,4000000));
    assert(!x.delta_nah && x.car==0xfffffff0);
    x.max_ua++;assert(bfg_track_limits(&x)==-ERANGE);x.max_ua=1;
    x.burst++;assert(bfg_track_limits(&x)==-ERANGE);x.burst=0;
    x.gap_ms=0;assert(bfg_track_limits(&x)==-ERANGE);
    puts("PASS 1440000 signed boundaries and first rejects; 200000 fractional steps; half wrap, gap, clock regression and bounds");
}
'''
with tempfile.TemporaryDirectory() as t:
    exe=Path(t)/'track'
    subprocess.run(['gcc','-I',root,'-O2','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
