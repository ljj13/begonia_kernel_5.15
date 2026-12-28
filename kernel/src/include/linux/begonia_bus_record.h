/* SPDX-License-Identifier: GPL-2.0 */
#ifndef BEGONIA_BUS_RECORD_H
#define BEGONIA_BUS_RECORD_H
#include <linux/compiler_attributes.h>
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
enum e71_lane { E71_PAD, E71_SPI, E71_PMU, E71_LANES };
void begonia_bus_record(enum e71_lane lane, const char *fmt, ...) __printf(2, 3);
#endif
#endif
