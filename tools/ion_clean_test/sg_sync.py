# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
src = (Path(sys.argv[1])/'drivers/dma-buf/heaps/system_heap.c').read_text()
body = src[src.index('static void system_heap_publish_mapping'):src.index('static int system_heap_mmap(')]
pre = r'''
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <semaphore.h>
#include <stdio.h>
#include <stdint.h>
#define CONFIG_BEGONIA_ION_MTK_CLEAN 1
#define DMA_ATTR_SKIP_CPU_SYNC 1
#define ERR_PTR(i) ((void *)(intptr_t)(i))
struct sg_table {int mapped;};
enum dma_data_direction { FROM, TO };
struct dma_heap_attachment {struct sg_table *table;int dev;bool mapped,uncached;};
struct system_heap_buffer {pthread_mutex_t lock;int vmap_cnt,uncached;struct dma_heap_attachment *attachments;};
struct dma_buf {struct system_heap_buffer *priv;};
struct dma_buf_attachment {struct dma_heap_attachment *priv;int dma_map_attrs,dev;struct dma_buf *dmabuf;};
static struct sg_table t;
static struct dma_heap_attachment a={.table=&t};
static struct system_heap_buffer b={.lock=PTHREAD_MUTEX_INITIALIZER,.attachments=&a};
static struct dma_buf buf={&b};
static struct dma_buf_attachment att={.priv=&a,.dmabuf=&buf};
static sem_t entered, release, contended;
static int failure,calls;
static void mutex_lock(pthread_mutex_t *m){if(pthread_mutex_trylock(m)){sem_post(&contended);assert(!pthread_mutex_lock(m));}}
#define mutex_unlock pthread_mutex_unlock
#define list_for_each_entry(p,l,n) for((p)=*(l);(p);(p)=NULL)
#define invalidate_kernel_vmap_range(...) assert(0)
#define flush_kernel_vmap_range(...) assert(0)
#define dma_map_sgtable(d,tbl,dir,attr) (failure ? -5 : ((tbl)->mapped=1,0))
#define dma_unmap_sgtable(d,tbl,dir,attr) do {assert(!att.priv->mapped);(tbl)->mapped=0;}while(0)
static void sync_sg(void){calls++;assert(t.mapped && a.mapped);sem_post(&entered);assert(!sem_wait(&release));assert(t.mapped && a.mapped);}
#define dma_sync_sgtable_for_device(...) sync_sg()
#define dma_sync_sgtable_for_cpu(...) sync_sg()
'''
post = r'''
static void *sync_worker(void *dir){
 if(dir) system_heap_dma_buf_end_cpu_access(&buf,TO);
 else system_heap_dma_buf_begin_cpu_access(&buf,FROM);
 return NULL;
}
static void *unmap_worker(void *dir){system_heap_unmap_dma_buf(&att,&t,dir?TO:FROM);return NULL;}
int main(void){
 sem_init(&entered,0,0);sem_init(&release,0,0);sem_init(&contended,0,0);
 failure=1;assert(system_heap_map_dma_buf(&att,TO)==ERR_PTR(-5));assert(!a.mapped);failure=0;
 for(int i=0;i<512;i++){
  pthread_t x,y;void *dir=i%2?&t:NULL;
  assert(system_heap_map_dma_buf(&att,dir?TO:FROM)==&t);
  assert(!pthread_create(&x,NULL,sync_worker,dir));assert(!sem_wait(&entered));
  assert(!pthread_create(&y,NULL,unmap_worker,dir));assert(!sem_wait(&contended));
  assert(a.mapped && t.mapped);sem_post(&release);
  pthread_join(x,NULL);pthread_join(y,NULL);assert(!a.mapped && !t.mapped);
  sync_worker(dir);assert(calls==i+1);
 }
 puts("PASS 256 CPU + 256 device sync/unmap interleavings; failed map and withdrawn SG skipped");
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp)/'test'
    subprocess.run(['cc','-O2','-pthread','-Wall','-Werror','-fsanitize=undefined','-x','c','-','-o',exe], input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True,timeout=30)
