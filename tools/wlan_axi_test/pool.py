# SPDX-License-Identifier: GPL-2.0-only
from pathlib import Path
import subprocess, sys, tempfile
src = (Path(sys.argv[1])/'drivers/soc/mediatek/begonia-wlan-axi.c').read_text()
body = src[src.index('static int bwa_confirm_pool('):src.index('static int bwa_alloc(')]
pre = r'''
#include <assert.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
#include <arpa/inet.h>
typedef uint32_t u32, __be32;
struct reserved_mem {unsigned long phandle; uint64_t base,size;};
struct device_node {struct device_node *parent; u32 phandle; int refs;};
static struct device_node nodes[5];
static int na,ns,len,correct;
static __be32 reg[5],other[32];
static struct device_node *of_get_parent(struct device_node *m){if(m->parent)m->parent->refs++;return m->parent;}
static void of_node_put(struct device_node *n){assert(n->refs==1);n->refs--;}
#define of_node_name_eq(p,s) (correct && (p)==nodes+1 && !strcmp(s,"reserved-memory"))
#define of_n_addr_cells(n) na_global()
#define of_n_size_cells(n) ns_global()
static int na_global(void){return na;}
static int ns_global(void){return ns;}
static const __be32 *of_get_property(struct device_node *n,const char *key,int *l){
 if(!strcmp(key,"reg")){assert(n==nodes+2);*l=len;return len?reg:NULL;}
 assert(!strcmp(key,"memory-region") && n!=nodes+3);*l=sizeof(other);return n==nodes+4?other:NULL;
}
static uint64_t of_read_number(const __be32 *p,int n){uint64_t v=0;while(n--)v=(v<<32)|ntohl(*p++);return v;}
static struct device_node *next_node(struct device_node *n){if(n)of_node_put(n);n=n?n+1:nodes;if(n==nodes+5)return NULL;n->refs++;return n;}
#define for_each_of_allnodes(n) for(n=next_node(NULL);n;n=next_node(n))
'''
post = r'''
int main(void){
 struct reserved_mem r={7,0x80000000,0x300000};
 nodes[1].parent=nodes;nodes[2].parent=nodes+1;nodes[2].phandle=7;correct=1;
 unsigned checks=0;
 #define CHECK(val) do{assert(bwa_confirm_pool(nodes+3,nodes+2,&r)==(val)); for(int x=0;x<5;x++)assert(!nodes[x].refs);checks++;}while(0)
 for(na=1;na<=2;na++)for(ns=1;ns<=2;ns++){
  memset(reg,0,sizeof(reg));reg[na-1]=htonl(r.base);reg[na+ns-1]=htonl(r.size);
  for(len=0;len<=20;len++)CHECK(len==4*(na+ns)?0:-EINVAL);
  len=4*(na+ns);
  for(int k=0;k<8*len;k++){reg[k/32]^=1U<<(k%32);CHECK(-EINVAL);reg[k/32]^=1U<<(k%32);}
  for(int k=0;k<32;k++){other[k]=htonl(7);CHECK(-EBUSY);other[k]=0;}
  for(int k=0;k<32;k++){r.phandle^=1U<<k;CHECK(-EINVAL);r.phandle^=1U<<k;}
  correct=0;CHECK(-EINVAL);correct=1;CHECK(0);
 }
 printf("PASS %u static AXI pool identity, alias and node reference checks\n",checks);
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp)/'pool'
    subprocess.run(['cc','-O2','-Wall','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=pre+body+post,text=True,check=True)
    subprocess.run([exe],check=True)
