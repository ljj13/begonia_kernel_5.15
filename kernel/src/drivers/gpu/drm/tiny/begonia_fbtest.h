/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * Begonia MT6785 LK-handoff framebuffer visual bring-up test.
 *
 * Hooks used by drivers/gpu/drm/tiny/simpledrm.c.  The implementation is an
 * optional built-in diagnostic; it is not a display driver and does not touch
 * the MMSYS/OVL/RDMA/DSI hardware.
 */
#ifndef _DRM_TINY_BEGONIA_FBTEST_H_
#define _DRM_TINY_BEGONIA_FBTEST_H_

#include <linux/compiler_types.h>
#include <linux/types.h>

struct drm_device;

#ifdef CONFIG_DRM_SIMPLEDRM_BEGONIA_FBTEST

void begonia_fbtest_init(struct drm_device *dev, void __iomem *screen_base,
			 unsigned int pitch, u32 format,
			 unsigned int width, unsigned int height);
void begonia_fbtest_fini(struct drm_device *dev);

#else

static inline void begonia_fbtest_init(struct drm_device *dev,
				       void __iomem *screen_base,
				       unsigned int pitch, u32 format,
				       unsigned int width, unsigned int height)
{
}

static inline void begonia_fbtest_fini(struct drm_device *dev)
{
}

#endif /* CONFIG_DRM_SIMPLEDRM_BEGONIA_FBTEST */

#endif /* _DRM_TINY_BEGONIA_FBTEST_H_ */
