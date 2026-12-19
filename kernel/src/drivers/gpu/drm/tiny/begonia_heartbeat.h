/* SPDX-License-Identifier: GPL-2.0-only */
/*
 * P3-E.6.2 low-dependency heartbeat display for the Begonia LK framebuffer.
 * Called by begonia_fbtest_init() only after simpledrm registered fbdev.
 */
#ifndef _DRM_TINY_BEGONIA_HEARTBEAT_H_
#define _DRM_TINY_BEGONIA_HEARTBEAT_H_

#include <linux/compiler_types.h>
#include <linux/types.h>

struct drm_device;

#ifdef CONFIG_BEGONIA_HEARTBEAT
bool begonia_heartbeat_init(struct drm_device *dev, void __iomem *screen_base,
			    unsigned int pitch, u32 format,
			    unsigned int width, unsigned int height);
void begonia_heartbeat_fini(struct drm_device *dev);
#else
static inline bool begonia_heartbeat_init(struct drm_device *dev,
					  void __iomem *screen_base,
					  unsigned int pitch, u32 format,
					  unsigned int width,
					  unsigned int height)
{
	return false;
}

static inline void begonia_heartbeat_fini(struct drm_device *dev)
{
}
#endif /* CONFIG_BEGONIA_HEARTBEAT */

#endif /* _DRM_TINY_BEGONIA_HEARTBEAT_H_ */
