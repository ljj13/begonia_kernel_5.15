# SPDX-License-Identifier: GPL-2.0-only
import subprocess,sys,tempfile
from pathlib import Path
root=Path(sys.argv[1]).resolve()/'drivers/soc/mediatek'
src=(root/'begonia-wlan-axi.c').read_text()
code=r'''
#include <stdint.h>
#include <assert.h>
#include <errno.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <endian.h>
typedef uint32_t u32, __le32;
typedef uint64_t u64;
typedef uint8_t u8;
#define cpu_to_le32(x) htole32(x)
#define le32_to_cpu(x) le32toh(x)
#define READ_ONCE(x) (*(volatile __le32 *)&(x))
#include <stdatomic.h>
typedef atomic_int atomic_t;
#define atomic_set atomic_store
#define atomic_read atomic_load
#include "begonia-wlan-axi.h"
''' + src[src.index('struct bwa_stage {'):src.index('static ssize_t ring_integrity_show')] + r'''
int main(void){
    u8 *a=malloc(2097152), *b=malloc(1048576);
    assert(a && b);
    for(u32 n=1;n<=4096;n++){
        u64 base=0x40000000ULL + ((n%128)*0x1000000ULL);
        struct bwa_pool p={{a,base},{b,base+2097152},0};
        memset(a,0xff,2097152);memset(b,0xff,1048576);
        assert(!bwa_init(&p,base,n));
        assert(!bwa_verify(&p,base,n));
        assert(p.stride==((n+7)/8)*8);
        for(int i=0;i<272;i++){
            u32 *rx=(u32*)(a+16384+i*16);
            u64 addr=i<256?base+2097152+i*p.stride:base+20736+1048576+(i-256)*3840;
            u32 len=i<256?n:3840;
            assert(le32toh(rx[0])==addr && le32toh(rx[1])==(len<<16));
            assert(!rx[2] && !rx[3] && addr+len <= base+(i<256?3145728:2097152));
        }
        assert(!a[16383] && !a[20736] && !a[2097151] && !b[0] && !b[1048575]);
    }
    u64 base=0x40000000ULL;
    struct bwa_pool p={{a,base},{b,base+2097152},0};
    assert(!bwa_init(&p,base,3797));
    struct bwa_stage stage={p,base,3797,0};
    assert(!bwa_check(&stage));
    for(u32 i=0;i<BWA_CMD;i++) for(unsigned bit=1;bit<=128;bit*=2){
        a[i]^=bit;
        assert(bwa_check(&stage)==-EIO);
        a[i]^=bit;
        assert(bwa_check(&stage)==-EIO);
        atomic_set(&stage.fault,0);
    }
    assert(!bwa_check(&stage));
    a[BWA_CMD]=b[0]=1;
    assert(!bwa_check(&stage));
    stage.pool.stride++;
    assert(bwa_check(&stage)==-EIO);
    puts("PASS 165888 descriptor bit flips, sticky faults, payload exclusion, stride mismatch");
    a[0]=b[0]=255;
    for(u32 n=4097;n<65536;n++) assert(bwa_init(&p,base,n)==-EINVAL);
    assert(bwa_init(&p,base,0)==-EINVAL && bwa_init(&p,base,UINT32_MAX)==-EINVAL);
    for(int bit=0;bit<64;bit++){
        p.meta.dma^=1ULL<<bit;assert(bwa_init(&p,base,3840)==-ERANGE);p.meta.dma=base;
        p.data.dma^=1ULL<<bit;assert(bwa_init(&p,base,3840)==-ERANGE);p.data.dma=base+2097152;
    }
    p.data.cpu=a;assert(bwa_init(&p,base,3840)==-EINVAL);
    assert(a[0]==255 && b[0]==255);free(a);free(b);
    puts("PASS 4096 sizes x 272 RX descriptors; 61441 invalid lengths, 128 bad DMA addresses and CPU alias rejected");
}
'''
with tempfile.TemporaryDirectory() as t:
    exe=Path(t)/'test'
    subprocess.run(['gcc','-I',root,'-O2','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
