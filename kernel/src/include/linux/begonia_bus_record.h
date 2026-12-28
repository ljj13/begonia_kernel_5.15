/* SPDX-License-Identifier: GPL-2.0 */
#ifndef BEGONIA_BUS_RECORD_H
#define BEGONIA_BUS_RECORD_H
#include <linux/compiler_attributes.h>
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
enum e71_lane { E71_SETUP, E71_TRIM, E71_SPI, E71_PMU, E71_OUTCOME, E71_LANES };
/* Single ID_ONLY SPI5.0 client, synchronous reset and trim transactions. */
void begonia_bus_attempt(unsigned int attempt);
unsigned int begonia_bus_current(void);
void begonia_bus_record(enum e71_lane lane, const char *fmt, ...) __printf(2, 3);
#endif
#endif
