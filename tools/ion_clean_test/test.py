# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
src=(Path(sys.argv[1])/'drivers/dma-buf/heaps/begonia_ion_compat.c').read_text()
a=src.index('#ifdef CONFIG_BEGONIA_ION_MTK_CLEAN');b=src.index('static long begonia_ion_ioctl_native',a)
code=src[src.index('struct begonia_ion_custom_data {'):src.index('struct begonia_ion_heap_data {')]+src[a:b]
pre=r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <errno.h>
#include <stdbool.h>
#include <string.h>
#define CONFIG_BEGONIA_ION_MTK_CLEAN 1
#define CONFIG_COMPAT 1
#define __user
typedef unsigned int u32, __u32;
typedef int s32;
typedef uint64_t u64;
struct dma_buf {int refs;};
struct begonia_ion_handle {unsigned refs,pending;bool local_system;struct dma_buf *buf;};
struct begonia_ion_client {int lock,handles;};
struct file {struct begonia_ion_client *private_data;};
static struct dma_buf buf;
static struct begonia_ion_handle h={.refs=1,.local_system=true,.buf=&buf};
static struct begonia_ion_client c;
static struct file f={&c};
static void *compat_arg;
static int fail,copies,calls,result;
static void *compat_ptr(u32 arg) {assert(arg==0x80000008);return compat_arg;}
static int copy_from_user(void *dest,void *src,unsigned long len) {assert(!c.lock);if(++copies==fail)return 1;memcpy(dest,src,len);return 0;}
static void mutex_lock(int *l){assert(!*l);*l=1;}
static void mutex_unlock(int *l){assert(*l);*l=0;}
static struct begonia_ion_handle *idr_find(int *t,int id){assert(c.lock && t==&c.handles);return id==77?&h:NULL;}
static void get_dma_buf(struct dma_buf *p){assert(c.lock && p==&buf);p->refs++;}
static void dma_buf_put(struct dma_buf *p){assert(!c.lock && p->refs==1);p->refs--;}
#define DMA_TO_DEVICE 1
static int dma_buf_end_cpu_access(struct dma_buf *p,int dir){assert(!c.lock && p==&buf && p->refs==1 && dir==DMA_TO_DEVICE);calls++;return result;}
'''
post=r'''
int main(void){
    unsigned n=0;
    for(int compat=0;compat<2;compat++) for(unsigned i=0;i<65536;i++) {
        unsigned char raw[40]={0};
        u32 outer=i&1, sys=(i>>1)&1, type=(i>>2)&15, size=(i&64)?4096:0;
        u64 va=(i&128)?(compat?0x80000000ULL:0x100000000ULL):0, iova=(i&256)?1ULL<<32:0;
        int id=(i&512)?77:78;
        h.pending=!!(i&1024);h.local_system=!!(i&2048);
        result=(i&4096)?-EIO:0; fail=(i>>13)&3;calls=copies=0;
        if(i&32768)id=-1;
        memcpy(raw,&sys,4);memcpy(raw+8,&id,4);memcpy(raw+(compat?12:16),&va,compat?4:8);
        memcpy(raw+(compat?16:24),&size,4);memcpy(raw+(compat?20:28),&type,4);memcpy(raw+(compat?24:32),&iova,8);
        struct begonia_ion_custom_data x={outer,(unsigned long)raw};
        struct begonia_ion_compat_custom_data y={outer,0x80000008};compat_arg=raw;
        long rc=begonia_ion_custom(&f,compat?(void*)&y:(void*)&x,compat);
        int expected=fail==1?-EFAULT:outer?-ENOTTY:fail==2?-EFAULT:sys?-ENOTTY:
             type||iova||(va&&size)?-EOPNOTSUPP:id!=77||h.pending?-EINVAL:!h.local_system?-EOPNOTSUPP:result;
        assert(rc==expected && calls==(expected==0||expected==-EIO) && !buf.refs && !c.lock);n++;
    }
    printf("PASS: %u raw native/compat cases including copy faults, handle ownership, high VA/IOVA and exporter errors\n",n);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe=Path(tmp)/'test'
    subprocess.run(['gcc','-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-x','c','-','-o',exe],input=pre+code+post,text=True,check=True)
    subprocess.run([exe],check=True)
