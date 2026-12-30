# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
src = (Path(sys.argv[1])/'drivers/iio/common/begonia-fifo.c').read_text()
body = src[src.index('static bool bf_empty('):src.index('static int bf_probe(')]
pre = r'''
#include <assert.h>
#include <arpa/inet.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#define BF_HEADER 16U
#define BF_FRAME 44U
#define SZ_256K 262144U
#define PHYS_ADDR_MAX UINT64_MAX
#define IS_ALIGNED(x,n) (!((x)%n))
typedef uint32_t __be32;
struct device_node {struct device_node *parent; unsigned phandle;};
struct reserved_mem {uint64_t base,size;unsigned phandle,ops;};
static struct device_node root,parent={&root,0},node={&parent,9};
static struct reserved_mem r={0x80000000,4096,9,0};
static unsigned flags;
static int naddr,nsize,bytes;
static __be32 cells[4];
static int of_find_property(const struct device_node *np,const char *key,int *len){
 if(!strcmp(key,"reusable"))return flags&1;
 assert(len);int i=np==&parent?1:3;
 assert(!strcmp(key,i==1?"ranges":"no-map"));
 *len=flags&(1U<<(i+1))?4:0;return !(flags&(1U<<i));
}
#define of_node_name_eq(n,k) (!(flags&32))
#define of_device_is_available(n) (!(flags&64))
#define of_property_count_strings(n,k) ((flags&128)?2:1)
#define of_device_is_compatible(n,k) (!(flags&256))
#define of_n_addr_cells(n) naddr
#define of_n_size_cells(n) nsize
#define of_get_property(n,k,l) (*(l)=bytes,cells)
static uint64_t of_read_number(const __be32 *p,int n){uint64_t x=0;while(n--)x=(x<<32)|ntohl(*p++);return x;}
'''
post = r'''
static void encode(void){
 bytes=4*(naddr+nsize);memset(cells,0,sizeof(cells));
 if(naddr==2)cells[0]=htonl(r.base>>32);
 cells[naddr-1]=htonl(r.base);cells[naddr+nsize-1]=htonl(r.size);
}
int main(void){
 int count=0;
 #define check(want) do{assert(bf_static_mirror(&node,&r)==(want));count++;}while(0)
 for(naddr=1;naddr<=2;naddr++)for(nsize=1;nsize<=2;nsize++){
  encode();for(flags=0;flags<512;flags++)check(!flags);flags=0;
  for(bytes=0;bytes<=20;bytes++)check(bytes==4*(naddr+nsize));
  encode();for(int i=0;i<bytes*8;i++){cells[i/32]^=1U<<(i%32);check(false);cells[i/32]^=1U<<(i%32);}
  for(int i=0;i<32;i++){r.phandle^=1U<<i;check(false);r.phandle^=1U<<i;}
  r.ops=1;check(false);r.ops=0;
 }
 naddr=nsize=2;
 for(r.size=0;r.size<=SZ_256K+1;r.size++){encode();check(r.size>=104 && r.size<=SZ_256K);}
 r.size=4096;r.base=UINT64_MAX-4095;encode();check(true);r.base+=4;encode();check(false);
 r.base=0;encode();check(false);r.base=1;encode();check(false);
 printf("PASS %d FIFO reservation, flag, address, phandle and size checks\n",count);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp)/'mirror'
    subprocess.run(['cc','-O2','-Wall','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
