#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-only
"""Replay the actual passive touch handler with simulated input-core slot state."""
import os
from pathlib import Path
import subprocess
import tempfile

SOURCE = Path(__file__).resolve().parents[2] / 'kernel/src/drivers/input/touchscreen/begonia_touch_diag.c'

STUB = r'''
#include <assert.h>
#include <linux/input.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdlib.h>
#define BEGONIA_TOUCH_TRAIL_MAX 4
#define spin_lock_irqsave(lock, flags) ((flags) = 0)
#define spin_unlock_irqrestore(lock, flags) ((void)(flags))
#define input_close_device(h) ((void)(h))
#define input_unregister_handle(h) ((void)(h))
#define kfree(h) ((void)(h))
typedef int spinlock_t;
struct input_mt_slot { int abs[ABS_CNT]; };
struct input_mt { int num_slots; struct input_mt_slot slots[2]; };
struct input_dev { struct input_mt *mt; };
struct input_handle { struct input_dev *dev; };
#define input_mt_get_value(s, code) ((s)->abs[code])
#define input_mt_is_active(s) (input_mt_get_value(s, ABS_MT_TRACKING_ID) >= 0)
struct begonia_touch_diag_info {
    bool touching, have_coord;
    int last_x, last_y, trail_count, trail_x[4], trail_y[4];
    int event_count, point_count, down_count, up_count;
};
'''

REPLAY = r'''
int main(void)
{
    struct input_mt mt = { .num_slots = 2 };
    struct input_dev dev = { .mt = &mt };
    struct input_handle h = { &dev }, other = { &dev };
    int *a = mt.slots[0].abs, *b = mt.slots[1].abs;
    struct begonia_touch_diag_info *p = &btd.info;
    btd.handle = &h;
    btd_reset_touch_locked();
    a[ABS_MT_TRACKING_ID] = -1;
    b[ABS_MT_TRACKING_ID] = 0;
    btd_event(&h, EV_KEY, BTN_TOUCH, 1);
    btd_event(&h, EV_SYN, SYN_REPORT, 0); /* zero axes may both be suppressed */
    assert(p->point_count == 1 && p->have_coord && !p->last_x && !p->last_y);
    a[ABS_MT_TRACKING_ID] = 1;
    a[ABS_MT_POSITION_X] = 120;
    b[ABS_MT_POSITION_Y] = 400;
    btd_event(&h, EV_ABS, ABS_MT_POSITION_X, 120);
    btd_event(&h, EV_ABS, ABS_MT_POSITION_Y, 400);
    assert(!p->last_x && !p->last_y); /* no partial update */
    btd_event(&h, EV_SYN, SYN_REPORT, 0);
    assert(p->point_count == 2 && !p->last_x && p->last_y == 400);
    assert(p->trail_x[1] == 0 && p->trail_y[1] == 400);
    btd_event(&other, EV_KEY, BTN_TOUCH, 0);
    btd_disconnect(&other);
    assert(p->touching && p->point_count == 2);
    b[ABS_MT_TRACKING_ID] = -1;
    btd_event(&h, EV_SYN, SYN_REPORT, 0); /* remaining finger didn't move */
    assert(p->point_count == 3 && p->last_x == 120 && p->last_y == 0);
    a[ABS_MT_TRACKING_ID] = -1;
    btd_event(&h, EV_SYN, SYN_REPORT, 0);
    assert(p->point_count == 3); /* no stale point despite BTN_TOUCH */
    btd_event(&h, EV_KEY, BTN_TOUCH, 0);
    btd_event(&h, EV_SYN, SYN_REPORT, 0);
    assert(p->up_count == 1 && !p->touching && p->last_x == 120);
    btd_disconnect(&h);
    assert(!btd.handle && !p->have_coord && !p->trail_count);
    dev.mt = NULL; /* legacy non-slot devices */
    btd.handle = &h;
    btd_event(&h, EV_KEY, BTN_TOUCH, 1);
    btd_event(&h, EV_ABS, ABS_MT_POSITION_X, 7);
    btd_event(&h, EV_ABS, ABS_MT_POSITION_Y, 18);
    btd_event(&h, EV_SYN, SYN_REPORT, 0);
    assert(p->point_count == 1 && p->last_x == 7 && p->last_y == 18);
    return 0;
}
'''


def test_touch_slots():
    source = SOURCE.read_text(encoding='utf-8')

    def section(start, end):
        pos = source.index(start)
        return source[pos:source.index(end, pos)]

    code = '\n'.join([
        STUB, section('struct begonia_touch_ctx {', 'static DEFINE_SPINLOCK'),
        'static struct begonia_touch_ctx btd;',
        section('static void btd_reset_touch_locked', 'void begonia_touch_diag_set_driver'),
        section('static void btd_trail_add_locked', 'static bool btd_match'),
        section('static void btd_disconnect', 'static const struct input_device_id'), REPLAY,
    ])
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / 'replay'
        subprocess.run([os.getenv('CC', 'cc'), '-std=gnu11', '-Wall', '-Wextra', '-Werror',
                        '-x', 'c', '-', '-o', exe], input=code, text=True, check=True)
        subprocess.run([exe], check=True)


if __name__ == '__main__':
    test_touch_slots()
    print('PASS: type-B slot coherence, release, handle isolation, legacy input')
