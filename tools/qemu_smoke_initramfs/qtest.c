#include <stdio.h>
#include <unistd.h>
int main(void)
{
    const char msg[] = "QTEST_CHILD_EXEC_OK pid=child\n";
    ssize_t r = write(1, msg, sizeof(msg) - 1);
    (void)r;
    return 42;
}
