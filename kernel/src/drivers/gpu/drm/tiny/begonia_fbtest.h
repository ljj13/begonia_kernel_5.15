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

/*
 * Paint surface shared by the P3-E.2 self-test and the optional P3-E.6.2
 * heartbeat.  It is either the native LK scanout memory (hw, in its fourcc)
 * or simpledrm's fbdev shadow buffer.  The ABGR8888 conversion is the one
 * already verified on device by the self-test.
 */
struct begonia_fb_canvas {
	unsigned int width;
	unsigned int height;
	unsigned int pitch;
	u32 format;
	void __iomem *hw;	/* direct native-format scanout memory */
	u8 *shadow;		/* fbdev shadow, XRGB8888/ARGB8888 */
};

void begonia_fb_canvas_fill_rect(struct begonia_fb_canvas *c,
				 unsigned int x, unsigned int y,
				 unsigned int w, unsigned int h,
				 u8 r, u8 g, u8 b);

void begonia_fbtest_init(struct drm_device *dev, void __iomem *screen_base,
			 unsigned int pitch, u32 format,
			 unsigned int width, unsigned int height);
void begonia_fbtest_fini(struct drm_device *dev);


#ifdef CONFIG_BEGONIA_DASH2
bool begonia_dash2_init(struct drm_device *dev, void __iomem *screen_base,
			unsigned int scan_pitch, u32 scan_format,
			unsigned int scan_width, unsigned int scan_height);
void begonia_dash2_fini(struct drm_device *dev);
#else
static inline bool begonia_dash2_init(struct drm_device *dev, void __iomem *screen_base,
				      unsigned int scan_pitch, u32 scan_format,
				      unsigned int scan_width, unsigned int scan_height)
{
	return false;
}
static inline void begonia_dash2_fini(struct drm_device *dev) { }
#endif

#ifdef CONFIG_BEGONIA_BOOT_UI
/*
 * Called from begonia_fbtest_init() before the legacy self-test starts.
 * Returns true when fbtest must leave the framebuffer alone: either the
 * dashboard is active, or an existing userspace DRM master owns the device.
 */
bool begonia_boot_ui_init(struct drm_device *dev);
void begonia_boot_ui_fini(struct drm_device *dev);
#else
static inline bool begonia_boot_ui_init(struct drm_device *dev)
{
	return false;
}

static inline void begonia_boot_ui_fini(struct drm_device *dev)
{
}
#endif /* CONFIG_BEGONIA_BOOT_UI */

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
