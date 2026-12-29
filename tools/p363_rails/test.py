from pathlib import Path
import subprocess,sys,tempfile
src=Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parents[2]/'kernel/src/drivers/cpufreq/begonia-dvfs.c'
s=src.read_text();start=s.index('static int b43_get_rails(')
code=r'''
#include <assert.h>
#include <stdint.h>
#include <errno.h>
#include <string.h>
#include <stdio.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define IS_ERR(p) ((intptr_t)(p)<0)
#define PTR_ERR(p) ((int)(intptr_t)(p))
struct regulator {int provider,enabled;};
struct device {struct regulator regs[4];int calls,bad;};
struct b43 {struct {struct regulator *rail[2];} cl[2];};
static struct regulator *devm_regulator_get_optional(struct device*d,const char*name){
 const char *expected[]={"vproc2","vsram-proc2","vproc1","vsram-proc1"};int i=d->calls++;
 assert(i<4&&!strcmp(name,expected[i]));return i==d->bad?(struct regulator *)(intptr_t)-517:&d->regs[i];
}
static int regulator_is_equal(struct regulator*a,struct regulator*b){assert(a!=b);return a->provider==b->provider;}
static int regulator_is_enabled(struct regulator*a){return a->enabled;}
''' +s[start:s.index('\n}',start)+2]+r'''
int main(void){
 int ok=0;
 for(unsigned key=0;key<256;key++){
  struct device dev={.bad=-1};struct b43 d={0};unsigned mask=0;
  for(int i=0;i<4;i++){int id=(key>>(2*i))&3;dev.regs[i]=(struct regulator){id,1};mask|=1u<<id;}
  int rc=b43_get_rails(&dev,&d);assert(rc==(mask==15?0:-EINVAL));if(rc)continue;
  ok++;for(int i=0;i<4;i++)assert(d.cl[i/2].rail[i%2]==&dev.regs[i]);
 }
 assert(ok==24);
 for(int i=0;i<4;i++)for(int f=0;f<3;f++){
  struct device dev={.bad=f==0?i:-1};struct b43 d={0};
  for(int j=0;j<4;j++)dev.regs[j]=(struct regulator){j,1};
  dev.regs[i].enabled=f==1?0:-EIO;
  assert(b43_get_rails(&dev,&d)==(f==0?-517:f==1?-ENODEV:-EIO));assert(dev.calls==i+1);
 }
 puts("PASS 24 distinct mappings, 232 alias maps and 12 regulator faults");
}
'''
with tempfile.TemporaryDirectory() as d:
 exe=Path(d)/'test';subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-no-pie','-x','c','-','-o',exe],input=code,text=True,check=True);subprocess.run([exe],check=True)
