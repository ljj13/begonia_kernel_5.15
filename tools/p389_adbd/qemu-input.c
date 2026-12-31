// SPDX-License-Identifier: Apache-2.0
// QEMU-only virtual touchscreen. Never part of a device ramdisk.
#include <fcntl.h>
#include <linux/uinput.h>
#include <stdio.h>
#include <unistd.h>
#include <sys/stat.h>
#include <stdlib.h>
#define CHECK(x) do { if ((x)<0) {perror(#x);exit(1);} } while(0)
static void emit(int fd,int type,int code,int value){
    struct input_event ev={.type=type,.code=code,.value=value};
    if(write(fd,&ev,sizeof(ev))!=sizeof(ev))exit(2);
}
int main(int argc,char **argv){
    int multi=argc==2 && argv[1][0]=='2';
    struct stat st;
    if(getpid()==1 || stat("/sys/class/udc/dummy_udc.0",&st))return 3;
    int fd=open("/dev/uinput",O_WRONLY|O_CLOEXEC);CHECK(fd);
    CHECK(ioctl(fd,UI_SET_EVBIT,EV_ABS));
    struct uinput_user_dev u={.name="C93-QEMU-SYNTHETIC",.id={.bustype=BUS_VIRTUAL}};
    if(multi){
        CHECK(ioctl(fd,UI_SET_ABSBIT,ABS_MT_SLOT));u.absmax[ABS_MT_SLOT]=1;
        CHECK(ioctl(fd,UI_SET_ABSBIT,ABS_MT_TRACKING_ID));u.absmax[ABS_MT_TRACKING_ID]=65535;
    }
    for(int i=ABS_MT_POSITION_X;i<=ABS_MT_POSITION_Y;i++){
        CHECK(ioctl(fd,UI_SET_ABSBIT,i));u.absmax[i]=2400;
    }
    if(write(fd,&u,sizeof(u))!=sizeof(u))return 4;
    CHECK(ioctl(fd,UI_DEV_CREATE));
    if(multi){
        sleep(5);
        for(int slot=0;slot<2;slot++){
            emit(fd,EV_ABS,ABS_MT_SLOT,slot);
            emit(fd,EV_ABS,ABS_MT_TRACKING_ID,10+slot);
            emit(fd,EV_ABS,ABS_MT_POSITION_X,350+slot);
            emit(fd,EV_ABS,ABS_MT_POSITION_Y,800+slot);
        }
        emit(fd,EV_SYN,SYN_REPORT,0);
        emit(fd,EV_ABS,ABS_MT_POSITION_X,420);
        emit(fd,EV_SYN,SYN_REPORT,0);
        emit(fd,EV_ABS,ABS_MT_TRACKING_ID,-1);
        emit(fd,EV_ABS,ABS_MT_SLOT,0);
        emit(fd,EV_ABS,ABS_MT_TRACKING_ID,-1);
        emit(fd,EV_SYN,SYN_REPORT,0);
        sleep(10);return 0;
    }
    for(int i=0;i<100;i++){
        usleep(200000);
        emit(fd,EV_ABS,ABS_MT_POSITION_X,320+i);
        emit(fd,EV_ABS,ABS_MT_POSITION_Y,1200+i);
        emit(fd,EV_SYN,SYN_REPORT,0);
    }
    close(fd);return 0;
}
