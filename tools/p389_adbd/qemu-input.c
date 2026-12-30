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
int main(void){
    struct stat st;
    if(getpid()==1 || stat("/sys/class/udc/dummy_udc.0",&st))return 3;
    int fd=open("/dev/uinput",O_WRONLY|O_CLOEXEC);CHECK(fd);
    CHECK(ioctl(fd,UI_SET_EVBIT,EV_ABS));
    struct uinput_user_dev u={.name="C93-QEMU-SYNTHETIC",.id={.bustype=BUS_VIRTUAL}};
    for(int i=ABS_MT_POSITION_X;i<=ABS_MT_POSITION_Y;i++){
        CHECK(ioctl(fd,UI_SET_ABSBIT,i));u.absmax[i]=2400;
    }
    if(write(fd,&u,sizeof(u))!=sizeof(u))return 4;
    CHECK(ioctl(fd,UI_DEV_CREATE));
    for(int i=0;i<100;i++){
        usleep(200000);
        emit(fd,EV_ABS,ABS_MT_POSITION_X,320+i);
        emit(fd,EV_ABS,ABS_MT_POSITION_Y,1200+i);
        emit(fd,EV_SYN,SYN_REPORT,0);
    }
    close(fd);return 0;
}
