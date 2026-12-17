#ifndef _SHIM_LINUX_KERNEL_H
#define _SHIM_LINUX_KERNEL_H
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdarg.h>
#define __maybe_unused __attribute__((unused))
#define ARRAY_SIZE(x) (sizeof(x) / sizeof((x)[0]))
#define be32_to_cpu(x) __builtin_bswap32((uint32_t)(x))
#define cpu_to_be32(x) __builtin_bswap32((uint32_t)(x))
#endif