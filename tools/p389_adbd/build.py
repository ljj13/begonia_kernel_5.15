from pathlib import Path as P
import sys,hashlib,tarfile,subprocess as sp
options=sys.argv[3:]
if len(sys.argv)<3 or len(options)!=len(set(options)) or set(options)-{'--fast-lab','--e81'}:
    raise SystemExit('usage: build.py ARCHIVE OUT [--fast-lab] [--e81]')
# E72 uses the ordinary service; firmware selection belongs to ramdisk packing.
service_flags = ['-DDIAG_E81'] if '--e81' in options else []
extra = ['-DDIAG_FAST_LAB'] if '--fast-lab' in options else []
archive=P(sys.argv[1]).resolve();out=P(sys.argv[2]).resolve();out.mkdir(exist_ok=True)
if hashlib.sha256(archive.read_bytes()).hexdigest()!='9befa07b4b19a96fc8b1ad852e9adff038f67a401d13f100361aec822717845e':
    raise SystemExit('AOSP source hash mismatch')
with tarfile.open(archive) as t:t.extractall(out,filter='data')
r=out/'platform_system_core-android-5.1.1_r38';a=r/'adb';src=P(__file__).resolve().parent
p=a/'adb.c';s=p.read_text().replace('#include <sys/capability.h>','').replace('#include <selinux/selinux.h>','');s=s[:s.rindex('#if !ADB_HOST',0,s.index('static int should_drop_privileges()'))].replace('#include <hardware/qemu_pipe.h>', '#define qemu_pipe_open(name) (-1)')+'''
int main(void) {
    umask(077);
    signal(SIGPIPE,SIG_IGN); signal(SIGCHLD,SIG_IGN);
    auth_enabled=1;
    adb_auth_init();
    init_transport_registration();
    usb_init();
    fdevent_loop();
    return 1;
}
'''
old='name[p->msg.data_length > 0 ? p->msg.data_length - 1 : 0] = 0;'
if s.count(old)!=1: raise SystemExit('unexpected A_OPEN source')
s=s.replace(old,'''if (!p->msg.data_length || name[p->msg.data_length - 1] != 0 ||
                memchr(name, 0, p->msg.data_length - 1) != NULL) {
                send_close(0, p->msg.arg0, t);
                break;
            }''')
p.write_text(s)
(r/'include/cutils/properties.h').write_text('''#include <string.h>
#define PROPERTY_VALUE_MAX 92
static inline int property_get(const char *name,char *v,const char *fallback) {
 const char *s=!strcmp(name,"ro.product.device")?"begonia":fallback;
 if(!s)s="";
 size_t n=strlen(s);if(n>91)n=91;memcpy(v,s,n);v[n]=0;return n;
}
''')
p=a/'usb_linux_client.c';s=p.read_text().replace('htole16(x)','((uint16_t)(x))').replace('htole32(x)','((uint32_t)(x))');i=s.index('void usb_init()');j=s.index('\n}',i);s=s[:i]+'void usb_init() { usb_ffs_init();'+s[j:];p.write_text(s)
p=a/'sockets.c';s=p.read_text();i=s.index('#if !ADB_HOST',s.index('asocket *create_local_service_socket('));j=s.index('    fd = service_to_fd(name);',i);k=s.index('#if !ADB_HOST',j);m=s.index('    return s;',k);p.write_text(s[:i]+s[j:k]+s[m:])
files=[a/(x+'.c') for x in ['adb','transport','sockets','transport_usb','fdevent','usb_linux_client']]+[r/'libmincrypt'/(x+'.c') for x in ['rsa','sha','sha256']]+[src/'diag.c']
sp.run(['aarch64-linux-gnu-gcc','-static','-Os','-Wall','-Wextra','-Werror',*service_flags,src/'services.c','-o',out/'diag-service'],check=True)
sp.run(['aarch64-linux-gnu-gcc','-static','-pthread','-Os','-DADB_HOST=0','-D_GNU_SOURCE',*extra,'-ffunction-sections','-fdata-sections','-Wl,--gc-sections','-Iinclude','-Iadb',*files,'-o',out/'adbd'],cwd=r,check=True)
