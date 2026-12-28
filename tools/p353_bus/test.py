"""Compile actual record and B3 write functions with isolated host sinks."""
from pathlib import Path
import subprocess, tempfile
root = Path(__file__).resolve().parents[2]
kernel = root / 'kernel/src'
s = (kernel / 'drivers/input/touchscreen/begonia_touch_diag.c').read_text()
block = s[s.index('#define E71_WIDTH'):s.index('#endif',s.index('#define E71_WIDTH'))]
a = (root/'tools/combined_diag_initramfs/init.c').read_text()
start = a.index('static ssize_t acm_write_all(const char *buf, size_t len, unsigned budget_ms)\n{')
writer = a[start:a.index('\n}',start)+2]
code = r'''
#include <stdio.h>
#include <assert.h>
#include <stdarg.h>
#include <stdint.h>
#include <limits.h>
#include <ctype.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <pthread.h>
#define DEFINE_SPINLOCK(x) pthread_mutex_t x=PTHREAD_MUTEX_INITIALIZER
#define spin_lock_irqsave(x,f) do {(f)=0;pthread_mutex_lock(x);} while(0)
#define spin_unlock_irqrestore(x,f) do {(void)(f);pthread_mutex_unlock(x);} while(0)
#define ARRAY_SIZE(x) (sizeof(x)/sizeof((x)[0]))
#define seq_file _IO_FILE
#define seq_printf fprintf
#define seq_puts(f,x) fputs(x,f)
typedef unsigned long long u64;
#define WRITE_ONCE(a,b) ((a)=(b))
#define READ_ONCE(a) (a)
static u64 ktime_get_boottime_ns(void){static u64 ns;return ++ns;}
enum e71_lane {E71_SETUP,E71_TRIM,E71_SPI,E71_PMU,E71_OUTCOME,E71_LANES};
#include <stdbool.h>
static bool g_b3_resync;
static int g_wire_proto=3,g_acm_fd=1,phase;
static uint32_t g_v3_session=1,g_v3_seq;
static uint64_t mono_ms(void){return 0;}
static size_t b3_b64_encode(const unsigned char *p,size_t n,char *out){size_t l=(n+2)/3*4;memset(out,'A',l);return l;}
static uint32_t b3_crc32(const unsigned char *p,size_t n){return 0;}
static ssize_t acm_write_raw(const char *buf,size_t n,unsigned budget){
 switch(phase++){
 case 0:return 5;
 case 1:assert(n==1 && *buf=='\n');return -EIO;
 case 2:assert(n==1 && *buf=='\n');break;
 case 3:assert(!strncmp(buf,"B3|3|00000001|3|",16));break;
 default:assert(0);
 }return n;
}
''' + block + writer + r'''
static void *push(void *p){for(int i=0;i<10000;i++)begonia_bus_record((long)p,"value=%d\n",i);return NULL;}
int main(void){
 pthread_t threads[6];char buf[6145];memset(buf,'x',sizeof(buf));memcpy(buf,"TEST ",5);
 begonia_bus_record(-1,"invalid");begonia_bus_record(E71_SETUP,"%0400d",1);
 for(long i=0;i<6;i++)assert(!pthread_create(threads+i,NULL,push,(void*)(i%3)));
 for(int i=0;i<6;i++)pthread_join(threads[i],NULL);
 for(int i=0;i<3;i++){unsigned cap=e71_log[i].capacity;assert(e71_log[i].count==cap && e71_log[i].lost==20000-cap+(i==0));assert(!strcmp(e71_log[i].row[0].text,"value=0\n"));}
 e71_log[0].lost=UINT_MAX;begonia_bus_record(0,"lost");assert(e71_log[0].lost==UINT_MAX);
 FILE *out=tmpfile();assert(out);e71_show(out);assert(ftell(out)>200);fclose(out);
 assert(acm_write_all(buf,6145,50)==-E2BIG);assert(acm_write_all(buf,6144,50)==-EIO);
 assert(acm_write_all(buf,6144,50)==-EIO);assert(acm_write_all(buf,6144,50)==6144);assert(phase==4);
 puts("PASS 60000 records, overflow, saturation, 6144/6145 bounds, torn frame and delimiter failure");
}
'''
with tempfile.TemporaryDirectory() as d:
    exe = Path(d)/'test'
    subprocess.run(['gcc','-x','c','-','-pthread','-no-pie','-fsanitize=address,undefined','-o',exe],input=code,text=True,check=True)
    subprocess.run([exe],check=True)
