// SPDX-License-Identifier: Apache-2.0
#include <sys/random.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <unistd.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "sysdeps.h"
#include "adb.h"
#include "adb_auth.h"
#undef close
#undef socketpair
#include <mincrypt/rsa.h>
#include <mincrypt/sha.h>
static RSAPublicKey trusted;
void adb_auth_init(void) {
    FILE *f = fopen("/etc/diag-host.adbpub", "re");
    struct stat st;
    if (!f || fstat(fileno(f), &st) || !S_ISREG(st.st_mode) || st.st_uid ||
        (st.st_mode & 022) || st.st_size != sizeof(trusted) ||
        fread(&trusted, sizeof(trusted), 1, f) != 1 || trusted.len != RSANUMWORDS ||
        trusted.exponent != 65537) exit(78);
    fclose(f);
}
int adb_auth_generate_token(void *token, size_t size) {
    if (size != SHA_DIGEST_SIZE || getrandom(token, size, 0) != size) exit(74);
    return size;
}
int adb_auth_verify(void *token, void *sig, int len) {
    return len == RSANUMBYTES && RSA_verify(&trusted, sig, len, token, SHA_DIGEST_SIZE);
}
void adb_auth_confirm_key(unsigned char *key, size_t len, atransport *t) {
    kick_transport(t); /* Never enroll a host through USB. */
}
int service_to_fd(const char *name) {
    int sv[2];
#ifdef DIAG_FAST_LAB
    /* AOSP only dispatches OPEN after authentication. No command interpreter. */
    if (!strcmp(name,"reboot:") || !strcmp(name,"reboot:bootloader")) {
        const char request = name[7] ? 'B' : 'R';
        if (getppid()!=1 || socketpair(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC,0,sv)) return -1;
        close(sv[1]);
        if (send(3,&request,1,MSG_DONTWAIT|MSG_NOSIGNAL)!=1) {
            close(sv[0]);return -1;
        }
        return sv[0];
    }
#endif
    if (strncmp(name,"shell:",6) && strcmp(name,"sync:")) return -1;
    if (socketpair(AF_UNIX, SOCK_STREAM|SOCK_CLOEXEC, 0, sv)) return -1;
    pid_t pid=fork();
    if (!pid) {
        if (dup2(sv[1],0)<0 || dup2(sv[1],1)<0 || dup2(sv[1],2)<0) _exit(126);
        if (close_range(3,~0u,0)) _exit(126);
        execl("/bin/diag-service","diag-service",name,(char*)0);
        _exit(127);
    }
    close(sv[1]);
    if (pid<0) {close(sv[0]);return -1;}
    return sv[0];
}
#include <stdarg.h>
int __android_log_print(int prio, const char *tag, const char *fmt, ...) {
    va_list args;
    if (prio < 5) return 0;
    va_start(args,fmt);
    int rc=vfprintf(stderr,fmt,args);
    va_end(args);
    return rc;
}
