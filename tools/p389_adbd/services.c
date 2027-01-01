// SPDX-License-Identifier: Apache-2.0
// ADB legacy sync (no feature advertisement); never interpret shell syntax.
#define _GNU_SOURCE
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <linux/input.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/klog.h>
#include <sys/ioctl.h>
#include <sys/sysmacros.h>
#include <sys/prctl.h>
#include <sys/stat.h>
#include <sys/utsname.h>
#include <unistd.h>
#ifndef DROPBOX
#define DROPBOX "/tmp/diag/"
#endif
#define LIMIT (8u*1024*1024)
static const char *const paths[]={
#ifdef DIAG_E81
    /* Only this lab supply; never fall back to the stock battery. The
     * bracketed NTC sample belongs to the parent platform device. */
#define FG_PATH "/sys/class/power_supply/begonia-fg-lab/"
    FG_PATH "current_now", FG_PATH "current_avg", FG_PATH "voltage_now",
    FG_PATH "temp", FG_PATH "capacity", FG_PATH "charge_counter",
    FG_PATH "device/ntc_sample",
#undef FG_PATH
#endif
    "/proc/version", "/proc/uptime", "/proc/meminfo", "/proc/bus/input/devices",
    "/proc/begonia_boot_state", "/proc/begonia_regulator_diag", "/proc/begonia_touch_diag",
    "/proc/begonia_wakeup_diag", "/proc/begonia_android_diag", "/proc/begonia_android_obs",
    "/proc/begonia_wdt_diag", "/proc/begonia_mt6360_diag", "/sys/kernel/begonia_power/battery_diag"
};
static int transfer(void *data,size_t n,int sending){
    char *p=data;
    while(n){
        ssize_t r=sending?write(1,p,n):read(0,p,n);
        if(r<0 && errno==EINTR)continue;
        if(r<=0)return -1;
        n-=r;p+=r;
    }
    return 0;
}
static int header(const char *tag,uint32_t size){
    return transfer((void*)tag,4,1)||transfer(&size,4,1);
}
static int failure(void){
    char msg[]="denied or incomplete";
    if(!header("FAIL",sizeof(msg)-1))transfer(msg,sizeof(msg)-1,1);
    return 1;
}
static const char *leaf(const char *path){
    if(strncmp(path,DROPBOX,sizeof(DROPBOX)-1))return NULL;
    const char *name=path+sizeof(DROPBOX)-1;
    size_t len=strspn(name,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-");
    return len && len<=96 && !name[len] && name[0]!='.' ? name:NULL;
}
static int box(void){
    int d=open(DROPBOX ".",O_DIRECTORY|O_CLOEXEC|O_RDONLY);
    struct stat st;
    if(d>=0 && !fstat(d,&st) && st.st_uid==geteuid() && !(st.st_mode&077))return d;
    if(d>=0)close(d);
    return -1;
}
static int source(const char *path){
    for(size_t i=0;i<sizeof(paths)/sizeof(*paths);++i)
        if(!strcmp(path,paths[i]))return open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC);
    const char *name=leaf(path);
    if(!name)return -1;
    int d=box();if(d<0)return -1;
    int fd=openat(d,name,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);close(d);
    if(fd<0)return -1;
    struct stat st;
    if(fstat(fd,&st)||!S_ISREG(st.st_mode)||st.st_nlink!=1||st.st_uid!=geteuid()){
        close(fd);return -1;
    }
    return fd;
}
struct msg {char tag[4];uint32_t len;};
static char buf[65536];
static int upload(char *path){
    char *mode=strrchr(path,',');
    if(!mode||!mode[1]||strspn(mode+1,"0123456789")!=strlen(mode+1))return -1;
    *mode=0;
    const char *name=leaf(path);if(!name)return -1;
    int d=box();if(d<0)return -1;
    // Unnamed tmpfs inode disappears even on signal, disconnect or watchdog exit.
    int fd=openat(d,".",O_TMPFILE|O_WRONLY|O_CLOEXEC,0600);
    if(fd<0){close(d);return -1;}
    unsigned total=0;int rc=-1;
    struct msg h;
    while(!transfer(&h,sizeof(h),0)){
        if(!memcmp(h.tag,"DONE",4)){
            rc=linkat(fd,"",d,name,AT_EMPTY_PATH);break;
        }
        if(memcmp(h.tag,"DATA",4)||!h.len||h.len>sizeof(buf)||h.len>LIMIT-total||
           transfer(buf,h.len,0)||write(fd,buf,h.len)!=h.len)break;
        total+=h.len;
    }
    close(fd);close(d);return rc;
}
static int download(int fd,int framed){
    unsigned total=0;
    for(;;){
        ssize_t n=read(fd,buf,sizeof(buf));
        if(n<0||n>LIMIT-total)return -1;
        if(!n)return framed?header("DONE",0):0;
        if((framed&&header("DATA",n))||transfer(buf,n,1))return -1;
        total+=n;
    }
}
static int sync_service(void){
    struct msg h;
    while(!transfer(&h,sizeof(h),0)){
        char path[512];
        if(!memcmp(h.tag,"QUIT",4)&&!h.len)return 0;
        if(!h.len||h.len>=sizeof(path)||transfer(path,h.len,0)||memchr(path,0,h.len))return failure();
        path[h.len]=0;
        if(!memcmp(h.tag,"SEND",4)){
            if(upload(path))return failure();
            if(header("OKAY",0))return 1;
            continue;
        }
        int fd=source(path);
        if(!memcmp(h.tag,"STAT",4)){
            struct stat st;uint32_t v[3]={0};
            if(fd>=0&&!fstat(fd,&st)){v[0]=st.st_mode;v[1]=st.st_size;v[2]=st.st_mtime;}
            if(fd>=0)close(fd);
            if(transfer("STAT",4,1)||transfer(v,sizeof(v),1))return 1;
        }else{
            if(fd<0||memcmp(h.tag,"RECV",4)||download(fd,1))return failure();
            close(fd);
        }
    }
    return 0;
}
// The phone kernel has no devtmpfs. Only use kernel-exported evdev numbers.
static int ev_open(int dir,int index){
    char path[80],name[24],text[40];
    snprintf(name,sizeof(name),"event%d",index);
    snprintf(path,sizeof(path),"/sys/class/input/%s/dev",name);
    int sys=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if(sys<0)return -1;
    ssize_t len=read(sys,text,sizeof(text)-1);
    close(sys);
    if(len<=0)return -1;
    text[len]=0;
    unsigned minor_id;int end=0;
    if(sscanf(text,"13:%6u%n",&minor_id,&end)!=1 || end+1!=len || text[end]!='\n' ||
       minor_id>=1048576 || (minor_id<256 && (minor_id<64 || minor_id>95)))return -1;
    dev_t dev=makedev(13,minor_id);
    if(mknodat(dir,name,S_IFCHR|0600,dev) && errno!=EEXIST)return -1;
    struct stat st;
    if(fstatat(dir,name,&st,AT_SYMLINK_NOFOLLOW)||!S_ISCHR(st.st_mode)||st.st_rdev!=dev)return -1;
    int fd=openat(dir,name,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
    if(fd<0)return -1;
    int version;
    if(fstat(fd,&st)||!S_ISCHR(st.st_mode)||st.st_rdev!=dev||ioctl(fd,EVIOCGVERSION,&version)<0){
        close(fd);return -1;
    }
    return fd;
}
static int describe_ev(int fd,int id){
    struct input_id dev;
    struct input_absinfo x,y,slot;
    if(ioctl(fd,EVIOCGID,&dev)<0)return -1;
    unsigned char bits[(ABS_CNT+7)/8]={0};
    if(ioctl(fd,EVIOCGBIT(EV_ABS,sizeof(bits)),bits)<0)return -1;
    // EVIOCGABS may return zeros for unsupported axes on ABS devices.
#define HAS_AXIS(a) (bits[(a)/8] & (1u<<((a)%8)))
    int mt=HAS_AXIS(ABS_MT_POSITION_X) && HAS_AXIS(ABS_MT_POSITION_Y) &&
           ioctl(fd,EVIOCGABS(ABS_MT_POSITION_X),&x)==0 &&
           ioctl(fd,EVIOCGABS(ABS_MT_POSITION_Y),&y)==0;
    int slots=HAS_AXIS(ABS_MT_SLOT) && ioctl(fd,EVIOCGABS(ABS_MT_SLOT),&slot)==0;
#undef HAS_AXIS
    char summary[160]={0};
    if(mt)snprintf(summary,sizeof(summary)," x=%d:%d y=%d:%d",x.minimum,x.maximum,y.minimum,y.maximum);
    if(slots)snprintf(summary+strlen(summary),sizeof(summary)-strlen(summary),
                      " slot=%d:%d",slot.minimum,slot.maximum);
    return dprintf(1,"/dev/input/event%d bus=%04x vendor=%04x product=%04x mt_xy=%d%s\n",
                   id,dev.bustype,dev.vendor,dev.product,mt,summary);
}
static int events(unsigned limit,int select_id,int inventory,int reports){
    struct pollfd f[129]={{.fd=0,.events=POLLIN}};
    int index[129],n=1,rc=-1;
    if(mkdir("/dev/input",0700)&&errno!=EEXIST)return -1;
    int dir=open("/dev/input",O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
    if(dir<0)return -1;
    for(int i=0;i<128;i++){
        if(select_id>=0 && select_id!=i)continue;
        int fd=ev_open(dir,i);
        if(fd>=0){index[n]=i;f[n++]=(struct pollfd){fd,POLLIN,0};}
    }
    close(dir);
    if(n==1)return -1;
    if(inventory){
        for(int i=1;i<n;i++)if(describe_ev(f[i].fd,index[i])<0)goto done;
        rc=0;goto done;
    }
    for(;;){
        int ready=poll(f,n,30000);
        if(ready<0 && errno==EINTR)continue;
        if(ready<0)break;
        if(!ready||f[0].revents){rc=limit?-1:0;break;}
        for(int i=1;i<n;i++)if(f[i].revents){
            struct input_event ev;
            ssize_t bytes=read(f[i].fd,&ev,sizeof(ev));
            if(bytes<0 && (errno==EINTR || errno==EAGAIN))continue;
            if(bytes!=sizeof(ev))goto done;
            if(dprintf(1,"[%ld.%06ld] /dev/input/event%d: %04x %04x %08x\n",ev.time.tv_sec,ev.time.tv_usec,index[i],ev.type,ev.code,(unsigned)ev.value)<0)goto done;
            if(ev.type==EV_SYN && ev.code==SYN_DROPPED){
                dprintf(1,"capture incomplete: SYN_DROPPED event%d\n",index[i]);
                goto done;
            }
            if(limit && (!reports || (ev.type==EV_SYN && ev.code==SYN_REPORT)) &&
               !--limit){rc=0;goto done;}
        }
    }
done:
    for(int i=1;i<n;i++)close(f[i].fd);
    return rc;
}
/* Fixed schema; never export argv, environment or arbitrary proc files. */
static int process_snapshot(void){
    DIR *proc=opendir("/proc");
    unsigned seen=0, rows=0, missed=0;
    int rc=-1;
    if(!proc)return -1;
    if(dprintf(1,"PID PPID STATE THREADS COMM\n")<0)goto out;
    for(;;){
        errno=0;
        struct dirent *ent=readdir(proc);
        if(!ent){if(errno)goto out;break;}
        size_t n=strspn(ent->d_name,"0123456789");
        if(!n||n>10||ent->d_name[n])continue;
        if(seen==4096){
            rc=dprintf(1,"TRUNCATED rows=%u skipped=%u\n",rows,missed);
            goto out;
        }
        seen++;
        int dir=openat(dirfd(proc),ent->d_name,O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
        if(dir<0){missed++;continue;}
        int fd=openat(dir,"status",O_NOFOLLOW|O_CLOEXEC|O_RDONLY);
        close(dir);
        if(fd<0){missed++;continue;}
        FILE *f=fdopen(fd,"r");
        if(!f){close(fd);missed++;continue;}
        char line[512],name[64]={0},state=0;
        unsigned pid=0,ppid=0,threads=0,fields=0;
        while(fgets(line,sizeof(line),f)){
            if(!strchr(line,'\n'))break;
            if(!strncmp(line,"Name:\t",6)){
                size_t len=strcspn(line+6,"\n");
                if(!len||len>=sizeof(name))break;
                for(size_t i=0;i<len;i++){
                    unsigned char c=line[6+i];
                    name[i]=(c>32&&c<127)?c:'_';
                }
                fields|=1;
            }else if(sscanf(line,"Pid: %u",&pid)==1)fields|=2;
            else if(sscanf(line,"PPid: %u",&ppid)==1)fields|=4;
            else if(sscanf(line,"State: %c",&state)==1)fields|=8;
            else if(sscanf(line,"Threads: %u",&threads)==1)fields|=16;
            if(fields==31)break;
        }
        fclose(f);
        char id[16];snprintf(id,sizeof(id),"%u",pid);
        if(fields!=31||!threads||strcmp(id,ent->d_name)||state<=32||state>=127){missed++;continue;}
        if(dprintf(1,"%u %u %c %u %s\n",pid,ppid,state,threads,name)<0)goto out;
        rows++;
    }
    if(rows)rc=dprintf(1,"END rows=%u skipped=%u\n",rows,missed);
out:
    closedir(proc);
    return rc;
}
static int command(const char *cmd){
    if(!strcmp(cmd,"ps"))return process_snapshot();
    if(!strcmp(cmd,"uname")||!strcmp(cmd,"uname -a")){
        struct utsname u;if(uname(&u))return -1;
        if(!strcmp(cmd,"uname"))return dprintf(1,"%s\n",u.sysname);
        return dprintf(1,"%s %s %s %s %s\n",u.sysname,u.nodename,u.release,u.version,u.machine);
    }
    if(!strcmp(cmd,"dmesg")){
        static char log[1024*1024];int n=klogctl(3,log,sizeof(log));
        return n<0?-1:transfer(log,n,1);
    }
    if(!strcmp(cmd,"getevent"))return events(0,-1,0,0);
    if(!strcmp(cmd,"getevent -p"))return events(0,-1,1,0);
    /* Count complete report boundaries rather than individual axis changes.
     * Require a single source so another device cannot close this frame. */
    if(!strncmp(cmd,"getevent --reports ",19)){
        unsigned count,id;
        char exact[64];
        if(sscanf(cmd+19,"%5u /dev/input/event%3u",&count,&id)!=2 ||
           !count || count>65535 || id>=128)return -1;
        snprintf(exact,sizeof(exact),"getevent --reports %u /dev/input/event%u",count,id);
        if(strcmp(exact,cmd))return -1;
        return events(count,(int)id,0,1);
    }
    if(!strncmp(cmd,"getevent -c ",12)){
        unsigned count=0;int end=0;
        if(sscanf(cmd+12,"%5u%n",&count,&end)==1 && count && count<=65535){
            const char *tail=cmd+12+end;
            if(!*tail)return events(count,-1,0,0);
            unsigned id;
            if(sscanf(tail," /dev/input/event%3u",&id)==1 && id<128){
                char exact[64];
                snprintf(exact,sizeof(exact),"getevent -c %u /dev/input/event%u",count,id);
                if(!strcmp(cmd,exact))return events(count,(int)id,0,0);
            }
        }
    }
    if(!strncmp(cmd,"cat ",4)){
        int fd=source(cmd+4);if(fd<0)return -1;
        int rc=download(fd,0);close(fd);return rc;
    }
    return -1;
}
int main(int argc,char **argv){
    if(argc!=2||prctl(PR_SET_NO_NEW_PRIVS,1,0,0,0))return 1;
    umask(077);alarm(300);
    if(!strcmp(argv[1],"sync:"))return sync_service();
    if(strncmp(argv[1],"shell:",6))return 1;
    if(argv[1][6]){
        if(command(argv[1]+6)>=0)return 0;
        dprintf(1,"denied or unavailable\n");return 1;
    }
    char line[512];
    while(dprintf(1,"diag> ")>=0){
        size_t n=0;
        for(;;){char c;if(transfer(&c,1,0))return 0;
            if(c=='\n'||c=='\r')break;
            if(!c||n==sizeof(line)-1)return 1;
            line[n++]=c;
        }
        line[n]=0;if(!strcmp(line,"exit"))break;
        if(n&&command(line)<0)dprintf(1,"denied or unavailable\n");
    }
    return 0;
}
