"""Exercise the 5.15 E8 MFD path without hardware, including cleanup."""
from pathlib import Path
import subprocess,sys,tempfile
s=(Path(sys.argv[1])/'drivers/mfd/mt6397-core.c').read_text()
s=s[s.index('static void begonia_fg_unregister'):].split('#endif')[0]
mock=r'''
#include <assert.h>
#include <string.h>
#include <stdio.h>
#define MT6359_CHIP_ID 0x59
struct device_node { struct device_node *parent; } root, real={&root}, alt={&root};
struct device {struct device_node *of_node;} dev={&root};
struct platform_device {struct device dev;} pdev;
struct mt6397_chip {int chip_id; struct device *dev;} chip;
static int mask, made, removed, refs;
#define of_machine_is_compatible(n) (!(mask&2))
#define dev_info(...) ((void)0)
#define dev_warn(...) ((void)0)
#define for_each_available_child_of_node(n,c) for(c=&real;c;c=(mask&8)&&c==&real?&alt:NULL)
#define of_device_is_compatible(c,k) (!(mask&16))
#define of_device_is_available(c) (!(mask&32))
#define of_property_count_strings(c,k) ((mask&64)?2:1)
#define of_property_read_bool(c,k) (!(mask&128))
static struct device_node *of_find_node_by_path(const char *path){
 if(strstr(path,"/begonia-fg-lab")){if(mask&256)return NULL;refs++;return &real;}
 refs++;return mask&4 ? &alt : &root;
}
static void of_node_put(struct device_node *n){if(n)refs--;}
static struct platform_device *of_platform_device_create(struct device_node *n,void *p,struct device *d){assert(n==&real&&d==&dev);made++;return mask&512?NULL:&pdev;}
static void of_platform_device_destroy(struct device *d,void *p){assert(d==&pdev.dev);removed++;}
static int devm_add_action_or_reset(struct device *d,void (*f)(void *),void *x){if(mask&1024){f(x);return -1;}return 0;}
'''
main=r'''
int main(void){for(mask=0;mask<4096;mask++){
 chip.chip_id=mask&1?0:MT6359_CHIP_ID;chip.dev=&dev;real.parent=mask&2048?&alt:&root;
 made=removed=refs=0;begonia_fg_attach(&chip);assert(!refs);
 assert(made==(!(mask&(511|2048))));assert(removed==(made&&!(mask&512)&&(mask&1024)));
 if(made&&!(mask&1536)){begonia_fg_unregister(&pdev);assert(removed==1);}
}puts("PASS 4096 MFD eligibility, lifetime and teardown combinations");}
'''
with tempfile.TemporaryDirectory() as tmp:
 exe=Path(tmp)/'mfd';subprocess.run(['gcc','-x','c','-fsanitize=undefined','-Wall','-Werror','-o',exe,'-'],input=mock+s+main,text=True,check=True);subprocess.run([exe],check=True)
