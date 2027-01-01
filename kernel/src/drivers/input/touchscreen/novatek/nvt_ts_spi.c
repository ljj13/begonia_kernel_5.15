// SPDX-License-Identifier: GPL-2.0-only
/*
 * Novatek NVT-ts SPI touchscreen driver (NT36672A family)
 *
 * Ported for the Xiaomi Redmi Note 8 Pro (begonia, MT6785, GKI 5.15) from
 * the vendor 4.14 driver drivers/input/touchscreen/NT36672A/nt36xxx*.c.
 *
 * The touch MCU is identified over SPI, then panel firmware is parsed from
 * a Novatek .bin container and downloaded into volatile SRAM through the
 * bootloader command protocol.  No NOR flash erase/program command, MP/NV
 * calibration write or persistent firmware upgrade is implemented.
 *
 * The vendor DT splits configuration and transport: the root ts_novatek
 * carries Novatek properties and the child of the MTK SPI controller is
 * "xiaomi,spi-for-tp".  Only a real spi_driver is registered.  The SPI core
 * binds that child once; probe then resolves the unbound vendor root as a
 * read-only configuration source.  There is no platform_driver fallback
 * borrowing an spi_device and no second controller instance.
 */

#include <linux/begonia_bus_record.h>
#include <crypto/sha2.h>
#include <linux/begonia_panel.h>
#include <linux/delay.h>
#include <linux/device.h>
#include <linux/atomic.h>
#include <linux/err.h>
#include <linux/firmware.h>
#include <linux/gpio.h>
#include <linux/input.h>
#include <linux/input/mt.h>
#include <linux/irq.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/of.h>
#include <linux/of_gpio.h>
#include <linux/pinctrl/consumer.h>
#include <linux/platform_device.h>
#include <linux/regulator/consumer.h>
#include <linux/slab.h>
#include <linux/spi/spi.h>
#include <linux/begonia_touch_diag.h>
#include <linux/string.h>
#include <linux/sysfs.h>
#include <linux/workqueue.h>

#ifdef CONFIG_BEGONIA_NVT_SPLIT
#include "nvt_ts_protocol.h"
#include "nvt_split.h"
#ifdef CONFIG_BEGONIA_NVT_PAD_AUDIT
#include <linux/begonia_spi5_pad.h>
#endif
#endif

#define NVT_DRV_NAME		"nvt_ts_spi"
#define NVT_PLATFORM_NAME	"nvt_ts_vendor"
#define NVT_TS_NAME		"NVTCapacitiveTouchScreen"
#define NVT_LOG_PREFIX		"NOVATEK-TOUCH: "

#define NVT_DEFAULT_MAX_X	1080
#define NVT_DEFAULT_MAX_Y	2340
#define NVT_MAX_FINGERS		10
#define NVT_MAX_CFG		8
#define NVT_FW_NAME_LEN		128
#define NVT_MAX_PARTS		40

/* Vendor used a 63 KiB payload per SPI write; the +1 is the command byte. */
#define NVT_TRANSFER_LEN	(63 * 1024)
#define NVT_XFER_BUF_LEN	(NVT_TRANSFER_LEN + 2)
#define NVT_POINT_DATA_LEN	65

#define NVT_FLASH_SECTOR_SIZE	0x1000
#define NVT_FLASH_END_FLAG_LEN	3
#define NVT_MAX_FW_SIZE		(16 * 1024 * 1024)

/* NT36672A register map, from vendor nt36xxx_mem_map.h. */
#define NVT_EVENT_BUF_ADDR		0x21C00
#define NVT_BOOT_RDY_ADDR		0x3F10D
#define NVT_ILM_LENGTH_ADDR		0x3F118
#define NVT_DLM_LENGTH_ADDR		0x3F130
#define NVT_ILM_DES_ADDR		0x3F128
#define NVT_DLM_DES_ADDR		0x3F12C
#define NVT_G_ILM_CHECKSUM_ADDR		0x3F100
#define NVT_G_DLM_CHECKSUM_ADDR		0x3F104
#define NVT_R_ILM_CHECKSUM_ADDR		0x3F120
#define NVT_BLD_CRC_EN_ADDR		0x3F30E

#define NVT_ENG_RST_ADDR		0x7FFF80
#define NVT_CMD_SET_PAGE		0xFF
#define NVT_CMD_SET_BOOT_READY		0x01
#define NVT_CMD_BOOT_READY_BIT		0x01
#define NVT_CMD_POR_CD_VALUE		0xA0

/* Event-map indices within the page at NVT_EVENT_BUF_ADDR. */
#define NVT_EVENT_HOST_CMD		0x50
#define NVT_EVENT_RESET_COMPLETE	0x60
#define NVT_EVENT_FWINFO		0x78
#define NVT_EVENT_PROJECTID		0x9A

#define NVT_RESET_STATE_INIT		0xA0
#define NVT_RESET_STATE_MAX		0xAF

/* Firmware loader validation, from vendor nt36xxx_fw_update.c. */
#define NVT_ILM_DLM_NUM			2

/* Module parameters, read-only after load. */
static char *fw_name;
module_param(fw_name, charp, 0444);
MODULE_PARM_DESC(fw_name, "Direct firmware filename override (default: DT config)");

static int fw_cfg_index = -1;
module_param(fw_cfg_index, int, 0444);
MODULE_PARM_DESC(fw_cfg_index, "DT novatek,cfg_N index to load; -1 selects first/config override");

static bool auto_update = true;
module_param(auto_update, bool, 0444);
MODULE_PARM_DESC(auto_update, "Download panel firmware into SRAM after probe (default: true)");

static uint fw_delay_ms = 14000;
module_param(fw_delay_ms, uint, 0444);
MODULE_PARM_DESC(fw_delay_ms, "Delay before the boot firmware download, in milliseconds");

struct nvt_cfg {
	u8 tp_vendor;
	u8 display_maker;
	char fw_name[NVT_FW_NAME_LEN];
};

struct nvt_part {
	char name[12];
	u32 bin_addr;
	u32 sram_addr;
	u32 size;
	u32 crc;
};

struct nvt_fw_pkg {
	struct device *dev;
	const struct firmware *fw;
	struct nvt_part *parts;
	unsigned int nr_parts;
	size_t need_write_size;
};

struct nvt_ts_data {
	struct device *dev;
	struct spi_device *spi;
	struct input_dev *input_dev;
	struct nvt_wire wire;
#ifdef CONFIG_BEGONIA_NVT_SPLIT
	struct nvt_split split;
#endif

	struct mutex lock;
	struct workqueue_struct *fw_wq;
	struct delayed_work fw_work;
#ifdef CONFIG_BEGONIA_E72_PANEL
	unsigned int panel_waits;
#endif
	bool removing;
	bool suspended;
	int park_error;
	bool fw_loaded;
	bool irq_masked;
	bool first_input_delivered;
	bool contacts_live;
	int irq;
	unsigned long irq_flags;

	bool strict_vendor;
	int reset_gpio;
	int irq_gpio;
	struct regulator *vddi;
	struct regulator *avdd;
	struct pinctrl *pinctrl;
	struct pinctrl_state *pinctrl_active;
	struct pinctrl_state *pinctrl_suspend;

	u32 swrst_addr;
	u32 rd_fast_addr;
	u32 spi_max_freq;
	u32 abs_x_max;
	u32 abs_y_max;
	unsigned int max_fingers;

	unsigned int nr_cfg;
	struct nvt_cfg cfg[NVT_MAX_CFG];
#ifdef CONFIG_BEGONIA_E72_PANEL
	u8 measured_panel[BEGONIA_LOCKDOWN_SIZE];
#endif
	int cfg_index;
	char fw_name[NVT_FW_NAME_LEN];

	u8 chip_id[6];
	u8 probe_trim[6];
	bool trim_pinned;
	bool chip_id_valid;
	unsigned int id_attempts;
	u16 project_id;
	u8 fw_ver;
	u8 fw_type;
	u8 x_num;
	u8 y_num;

	u8 *tx_buf;
	u8 *rx_buf;
};

static inline u32 nvt_le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) |
	       ((u32)p[3] << 24);
}

/* One callback invocation is one SPI message. Retry/short checks are shared. */
static int nvt_spi_transfer_once(void *ctx, const u8 *tx, u8 *rx,
				 unsigned int len, unsigned int *actual)
{
	struct nvt_ts_data *ts = ctx;
#ifdef CONFIG_BEGONIA_NVT_SPLIT
	int ret = nvt_split_sync(&ts->split, tx, rx, len, actual, false);

	begonia_touch_diag_note_xfer(rx != NULL, ret, len, *actual);
	return ret;
#else
	struct spi_message msg;
	struct spi_transfer xfer;
	int ret;

	memset(&xfer, 0, sizeof(xfer));
	xfer.tx_buf = tx;
	xfer.rx_buf = rx;
	xfer.len = len;
	xfer.bits_per_word = 8;
	spi_message_init(&msg);
	spi_message_add_tail(&xfer, &msg);
	ret = spi_sync(ts->spi, &msg);
	*actual = msg.actual_length;
	if (!ret)
		ret = msg.status;
	/*
	 * One invocation is one bounded SPI message. Record it on the task
	 * ladder (T08) and in the runtime counters; rx != NULL marks a read.
	 * No retry happens here: nvt_transport_xfer owns the fixed retry cap.
	 */
	begonia_touch_diag_note_xfer(rx != NULL, ret, len, msg.actual_length);
	return ret;
#endif
}

/* All SPI helpers below must be called with ts->lock held. */
#ifndef CONFIG_BEGONIA_NVT_SPLIT
static int nvt_spi_xfer_locked(struct nvt_ts_data *ts, const u8 *tx, u8 *rx,
			       size_t len)
{
	return nvt_transport_xfer(&ts->wire.ops, tx, rx, len);
}

#endif

static int nvt_write_locked(struct nvt_ts_data *ts, const u8 *buf, u16 len)
{
	if (len < 2 || len > NVT_TRANSFER_LEN + 1)
		return -EINVAL;
	return nvt_wire_write(&ts->wire, buf, len);
}

static int nvt_read_locked(struct nvt_ts_data *ts, u8 *buf, u16 len)
{
	if (len < 2 || len > NVT_TRANSFER_LEN)
		return -EINVAL;
	return nvt_wire_read(&ts->wire, buf, len);
}

static int nvt_set_page_locked(struct nvt_ts_data *ts, u32 addr)
{
	u8 buf[4] = { 0 };

	buf[0] = NVT_CMD_SET_PAGE;
	buf[1] = (addr >> 15) & 0xFF;
	buf[2] = (addr >> 7) & 0xFF;
	return nvt_write_locked(ts, buf, 3);
}

static int nvt_write_addr_locked(struct nvt_ts_data *ts, u32 addr, u8 data)
{
	u8 buf[2];
	int ret;

	ret = nvt_set_page_locked(ts, addr);
	if (ret)
		return ret;
	buf[0] = addr & 0x7F;
	buf[1] = data;
	return nvt_write_locked(ts, buf, 2);
}

static int nvt_bootloader_reset_locked(struct nvt_ts_data *ts)
{
	int ret;

	ret = nvt_write_addr_locked(ts, ts->swrst_addr, 0x69);
	if (ret)
		return ret;
	if (IS_ENABLED(CONFIG_BEGONIA_NVT_SPLIT))
		msleep(20);
	else
		mdelay(5);
	if (ts->rd_fast_addr)
		ret = nvt_write_addr_locked(ts, ts->rd_fast_addr, 0x00);
	return ret;
}

static int nvt_eng_reset_locked(struct nvt_ts_data *ts)
{
	int ret;

	ret = nvt_write_addr_locked(ts, NVT_ENG_RST_ADDR, 0x5A);
	mdelay(1);
	return ret;
}

static int nvt_bld_crc_enable_locked(struct nvt_ts_data *ts)
{
	u8 buf[2] = { 0 };
	int ret;

	ret = nvt_set_page_locked(ts, NVT_BLD_CRC_EN_ADDR);
	if (ret)
		return ret;
	buf[0] = NVT_BLD_CRC_EN_ADDR & 0x7F;
	buf[1] = 0xFF;
	ret = nvt_read_locked(ts, buf, 2);
	if (ret)
		return ret;
	buf[0] = NVT_BLD_CRC_EN_ADDR & 0x7F;
	buf[1] |= 0x80;
	return nvt_write_locked(ts, buf, 2);
}

static int nvt_fw_crc_enable_locked(struct nvt_ts_data *ts)
{
	u8 buf[2];
	int ret;

	ret = nvt_set_page_locked(ts, NVT_EVENT_BUF_ADDR);
	if (ret)
		return ret;
	buf[0] = NVT_EVENT_RESET_COMPLETE & 0x7F;
	buf[1] = 0x00;
	ret = nvt_write_locked(ts, buf, 2);
	if (ret)
		return ret;
	buf[0] = NVT_EVENT_HOST_CMD & 0x7F;
	buf[1] = 0xAE;
	return nvt_write_locked(ts, buf, 2);
}

static int nvt_boot_ready_locked(struct nvt_ts_data *ts)
{
	int ret;

	ret = nvt_write_addr_locked(ts, NVT_BOOT_RDY_ADDR,
				    NVT_CMD_BOOT_READY_BIT);
	mdelay(5);
	/* NT36672A has hw_crc=1: vendor does not clear BOOT_RDY or write POR_CD. */
	return ret;
}

static int nvt_check_reset_state_locked(struct nvt_ts_data *ts, u8 wanted)
{
	u8 buf[8];
	int retry = 0;
	int retry_max = (wanted == NVT_RESET_STATE_INIT) ? 10 : 50;
	int ret;

	ret = nvt_set_page_locked(ts, NVT_EVENT_BUF_ADDR |
				  NVT_EVENT_RESET_COMPLETE);
	if (ret)
		return ret;
	for (;;) {
		memset(buf, 0, sizeof(buf));
		buf[0] = NVT_EVENT_RESET_COMPLETE;
		ret = nvt_read_locked(ts, buf, 6);
		if (ret)
			return ret;
		if (buf[1] >= wanted && buf[1] <= NVT_RESET_STATE_MAX)
			return 0;
		retry++;
		if (retry > retry_max) {
			dev_err(ts->dev,
				NVT_LOG_PREFIX "reset wait timeout wanted=0x%02x state=0x%02x (%02x %02x %02x %02x)\n",
				wanted, buf[1], buf[2], buf[3], buf[4],
				buf[5]);
			return -ETIMEDOUT;
		}
		usleep_range(10000, 10000);
	}
}

/* Read one 128-byte-page value at a bootloader CRC register address. */
static int nvt_bld_crc_bank_locked(struct nvt_ts_data *ts, u32 des_addr,
				    u32 sram_addr, u32 length_addr, u32 size,
				    u32 crc_addr, u32 crc)
{
	u8 buf[6];
	int ret;

	ret = nvt_set_page_locked(ts, des_addr);
	if (ret)
		return ret;

	memset(buf, 0, sizeof(buf));
	buf[0] = des_addr & 0x7F;
	buf[1] = sram_addr & 0xFF;
	buf[2] = (sram_addr >> 8) & 0xFF;
	buf[3] = (sram_addr >> 16) & 0xFF;
	ret = nvt_write_locked(ts, buf, 4);
	if (ret)
		return ret;

	memset(buf, 0, sizeof(buf));
	buf[0] = length_addr & 0x7F;
	buf[1] = size & 0xFF;
	buf[2] = (size >> 8) & 0xFF;
	/* hw_crc=1: vendor writes command + two length bytes. */
	ret = nvt_write_locked(ts, buf, 3);
	if (ret)
		return ret;

	memset(buf, 0, sizeof(buf));
	buf[0] = crc_addr & 0x7F;
	buf[1] = crc & 0xFF;
	buf[2] = (crc >> 8) & 0xFF;
	buf[3] = (crc >> 16) & 0xFF;
	buf[4] = (crc >> 24) & 0xFF;
	return nvt_write_locked(ts, buf, 5);
}

static int nvt_set_bld_hw_crc_locked(struct nvt_ts_data *ts,
				     const struct nvt_fw_pkg *pkg)
{
	int ret;

	ret = nvt_bld_crc_bank_locked(ts, NVT_ILM_DES_ADDR,
				      pkg->parts[0].sram_addr, NVT_ILM_LENGTH_ADDR,
				      pkg->parts[0].size, NVT_G_ILM_CHECKSUM_ADDR,
				      pkg->parts[0].crc);
	if (ret)
		return ret;
	return nvt_bld_crc_bank_locked(ts, NVT_DLM_DES_ADDR,
				       pkg->parts[1].sram_addr,
				       NVT_DLM_LENGTH_ADDR,
				       pkg->parts[1].size,
				       NVT_G_DLM_CHECKSUM_ADDR,
				       pkg->parts[1].crc);
}

/* Parse a raw Novatek .bin file without writing any device state. */
static int nvt_fw_parse(struct nvt_fw_pkg *pkg, const struct firmware *fw)
{
	const u8 *data = fw->data;
	size_t fwsize = fw->size;
	size_t total_sectors, sector, pos, ver_off;
	u32 header_end;
	unsigned int info_sec_num = 0, ovly_info, ovly_sec_num, nr, list;
	u32 dlm_bin_addr = 0;
	struct nvt_part *parts;
	bool found = false;

	pkg->fw = fw;
	if (!data || fwsize < 0x40 || fwsize > NVT_MAX_FW_SIZE)
		return -EINVAL;

	header_end = nvt_le32(data);
	if (header_end < 0x30 || header_end > fwsize)
		return -EINVAL;
	for (pos = 0x30; pos < header_end; pos += 0x10) {
		info_sec_num++;
		if (info_sec_num > NVT_MAX_PARTS)
			return -EINVAL;
	}
	ovly_info = (data[0x28] & 0x10) >> 4;
	ovly_sec_num = ovly_info ? (data[0x28] & 0x0F) : 0;
	nr = NVT_ILM_DLM_NUM + ovly_sec_num + info_sec_num;
	if (nr < NVT_ILM_DLM_NUM || nr > NVT_MAX_PARTS)
		return -EINVAL;

	/* The vendor firmware ends on a sector whose last 3 bytes are NVT/MOD. */
	total_sectors = fwsize / NVT_FLASH_SECTOR_SIZE;
	for (sector = total_sectors; sector > 0; sector--) {
		pos = sector * NVT_FLASH_SECTOR_SIZE - NVT_FLASH_END_FLAG_LEN;
		if (!memcmp(data + pos, "NVT", NVT_FLASH_END_FLAG_LEN) ||
		    !memcmp(data + pos, "MOD", NVT_FLASH_END_FLAG_LEN)) {
			pkg->need_write_size = sector * NVT_FLASH_SECTOR_SIZE;
			found = true;
			break;
		}
	}
	if (!found) {
		dev_err(pkg->dev,
			NVT_LOG_PREFIX "firmware end flag NVT/MOD not found in %zu-byte image\n",
			fwsize);
		return -EINVAL;
	}
	if (pkg->need_write_size <= NVT_FLASH_SECTOR_SIZE) {
		dev_err(pkg->dev,
			NVT_LOG_PREFIX "firmware image too short for version sector (%zu bytes)\n",
			pkg->need_write_size);
		return -EINVAL;
	}
	ver_off = pkg->need_write_size - NVT_FLASH_SECTOR_SIZE;
	if (ver_off + 1 >= fwsize || data[ver_off] + data[ver_off + 1] != 0xFF) {
		dev_err(pkg->dev,
			NVT_LOG_PREFIX "bad firmware version marker at 0x%zx: %02x/%02x\n",
			ver_off, data[ver_off], data[ver_off + 1]);
		return -ENOEXEC;
	}

	parts = kcalloc(nr, sizeof(*parts), GFP_KERNEL);
	if (!parts)
		return -ENOMEM;
	pkg->parts = parts;
	pkg->nr_parts = nr;

	for (list = 0; list < nr; list++) {
		struct nvt_part *p = &parts[list];
		u32 dpos = 0;

		if (list < NVT_ILM_DLM_NUM) {
			p->bin_addr = nvt_le32(data + list * 12);
			p->sram_addr = nvt_le32(data + 4 + list * 12);
			p->size = nvt_le32(data + 8 + list * 12);
			p->crc = nvt_le32(data + 0x18 + list * 4);
			if (list == 0)
				strscpy(p->name, "ILM", sizeof(p->name));
			else
				strscpy(p->name, "DLM", sizeof(p->name));
			if (list == 0) {
				/* ILM first; DLM bin address needed for overlays. */
				dlm_bin_addr = 0;
			}
		} else if (list < NVT_ILM_DLM_NUM + info_sec_num) {
			dpos = 0x30 + 0x10 * (list - NVT_ILM_DLM_NUM);
			if (dpos > fwsize || fwsize - dpos < 16)
				goto bad_header;
			p->sram_addr = nvt_le32(data + dpos);
			p->size = nvt_le32(data + dpos + 4);
			p->bin_addr = nvt_le32(data + dpos + 8);
			p->crc = nvt_le32(data + dpos + 12);
			if (!p->bin_addr && p->size)
				strscpy(p->name, "Header", sizeof(p->name));
			else
				snprintf(p->name, sizeof(p->name), "Info-%u",
					 list - NVT_ILM_DLM_NUM);
		} else {
			dpos = dlm_bin_addr +
			       0x10 * (list - NVT_ILM_DLM_NUM - info_sec_num);
			if (dpos > fwsize || fwsize - dpos < 16)
				goto bad_header;
			p->sram_addr = nvt_le32(data + dpos);
			p->size = nvt_le32(data + dpos + 4);
			p->bin_addr = nvt_le32(data + dpos + 8);
			p->crc = nvt_le32(data + dpos + 12);
			snprintf(p->name, sizeof(p->name), "Overlay-%u",
				 list - NVT_ILM_DLM_NUM - info_sec_num);
		}

		/* DLM raw header lives in the DLM info area; capture after list 1. */
		if (list == 1)
			dlm_bin_addr = p->bin_addr;

		/* Reserved partitions have size 0 and no backing bytes. */
		if (!p->size)
			continue;
		/*
		 * The bootloader write appends one byte beyond the partition
		 * size (vendor quirk), so require at least size + 1 bytes.
		 */
		if ((size_t)p->bin_addr >= fwsize ||
		    (size_t)p->size >= fwsize - (size_t)p->bin_addr) {
			dev_err(pkg->dev,
				NVT_LOG_PREFIX "partition %s range 0x%x+0x%x exceeds firmware size 0x%zx\n",
				p->name, p->bin_addr, p->size, fwsize);
			goto bad_header;
		}
		dev_dbg(pkg->dev,
			NVT_LOG_PREFIX "part[%u] %s sram=0x%06x bin=0x%06x size=0x%x crc=0x%08x\n",
			list, p->name, p->sram_addr, p->bin_addr, p->size,
			p->crc);
	}
	return 0;

bad_header:
	kfree(parts);
	pkg->parts = NULL;
	pkg->nr_parts = 0;
	return -EINVAL;
}

static void nvt_fw_pkg_release(struct nvt_fw_pkg *pkg)
{
	if (pkg->fw)
		release_firmware(pkg->fw);
	kfree(pkg->parts);
	memset(pkg, 0, sizeof(*pkg));
}

static inline bool nvt_panel_current(struct nvt_ts_data *ts)
{
#ifdef CONFIG_BEGONIA_E72_PANEL
	u8 now[BEGONIA_LOCKDOWN_SIZE];

	return !begonia_panel_get_lockdown(now, sizeof(now)) &&
		!memcmp(now, ts->measured_panel, sizeof(now));
#else
	return true;
#endif
}

static int nvt_write_sram_locked(struct nvt_ts_data *ts, const u8 *fwdata,
				 u32 sram_addr, u32 size, u32 bin_addr)
{
	int ret;
#ifdef CONFIG_BEGONIA_NVT_SPLIT
	u32 cap = nvt_split_limit(&ts->split);
	unsigned int actual;

	if (!cap)
		return -EMSGSIZE;
#else
	u8 *tx = ts->tx_buf;
	u32 cap = NVT_TRANSFER_LEN;
#endif

	while (size) {
		u32 len = min_t(u32, size, cap);

		/* A previous SPI message may have spanned panel unprepare. */
		if (!nvt_panel_current(ts))
			return -ESTALE;
#ifdef CONFIG_BEGONIA_NVT_SPLIT
		ret = nvt_split_sram(&ts->split, sram_addr, fwdata + bin_addr,
				     len, &actual);
		begonia_touch_diag_note_xfer(false, ret, len + 4, actual);
#else
		ret = nvt_set_page_locked(ts, sram_addr);
		if (ret)
			return ret;
		memset(tx, 0, len + 1);
		tx[0] = (sram_addr & 0x7F) | 0x80;
		memcpy(tx + 1, fwdata + bin_addr, len);
		ret = nvt_spi_xfer_locked(ts, tx, NULL, (size_t)len + 1);
#endif
		if (ret)
			return ret;
		sram_addr += len;
		bin_addr += len;
		size -= len;
	}
	return 0;
}

static int nvt_write_firmware_locked(struct nvt_ts_data *ts,
				     const struct nvt_fw_pkg *pkg)
{
	unsigned int list;
	int ret;

	for (list = 0; list < pkg->nr_parts; list++) {
		const struct nvt_part *p = &pkg->parts[list];
		u32 size;

		if (!p->size)
			continue;
		/* Vendor writes one extra byte after each partition. */
		size = p->size + 1;
		if (size < p->size || (size_t)p->bin_addr + size > pkg->fw->size)
			return -EINVAL;
		ret = nvt_write_sram_locked(ts, pkg->fw->data, p->sram_addr,
					    size, p->bin_addr);
		if (ret) {
			dev_err(ts->dev,
				NVT_LOG_PREFIX "SRAM write failed for %s at sram=0x%06x: %d\n",
				p->name, p->sram_addr, ret);
			return ret;
		}
	}
	return 0;
}

static int nvt_download_firmware_locked(struct nvt_ts_data *ts,
					const struct nvt_fw_pkg *pkg)
{
	int retry;
	int ret;

#ifdef CONFIG_BEGONIA_NVT_SPLIT
	unsigned int i;

	if (!nvt_split_limit(&ts->split))
		return -EMSGSIZE;
	for (i = 0; i < pkg->nr_parts; i++) {
		const struct nvt_part *part = &pkg->parts[i];

		if (part->size && nvt_split_region(part->sram_addr, part->size))
			return -ERANGE;
	}
#endif
	for (retry = 0; retry < 3; retry++) {
		/* Firmware lookup, retry backoff, reset and transfer can each
		 * span panel unprepare. Stale evidence is not a bus retry.
		 */
		if (!nvt_panel_current(ts))
			return -ESTALE;
		dev_info(ts->dev,
			 NVT_LOG_PREFIX "firmware download attempt %d: %s (%zu bytes, %u partitions)\n",
			 retry + 1, ts->fw_name, pkg->fw->size,
			 pkg->nr_parts);
		ret = nvt_bootloader_reset_locked(ts);
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_write_firmware_locked(ts, pkg);
		if (ret == -ESTALE)
			return ret;
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_set_bld_hw_crc_locked(ts, pkg);
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_bld_crc_enable_locked(ts);
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_fw_crc_enable_locked(ts);
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_boot_ready_locked(ts);
		if (ret)
			goto fail;
		if (!nvt_panel_current(ts))
			return -ESTALE;
		ret = nvt_check_reset_state_locked(ts, NVT_RESET_STATE_INIT);
		if (!ret)
			return nvt_panel_current(ts) ? 0 : -ESTALE;
fail:
		dev_err(ts->dev,
			NVT_LOG_PREFIX "firmware download attempt %d failed: %d\n",
			retry + 1, ret);
		if (retry < 2)
			msleep(20);
	}
	return ret ?: -EIO;
}

static int nvt_read_pid_locked(struct nvt_ts_data *ts, u16 *pid)
{
	u8 buf[3] = { NVT_EVENT_PROJECTID };
	int ret, restore;

	ret = nvt_set_page_locked(ts, NVT_EVENT_BUF_ADDR | NVT_EVENT_PROJECTID);
	if (!ret)
		ret = nvt_read_locked(ts, buf, sizeof(buf));
	/* A failed page selection may also have reached the controller. */
	restore = nvt_set_page_locked(ts, NVT_EVENT_BUF_ADDR);
	if (ret || restore)
		return ret ?: restore;
	*pid = ((u16)buf[2] << 8) | buf[1];
	return 0;
}

static int nvt_get_fw_info_locked(struct nvt_ts_data *ts)
{
	u8 buf[64];
	u16 pid;
	u8 fw_ver = 0, fw_type = 0, x_num = 0, y_num = 0;
	u32 x_max = NVT_DEFAULT_MAX_X, y_max = NVT_DEFAULT_MAX_Y;
	int retry = 0;
	int ret;

	ret = nvt_set_page_locked(ts, 0x1F600);
	if (ret)
		return ret;
	memset(buf, 0, sizeof(buf));
	buf[0] = 0x4E;
	ret = nvt_read_locked(ts, buf, 7);
	if (ret)
		return ret;
	dev_info(ts->dev,
		 NVT_LOG_PREFIX "chip id after fw: %02x %02x %02x %02x %02x %02x\n",
		 buf[1], buf[2], buf[3], buf[4], buf[5], buf[6]);

	if (memcmp(buf + 1, ts->chip_id, sizeof(ts->chip_id)))
		return -ENODEV;

	for (;;) {
		ret = nvt_set_page_locked(ts, NVT_EVENT_BUF_ADDR |
					  NVT_EVENT_FWINFO);
		if (ret)
			return ret;
		memset(buf, 0, sizeof(buf));
		buf[0] = NVT_EVENT_FWINFO;
		ret = nvt_read_locked(ts, buf, 17);
		if (ret)
			return ret;
		fw_ver = buf[1];
		x_num = buf[3];
		y_num = buf[4];
		x_max = ((u32)buf[5] << 8) | buf[6];
		y_max = ((u32)buf[7] << 8) | buf[8];
		fw_type = buf[14];
		if ((u8)(buf[1] + buf[2]) == 0xFF)
			break;
		if (retry >= 3) {
			dev_err(ts->dev,
				NVT_LOG_PREFIX "firmware info broken: ver=0x%02x complement=0x%02x\n",
				buf[1], buf[2]);
			return -EIO;
		}
		retry++;
		msleep(10);
	}

	/* Published input ranges must agree with the active image. */
	if (x_max != ts->abs_x_max || y_max != ts->abs_y_max ||
	    !x_num || !y_num || fw_ver != 0x1a + ts->cfg_index)
		return -EIO;
	ret = nvt_read_pid_locked(ts, &pid);
	if (ret)
		return ret;
	if (!nvt_panel_current(ts))
		return -ESTALE;
	ts->project_id = pid;
	ts->fw_ver = fw_ver;
	ts->fw_type = fw_type;
	ts->x_num = x_num;
	ts->y_num = y_num;
	dev_info(ts->dev,
		 NVT_LOG_PREFIX "firmware active: name=%s ver=0x%02x type=0x%02x sensors=%ux%u resolution=%ux%u\n",
		 ts->fw_name, ts->fw_ver, ts->fw_type, ts->x_num, ts->y_num,
		 ts->abs_x_max, ts->abs_y_max);
	return 0;
}

static int nvt_id_reset_cb(void *ctx)
{
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
	struct nvt_ts_data *ts = ctx;

	begonia_bus_attempt(ts->id_attempts + 1);
#endif
	return nvt_bootloader_reset_locked(ctx);
}

static int nvt_id_read_cb(void *ctx, unsigned char id[6])
{
#ifdef CONFIG_BEGONIA_NVT_SPLIT
	struct nvt_ts_data *ts = ctx;
	u8 tx[8] = { 0x4e }, rx[8] = {};
	unsigned int actual;
	int ret;

#ifdef CONFIG_BEGONIA_NVT_PAD_AUDIT
	ret = begonia_spi5_pads(ts->irq_gpio, ts->reset_gpio, ts->id_attempts + 1);
	if (ret) {
		dev_err(&ts->spi->dev, "SPI5_A pre-trim pads rejected: %d\n", ret);
		return ret;
	}
#endif
	/* Only the separately allocated split buffers reach the controller. */
	ret = nvt_split_sync(&ts->split, tx, rx, sizeof(tx), &actual, true);
#ifdef CONFIG_BEGONIA_E6_TRACE
	begonia_e6_trim(ret, actual, actual == 11 ? *ts->split.status : -1,
			 ts->split.id_complete ? ts->split.payload : NULL);
#endif
#ifdef CONFIG_BEGONIA_NVT_PAD_AUDIT
	if (ts->split.id_complete)
		dev_info(&ts->spi->dev, "SPI5_A trim rc=%d len=%u status=%02x id=%6phN\n",
			 ret, actual, *ts->split.status, ts->split.payload);
	else
		dev_info(&ts->spi->dev, "SPI5_A trim rc=%d len=%u incomplete\n", ret, actual);
#endif
	begonia_touch_diag_note_xfer(true, ret, 11, actual);
	if (!ret)
		memcpy(id, rx + 2, 6);
	return ret;
#else
	return nvt_wire_read_chip_id(&((struct nvt_ts_data *)ctx)->wire, id);
#endif
}

static void nvt_id_observe_cb(void *ctx, const struct nvt_id_outcome *out)
{
	struct nvt_ts_data *ts = ctx;

	ts->id_attempts = out->attempts;
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
	begonia_bus_record(E71_OUTCOME, "attempt=%u rc=%d result=%s valid=%d\n",
			   out->attempts, out->rc, nvt_id_result_name(out->result), out->valid);
	begonia_bus_attempt(0);
#endif
	if (out->rc)
		dev_err(ts->dev,
			NVT_LOG_PREFIX "chip id attempt %u: %s rc=%d\n",
			out->attempts, nvt_id_result_name(out->result), out->rc);
	else
		dev_info(ts->dev,
			 NVT_LOG_PREFIX "chip trim id: %02x %02x %02x %02x %02x %02x entry=%d\n",
			 out->id[0], out->id[1], out->id[2], out->id[3],
			 out->id[4], out->id[5], out->trim_entry);
	begonia_touch_diag_set_chip_id_ex(out->id, out->valid, out->attempts,
					  out->rc, out->result);
	begonia_touch_diag_set_trim_entry(out->trim_entry);
	/* Task ladder T09: were the six trim-ID bytes actually transferred? */
	if (out->result == NVT_ID_TIMEOUT || out->result == NVT_ID_SHORT_TRANSFER ||
	    out->result == NVT_ID_IO_ERROR) {
		begonia_touch_diag_set_ladder(NVT_LAD_T09_TRIM_ID_READ,
					      NVT_LAD_FAIL,
					      out->rc ? out->rc : -EIO,
					      out->result == NVT_ID_TIMEOUT ?
					      "trim ID SPI transfer timed out" :
					      out->result == NVT_ID_SHORT_TRANSFER ?
					      "trim ID read was short" :
					      "trim ID SPI transfer I/O error");
	} else if (out->result == NVT_ID_RESET_FAILED) {
		begonia_touch_diag_set_ladder(NVT_LAD_T09_TRIM_ID_READ,
					      NVT_LAD_FAIL,
					      out->rc ? out->rc : -EIO,
					      "reset before ID read failed; ID not read");
	} else {
		begonia_touch_diag_set_ladder(NVT_LAD_T09_TRIM_ID_READ,
					      NVT_LAD_PASS, 0,
					      "trim ID bytes read from controller");
	}
	/* Task ladder T10: does the trim ID match a supported chip? */
	if (out->valid)
		begonia_touch_diag_set_ladder(NVT_LAD_T10_CHIP_MATCH,
					      NVT_LAD_PASS, 0,
					      "chip ID matches trim table entry");
	else
		begonia_touch_diag_set_ladder(NVT_LAD_T10_CHIP_MATCH,
					      NVT_LAD_FAIL,
					      out->rc ? out->rc : -ENODEV,
					      out->result == NVT_ID_ALL_FF ?
					      "chip ID rejected: all_ff" :
					      out->result == NVT_ID_ALL_00 ?
					      "chip ID rejected: all_00" :
					      out->result == NVT_ID_INVALID_PATTERN ?
					      "chip ID rejected: invalid_pattern" :
					      out->result == NVT_ID_RESET_FAILED ?
					      "chip ID rejected: reset_failed" :
					      out->result == NVT_ID_TIMEOUT ?
					      "chip ID rejected: timeout" :
					      out->result == NVT_ID_SHORT_TRANSFER ?
					      "chip ID rejected: short_transfer" :
					      "chip ID rejected: io_error");
}

/* Bind subsequent firmware cycles to this probe, not to a board-wide
 * constant. A family mask match alone cannot establish continuity.
 */
static int nvt_trim_continuity(struct nvt_ts_data *ts, const u8 *id)
{
	if (!ts->trim_pinned) {
		memcpy(ts->probe_trim, id, sizeof(ts->probe_trim));
		ts->trim_pinned = true;
		return 0;
	}
	return memcmp(ts->probe_trim, id, sizeof(ts->probe_trim)) ? -ESTALE : 0;
}

static int nvt_identify_chip_locked(struct nvt_ts_data *ts)
{
	const struct nvt_id_provider provider = {
		.ctx = ts,
		.reset = nvt_id_reset_cb,
		.read = nvt_id_read_cb,
		.observe = nvt_id_observe_cb,
	};
	struct nvt_id_outcome outcome;
	int ret;

	ts->chip_id_valid = false;
	memset(ts->chip_id, 0, sizeof(ts->chip_id));
	ts->id_attempts = 0;
	ret = nvt_run_id_check(&provider, NVT_PROTO_ID_ATTEMPTS, &outcome);
	ts->id_attempts = outcome.attempts;
	if (!ret && !outcome.valid)
		ret = -ENODEV;
	if (!ret && nvt_trim_continuity(ts, outcome.id)) {
		dev_err(ts->dev, NVT_LOG_PREFIX "trim changed since probe; refusing firmware\n");
		return -ESTALE;
	}
	if (!ret) {
		memcpy(ts->chip_id, outcome.id, sizeof(ts->chip_id));
		ts->chip_id_valid = true;
	}
	if (!ret)
		dev_info(ts->dev,
			 NVT_LOG_PREFIX "identified NT36672A-family (trim entry %d, hw_crc=1)\n",
			 outcome.trim_entry);
	else
		dev_err(ts->dev,
			NVT_LOG_PREFIX "chip id rejected: reason=%s attempts=%u rc=%d\n",
			nvt_id_result_name(outcome.result), outcome.attempts, ret);
	return ret;
}

static int nvt_check_image(int index, const struct firmware *fw)
{
#if IS_REACHABLE(CONFIG_CRYPTO_LIB_SHA256)
	u8 digest[SHA256_DIGEST_SIZE];

	if (!fw->data || fw->size != 118784)
		return -EINVAL;
	sha256(fw->data, fw->size, digest);
	return nvt_image_match(index, fw->size, digest);
#else
	return -EOPNOTSUPP;
#endif
}

static int nvt_update_firmware_locked(struct nvt_ts_data *ts,
				      const char *name)
{
	struct nvt_fw_pkg pkg;
	const struct firmware *fw = NULL;
	int ret;

	ret = nvt_firmware_gate(ts->chip_id_valid);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
					      NVT_LAD_SKIP, ret,
					      "chip ID not confirmed; request_firmware not called");
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_SKIP, -ENODEV,
					      "chip ID not confirmed; firmware never loaded");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "refusing firmware request %s: chip ID not confirmed (%d)\n",
			name, ret);
		return ret;
	}
	memset(&pkg, 0, sizeof(pkg));
	begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
				      NVT_LAD_RUNNING, 0,
				      "request_firmware called with selected name");
	dev_info(ts->dev, NVT_LOG_PREFIX "requesting firmware %s\n", name);
	ret = request_firmware(&fw, name, ts->dev);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
					      NVT_LAD_FAIL, ret,
					      "request_firmware failed (missing/unreadable?)");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "request_firmware(%s) failed: %d (looked in /vendor/firmware, /lib/firmware)\n",
			name, ret);
		return ret;
	}
	begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
				      NVT_LAD_PASS, 0,
				      "request_firmware returned firmware image");
	dev_info(ts->dev, NVT_LOG_PREFIX "firmware %s loaded: %zu bytes\n",
		 name, fw->size);

	pkg.fw = fw;
	pkg.dev = ts->dev;
	ret = nvt_check_image(ts->cfg_index, fw);
	if (!ret)
		ret = nvt_fw_parse(&pkg, fw);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_FAIL, ret,
					      "firmware digest or container rejected");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "firmware digest or container rejected %s: %d\n",
			name, ret);
		nvt_fw_pkg_release(&pkg);
		return ret;
	}
	dev_info(ts->dev,
		 NVT_LOG_PREFIX "firmware parsed: %u partitions, write size 0x%zx\n",
		 pkg.nr_parts, pkg.need_write_size);

	ret = nvt_download_firmware_locked(ts, &pkg);
	nvt_fw_pkg_release(&pkg);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_FAIL, ret,
					      ret == -ESTALE ? "panel no longer confirmed during SRAM load" :
					      "firmware SRAM download/verify failed");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "firmware SRAM download failed: %d\n", ret);
		return ret;
	}
	dev_info(ts->dev, NVT_LOG_PREFIX "firmware SRAM download complete\n");
	ret = nvt_get_fw_info_locked(ts);
	if (ret)
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_FAIL, ret,
					      "firmware info read failed after SRAM load");
	else
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_PASS, 0,
					      "firmware active in SRAM; info/ID read ok");
	return ret;
}

static int nvt_reset_for_id_locked(struct nvt_ts_data *ts)
{
	int ret;

	begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET, NVT_LAD_RUNNING, 0,
				      ts->reset_gpio >= 0 ?
				      "reset sequence started (GPIO low->high)" :
				      "reset sequence started (software only)");
	begonia_touch_diag_stage_begin(NVT_T11_RESET_ASSERTED,
				       ts->reset_gpio >= 0 ? "reset GPIO sequence" :
				       "software engineering reset");
	if (ts->reset_gpio >= 0) {
		if (ts->strict_vendor) {
			ret = gpio_direction_output(ts->reset_gpio, 0);
			if (ret) {
				begonia_touch_diag_stage_result(NVT_T11_RESET_ASSERTED, ret,
							       "reset direction failed");
				return ret;
			}
		} else {
			gpio_set_value_cansleep(ts->reset_gpio, 0);
		}
		mdelay(5);
	}
	ret = nvt_eng_reset_locked(ts);
	if (ret)
		begonia_touch_diag_note_error(NVT_T11_RESET_ASSERTED, ret,
					     "best-effort engineering reset write failed");
	if (ts->reset_gpio >= 0) {
		gpio_set_value_cansleep(ts->reset_gpio, 1);
		mdelay(10);
		if (ts->strict_vendor && ret) {
			begonia_touch_diag_stage_result(NVT_T11_RESET_ASSERTED, ret,
						       "engineering reset failed");
			begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET, NVT_LAD_FAIL,
						      ret, "reset transfer failed");
			return ret;
		}
		begonia_touch_diag_stage_result(NVT_T11_RESET_ASSERTED, 0,
					       "reset GPIO low then high; ID read follows");
		begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET,
					      NVT_LAD_PASS, 0,
					      ret ? "reset GPIO low->high done; engineering reset write failed (best effort)" :
					      "reset GPIO driven low then high");
		return 0;
	}
	if (ret) {
		begonia_touch_diag_stage_result(NVT_T11_RESET_ASSERTED, ret,
					       "no GPIO and engineering reset failed");
		begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET,
					      NVT_LAD_FAIL, ret,
					      "no reset GPIO and software reset write failed");
		return ret;
	}
	begonia_touch_diag_stage_result(NVT_T11_RESET_ASSERTED, 0,
				       "software engineering reset; no reset GPIO");
	begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET, NVT_LAD_PASS, 0,
				      "software reset only; no reset GPIO");
	return 0;
}

#ifdef CONFIG_BEGONIA_E72_PANEL
/* A bound SPI device may resume before DRM prepares the panel. Only
 * defer a missing measurement, never an identity mismatch or bus error.
 * Requeue the same work so suspend/remove can drain it synchronously.
 */
static int nvt_wait_panel_locked(struct nvt_ts_data *ts)
{
	u8 now[BEGONIA_LOCKDOWN_SIZE];
	int ret;

	lockdep_assert_held(&ts->lock);
	ret = begonia_panel_get_lockdown(now, sizeof(now));
	if (!ret)
		return memcmp(now, ts->measured_panel, sizeof(now)) ? -ESTALE : 0;
	if (ret != -EPROBE_DEFER)
		return ret;
	if (ts->panel_waits >= 50)
		return -ETIMEDOUT;
	if (!queue_delayed_work(ts->fw_wq, &ts->fw_work, msecs_to_jiffies(100)))
		return -EBUSY;
	ts->panel_waits++;
	return -EPROBE_DEFER;
}
#endif

static void nvt_fw_work_fn(struct work_struct *work)
{
	struct nvt_ts_data *ts = container_of(work, struct nvt_ts_data,
					      fw_work.work);
	int ret;

	mutex_lock(&ts->lock);
	if (ts->removing || ts->suspended || !ts->irq_masked || !auto_update)
		goto out_unlock;
	ts->fw_loaded = false;
	ts->chip_id_valid = false;
	ts->first_input_delivered = false;
#ifdef CONFIG_BEGONIA_E72_PANEL
	ret = nvt_wait_panel_locked(ts);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
			ret == -EPROBE_DEFER ? NVT_LAD_RUNNING : NVT_LAD_SKIP, ret,
			ret == -EPROBE_DEFER ? "awaiting live panel; IRQ masked" :
			"panel gate failed; no reset or firmware request");
		goto out_unlock;
	}
#endif
	begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
				      NVT_LAD_RUNNING, 0,
				      "firmware cycle started; awaiting chip-ID gate");
	begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
				      NVT_LAD_RUNNING, 0,
				      "awaiting firmware request and download");
	begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH,
				      NVT_LAD_UNKNOWN, 0,
				      "new firmware cycle; IRQ not yet unmasked");
	begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD,
				      NVT_LAD_UNKNOWN, 0,
				      "new firmware cycle; no coordinate yet");
	begonia_touch_diag_stage_begin(NVT_T12_CHIP_ID_GATED,
				       "fresh reset and ID read before firmware");
	ret = nvt_reset_for_id_locked(ts);
	if (!ret)
		ret = nvt_identify_chip_locked(ts);
	begonia_touch_diag_stage_result(NVT_T12_CHIP_ID_GATED, ret,
				       ret ? "download refused: ID not confirmed" :
				       "fresh ID confirmed before download");
	if (!ret)
		ret = nvt_firmware_gate(ts->chip_id_valid);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
					      NVT_LAD_SKIP, ret,
					      "chip ID not confirmed; request_firmware not called");
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_SKIP, -ENODEV,
					      "chip ID not confirmed; firmware never loaded");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "refusing firmware download: controller not confirmed (%d)\n",
			ret);
		begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
					      "refused by chip-ID gate; no firmware requested");
		goto out_unlock;
	}
	begonia_touch_diag_stage_begin(NVT_T16_FIRMWARE_SRAM,
				       "request, parse and volatile SRAM download");
	ret = nvt_update_firmware_locked(ts, ts->fw_name);
#ifdef CONFIG_BEGONIA_E72_PANEL
	if (!ret && !nvt_panel_current(ts))
		ret = -ESTALE;
#endif
	begonia_touch_diag_set_firmware(ts->fw_name, ret);
	begonia_touch_diag_stage_result(NVT_T16_FIRMWARE_SRAM, ret,
					ret ? "firmware request/parse/SRAM/info failed" :
					"volatile SRAM firmware active and info read");
	if (!ret) {
		ts->fw_loaded = true;
		if (ts->irq_masked && !ts->suspended && !ts->removing) {
			enable_irq(ts->irq);
			ts->irq_masked = false;
			begonia_touch_diag_stage_begin(NVT_T17_INPUT_EVENTS,
						       "IRQ unmasked; awaiting real point frame");
			begonia_touch_diag_set_irq(ts->irq, ts->irq_flags,
						   true, true);
			begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ,
						      NVT_LAD_PASS, 0,
						      "threaded IRQ enabled after firmware ready");
			begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH,
						      NVT_LAD_RUNNING, 0,
						      "IRQ unmasked; awaiting first touch frame");
			begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD,
						      NVT_LAD_RUNNING, 0,
						      "IRQ unmasked; awaiting in-range coordinate");
			dev_info(ts->dev,
				 NVT_LOG_PREFIX "firmware ready, touch irq %d enabled\n",
				 ts->irq);
		}
	} else {
		begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ,
					      NVT_LAD_RUNNING, 0,
					      "IRQ acquired but remains masked; firmware not ready");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "firmware init failed (%d); touch irq remains masked\n",
			ret);
	}
out_unlock:
	mutex_unlock(&ts->lock);
}

static void nvt_sink_slot(void *ctx, unsigned int slot)
{
	input_mt_slot(ctx, slot);
}

static void nvt_sink_slot_state(void *ctx, unsigned int active)
{
	input_mt_report_slot_state(ctx, MT_TOOL_FINGER, active);
}

static void nvt_sink_abs(void *ctx, unsigned int code, unsigned int value)
{
	unsigned int abs_code;

	switch (code) {
	case NVT_TOUCH_ABS_X: abs_code = ABS_MT_POSITION_X; break;
	case NVT_TOUCH_ABS_Y: abs_code = ABS_MT_POSITION_Y; break;
	case NVT_TOUCH_ABS_TOUCH_MAJOR: abs_code = ABS_MT_TOUCH_MAJOR; break;
	default: abs_code = ABS_MT_PRESSURE; break;
	}
	input_report_abs(ctx, abs_code, value);
}

static void nvt_sink_key(void *ctx, unsigned int code, unsigned int value)
{
	input_report_key(ctx, code == NVT_TOUCH_KEY_BTN_TOUCH ? BTN_TOUCH : code,
			 value);
}

static void nvt_sink_sync(void *ctx)
{
	input_sync(ctx);
}

static void nvt_cancel_contacts_locked(struct nvt_ts_data *ts)
{
	unsigned int i;

	lockdep_assert_held(&ts->lock);
	if (!ts->contacts_live)
		return;
	for (i = 0; i < ts->max_fingers; i++) {
		input_mt_slot(ts->input_dev, i);
		input_mt_report_slot_state(ts->input_dev, MT_TOOL_FINGER, false);
	}
	input_report_key(ts->input_dev, BTN_TOUCH, false);
	input_sync(ts->input_dev);
	ts->contacts_live = false;
}

static irqreturn_t nvt_ts_irq_thread(int irq, void *data)
{
	struct nvt_ts_data *ts = data;
	u8 point_data[NVT_POINT_DATA_LEN + 1];
	const struct nvt_input_sink sink = {
		.ctx = ts->input_dev,
		.slot = nvt_sink_slot,
		.slot_state = nvt_sink_slot_state,
		.report_abs = nvt_sink_abs,
		.key = nvt_sink_key,
		.sync = nvt_sink_sync,
	};
	struct nvt_touch_frame frame;
	int ret;
	int points;

	mutex_lock(&ts->lock);
	if (irq != ts->irq || ts->irq_masked || !ts->chip_id_valid ||
	    !ts->fw_loaded || ts->suspended || ts->removing)
		goto out_unlock;

	memset(point_data, 0, sizeof(point_data));
	ret = nvt_read_locked(ts, point_data, sizeof(point_data));
	if (ret) {
		begonia_touch_diag_note_error(NVT_T17_INPUT_EVENTS, ret,
					     "interrupt point read failed");
		dev_err_ratelimited(ts->dev,
				    NVT_LOG_PREFIX "interrupt SPI read failed: %d\n",
				    ret);
		goto lost_frame;
	}
	ret = nvt_decode_irq(point_data, sizeof(point_data), ts->max_fingers,
			       ts->abs_x_max, ts->abs_y_max, &frame);
	if (ret < 0) {
		/* ret < 0 here means decode rejected; byte count is the frame size. */
		begonia_touch_diag_note_frame(point_data, sizeof(point_data),
					      ret, 0, 0, 0);
		begonia_touch_diag_note_error(NVT_T17_INPUT_EVENTS, ret,
					     "point frame decode rejected");
		goto lost_frame;
	}
	points = ret;
	/*
	 * Latch T16/T17 only after the decoded frame was actually accepted by
	 * the input sink.  Record a rejected emit as an error instead.
	 */
	ret = nvt_touch_emit(&frame, &sink, ts->max_fingers);
	if (ret) {
		begonia_touch_diag_note_frame(point_data, sizeof(point_data),
					      ret, 0, 0, 0);
		begonia_touch_diag_note_error(NVT_T17_INPUT_EVENTS, ret,
					     "touch frame emit to evdev failed");
		goto lost_frame;
	}
	begonia_touch_diag_note_frame(point_data, sizeof(point_data),
				      points, (unsigned int)points,
				      points > 0 ? frame.point[0].x : 0U,
				      points > 0 ? frame.point[0].y : 0U);
	ts->contacts_live = points > 0;
	if (points > 0 && !ts->first_input_delivered) {
		ts->first_input_delivered = true;
		begonia_touch_diag_stage_result(NVT_T17_INPUT_EVENTS, 0,
					       "contact submitted to input core");
	}
	goto out_unlock;

lost_frame:
	/* A dropped final IRQ may be the last edge until the next gesture.
	 * End the previous contacts once. Do not manufacture a decoded frame
	 * or mark a first input success on this error path. A transient error
	 * can consequently split a gesture in the experimental transport.
	 */
	if (IS_ENABLED(CONFIG_BEGONIA_NVT_SPLIT))
		nvt_cancel_contacts_locked(ts);
out_unlock:
	mutex_unlock(&ts->lock);
	return IRQ_HANDLED;
}

/* The two normalized pinmux roles are MT6785 GPIO2 (reset), GPIO1 (IRQ).
 * Compare provider-local offsets, never Linux global GPIO numbers.
 */
static int nvt_vendor_gpio(struct device_node *np, const char *name, u32 pin)
{
	struct of_phandle_args args;
	struct device_node *state;
	int ret;

	if (of_property_count_u32_elems(np, name) != 3)
		return -EINVAL;
	ret = of_parse_phandle_with_args(np, name, "#gpio-cells", 0, &args);
	if (ret)
		return ret;
	state = of_parse_phandle(np, "pinctrl-0", 0);
	if (!state || state->parent != args.np || args.args_count != 2 ||
	    args.args[0] != pin || args.args[1] != (pin == 2 ? 0 : 0x2001) ||
	    !of_device_is_available(args.np))
		ret = -EINVAL;
	of_node_put(state);
	of_node_put(args.np);
	return ret;
}

#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
/* Built-in only. A late panel prepare isn't a driver_bound() event.
 * Remember only the SPI transport node, not the separate vendor config
 * node, a failed probe's devres, or a reference to its SPI controller.
 * Lock order: nvt_panel_lock -> csot_lock. Neither held over attach.
 */
static DEFINE_MUTEX(nvt_panel_lock);
static struct device_node *nvt_panel_waiter;
static bool nvt_panel_registered;
static bool nvt_panel_stopped;

static int nvt_panel_read(struct device_node *np, u8 *out, size_t len)
{
	int ret;

	/* Serialize reading and arming against publication: a racing prepare
	 * either supplied the bytes or its notification sees the waiter.
	 */
	mutex_lock(&nvt_panel_lock);
	ret = begonia_panel_get_lockdown(out, len);
	if (ret == -EPROBE_DEFER) {
		if (!nvt_panel_stopped && !nvt_panel_waiter)
			nvt_panel_waiter = of_node_get(np);
	} else if (nvt_panel_waiter == np) {
		/* A normal driver-core retry got here before our work. */
		of_node_put(nvt_panel_waiter);
		nvt_panel_waiter = NULL;
	}
	mutex_unlock(&nvt_panel_lock);
	return ret;
}

static void nvt_panel_attach_work(struct work_struct *work)
{
	u8 bytes[BEGONIA_LOCKDOWN_SIZE];
	struct device_node *np;
	struct device *dev;
	int ret;

	mutex_lock(&nvt_panel_lock);
	if (!nvt_panel_registered || !nvt_panel_waiter ||
	    begonia_panel_get_lockdown(bytes, sizeof(bytes))) {
		mutex_unlock(&nvt_panel_lock);
		return;
	}
	np = nvt_panel_waiter;
	nvt_panel_waiter = NULL;
	mutex_unlock(&nvt_panel_lock);

	/* Consume once even on failure. device_attach locks the device,
	 * skips dead/bound devices, matches on the bus and waits out a
	 * concurrent probe. A fresh probe must re-read live panel bytes.
	 */
	dev = bus_find_device_by_of_node(&spi_bus_type, np);
	if (dev) {
		if (of_device_is_available(np)) {
			ret = device_attach(dev);
			if (ret < 0)
				dev_dbg(dev, "late panel attach: %d\n", ret);
		}
		put_device(dev);
	}
	of_node_put(np);
}

static DECLARE_WORK(nvt_panel_work, nvt_panel_attach_work);

void begonia_nvt_panel_ready(void)
{
	mutex_lock(&nvt_panel_lock);
	if (nvt_panel_registered && nvt_panel_waiter)
		queue_work(system_freezable_wq, &nvt_panel_work);
	mutex_unlock(&nvt_panel_lock);
}

static void nvt_panel_registration(bool registered)
{
	u8 bytes[BEGONIA_LOCKDOWN_SIZE];

	mutex_lock(&nvt_panel_lock);
	nvt_panel_registered = registered;
	if (!registered) {
		nvt_panel_stopped = true;
		of_node_put(nvt_panel_waiter);
		nvt_panel_waiter = NULL;
	} else if (nvt_panel_waiter &&
		   !begonia_panel_get_lockdown(bytes, sizeof(bytes))) {
		/* Cover publication during synchronous spi_register_driver. */
		queue_work(system_freezable_wq, &nvt_panel_work);
	}
	mutex_unlock(&nvt_panel_lock);
	if (!registered)
		cancel_work_sync(&nvt_panel_work);
}
#endif

/* In measured mode /chosen may corroborate, never replace a live read.
 * Otherwise /chosen is a handoff for eight bytes measured by trusted display code.
 * Legacy DT lacks this evidence: no speculative cfg_0 download there.
 */
#ifdef CONFIG_BEGONIA_E72_PANEL
#include "nvt_e72.h"
#endif
static int nvt_match_panel(struct nvt_ts_data *ts, struct device_node *np)
{
	static const char * const names[] = {
		"novatek_nt36672a_g7_fw01.bin",
		"novatek_nt36672a_g7_fw02.bin",
	};
	struct device_node *child;
	const u8 *lockdown;
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	u8 measured[BEGONIA_LOCKDOWN_SIZE];
	int ret;
#endif
	unsigned int seen = 0;
	u32 n;
	int index, len = 0;

	if (!ts->strict_vendor || fw_name || fw_cfg_index != -1 ||
	    of_find_property(np, "novatek,fw-name", NULL) ||
	    of_find_property(np, "novatek,fw-cfg-index", NULL) ||
	    of_property_count_u32_elems(np, "novatek,config-array-size") != 1 ||
	    of_property_read_u32(np, "novatek,config-array-size", &n) || n != 2)
		return -EINVAL;
	/* Reject broken static wiring before arming the late DSI waiter. */
	for_each_available_child_of_node(np, child) {
		const char *name;
		u32 vendor, maker;
		int i;

		if (of_node_name_eq(child, "novatek,cfg_0"))
			i = 0;
		else if (of_node_name_eq(child, "novatek,cfg_1"))
			i = 1;
		else if (!of_find_property(child, "novatek,fw-name", NULL) &&
			 !of_find_property(child, "novatek,tp-vendor", NULL) &&
			 !of_find_property(child, "novatek,display-maker", NULL))
			continue;
		else
			goto bad;
		if ((seen & BIT(i)) ||
		    of_property_count_u32_elems(child, "novatek,tp-vendor") != 1 ||
		    of_property_count_u32_elems(child, "novatek,display-maker") != 1 ||
		    of_property_read_u32(child, "novatek,tp-vendor", &vendor) ||
		    of_property_read_u32(child, "novatek,display-maker", &maker) ||
		    vendor != (i ? 0x46 : 0x53) || maker != (i ? 0x36 : 0x42) ||
		    of_property_count_strings(child, "novatek,fw-name") != 1 ||
		    of_property_read_string(child, "novatek,fw-name", &name) ||
		    strcmp(name, names[i]))
			goto bad;
		seen |= BIT(i);
		ts->cfg[i].tp_vendor = vendor;
		ts->cfg[i].display_maker = maker;
		strscpy(ts->cfg[i].fw_name, name, sizeof(ts->cfg[i].fw_name));
	}
	if (seen != 3)
		return -EINVAL;
#ifdef CONFIG_BEGONIA_E72_PANEL
	{
		int tag_len = 0;
		const u8 *tag = of_get_property(of_chosen, "atag,videolfb", &tag_len);

		/* LK can veto a mismatch but never selects a firmware. */
		if (!nvt_e72_csot(tag, tag_len))
			return -EINVAL;
	}
#endif
	lockdown = of_get_property(of_chosen, "novatek,lockdown-info", &len);
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	if (lockdown ? len != sizeof(measured) :
	    !!of_find_property(of_chosen, "novatek,lockdown-info", NULL))
		return -EINVAL;
	ret = nvt_panel_read(ts->dev->of_node, measured, sizeof(measured));
	if (ret)
		return ret;
	if (lockdown && memcmp(lockdown, measured, sizeof(measured)))
		return -EINVAL;
	lockdown = measured;
	len = sizeof(measured);
#endif
	index = nvt_panel_index(lockdown, len);
	if (index < 0)
		return index;
#ifdef CONFIG_BEGONIA_E72_PANEL
	if (index != 0)
		return -EINVAL;
	memcpy(ts->measured_panel, measured, sizeof(measured));
#endif
	ts->nr_cfg = 2;
	ts->cfg_index = index;
	strscpy(ts->fw_name, names[index], sizeof(ts->fw_name));
	return 0;
bad:
	of_node_put(child);
	return -EINVAL;
}

static int nvt_parse_dt(struct nvt_ts_data *ts, struct device_node *np)
{
	struct device_node *child;
	const char *fw_str;
	const char *sel_reason = NULL;
	u32 val;
	int ret;

	if (ts->strict_vendor) {
		ret = nvt_vendor_gpio(np, "novatek,reset-gpio", 2);
		if (!ret)
			ret = nvt_vendor_gpio(np, "novatek,irq-gpio", 1);
		if (ret)
			return ret;
	}
	ts->reset_gpio = of_get_named_gpio(np, "novatek,reset-gpio", 0);
	if (ts->strict_vendor && !gpio_is_valid(ts->reset_gpio))
		return ts->reset_gpio < 0 ? ts->reset_gpio : -EINVAL;
	if (!gpio_is_valid(ts->reset_gpio)) {
		ts->reset_gpio = of_get_named_gpio(np, "reset-gpios", 0);
		if (!gpio_is_valid(ts->reset_gpio)) {
			dev_warn(ts->dev,
				 NVT_LOG_PREFIX "no reset GPIO; continuing with software resets only\n");
			ts->reset_gpio = -ENOENT;
		}
	}
	ts->irq_gpio = of_get_named_gpio(np, "novatek,irq-gpio", 0);
	if (ts->strict_vendor && !gpio_is_valid(ts->irq_gpio))
		return ts->irq_gpio < 0 ? ts->irq_gpio : -EINVAL;
	if (ts->strict_vendor && ts->irq_gpio == ts->reset_gpio)
		return -EINVAL;
	if (!gpio_is_valid(ts->irq_gpio))
		ts->irq_gpio = -ENOENT;

	ts->swrst_addr = 0x03F0FE;
	if (!of_property_read_u32(np, "novatek,swrst-n8-addr", &val))
		ts->swrst_addr = val;
	ts->rd_fast_addr = 0;
	of_property_read_u32(np, "novatek,spi-rd-fast-addr", &ts->rd_fast_addr);

	ts->spi_max_freq = 5000000;
	of_property_read_u32(np, "spi-max-frequency", &ts->spi_max_freq);
	if (!ts->spi_max_freq)
		ts->spi_max_freq = 5000000;

	ts->abs_x_max = NVT_DEFAULT_MAX_X;
	ts->abs_y_max = NVT_DEFAULT_MAX_Y;
	ts->max_fingers = NVT_MAX_FINGERS;
	of_property_read_u32(np, "novatek,max-x", &ts->abs_x_max);
	of_property_read_u32(np, "novatek,max-y", &ts->abs_y_max);
	if (!of_property_read_u32(np, "novatek,max-fingers", &val)) {
		if (val >= 1 && val <= NVT_MAX_FINGERS)
			ts->max_fingers = val;
	}
	if (!ts->abs_x_max || ts->abs_x_max > 4096 ||
	    !ts->abs_y_max || ts->abs_y_max > 4096) {
		ts->abs_x_max = NVT_DEFAULT_MAX_X;
		ts->abs_y_max = NVT_DEFAULT_MAX_Y;
	}

	if (!IS_ENABLED(CONFIG_BEGONIA_TOUCH_ID_ONLY)) {
		ret = nvt_match_panel(ts, np);
		if (ret == -EPROBE_DEFER)
			sel_reason = "static config valid; awaiting live panel";
		else
			sel_reason = ret ? "missing lockdown or conflicting panel config" :
					   "display lockdown and vendor DT matched";
		begonia_touch_diag_set_fw_selection(ts->fw_name, sel_reason,
						    ret ? -1 : ts->cfg_index, ts->nr_cfg);
		begonia_touch_diag_set_ladder(NVT_LAD_T11_FW_SELECT,
					      ret == -EPROBE_DEFER ? NVT_LAD_RUNNING :
					      ret ? NVT_LAD_FAIL : NVT_LAD_PASS,
					      ret, sel_reason);
		return ret;
	}

	/* Legacy ID_ONLY diagnostics only; this path never requests firmware. */
	for_each_available_child_of_node(np, child) {
		u32 vendor = 0, maker = 0;

		if (of_property_read_string(child, "novatek,fw-name", &fw_str))
			continue;
		if (ts->nr_cfg >= NVT_MAX_CFG)
			break;
		of_property_read_u32(child, "novatek,tp-vendor", &vendor);
		of_property_read_u32(child, "novatek,display-maker", &maker);
		ts->cfg[ts->nr_cfg].tp_vendor = vendor & 0xFF;
		ts->cfg[ts->nr_cfg].display_maker = maker & 0xFF;
		strscpy(ts->cfg[ts->nr_cfg].fw_name, fw_str,
			sizeof(ts->cfg[ts->nr_cfg].fw_name));
		ts->nr_cfg++;
	}

	ts->cfg_index = -1;
	if (!of_property_read_string(np, "novatek,fw-name", &fw_str)) {
		strscpy(ts->fw_name, fw_str, sizeof(ts->fw_name));
		sel_reason = "DT root novatek,fw-name";
	} else if (!of_property_read_u32(np, "novatek,fw-cfg-index", &val)) {
		if (val < ts->nr_cfg) {
			ts->cfg_index = val;
			strscpy(ts->fw_name, ts->cfg[val].fw_name,
				sizeof(ts->fw_name));
			sel_reason = "DT novatek,fw-cfg-index property";
		}
	} else if (ts->nr_cfg) {
		ts->cfg_index = 0;
		strscpy(ts->fw_name, ts->cfg[0].fw_name,
			sizeof(ts->fw_name));
		sel_reason = "DT default first config (cfg_0)";
	}

	if (fw_cfg_index >= 0) {
		if (fw_cfg_index < ts->nr_cfg) {
			ts->cfg_index = fw_cfg_index;
			strscpy(ts->fw_name, ts->cfg[fw_cfg_index].fw_name,
				sizeof(ts->fw_name));
			sel_reason = "module param fw_cfg_index override";
		} else {
			dev_warn(ts->dev,
				 NVT_LOG_PREFIX "fw_cfg_index=%d out of range (DT has %u configs)\n",
				 fw_cfg_index, ts->nr_cfg);
		}
	}
	if (fw_name && *fw_name) {
		strscpy(ts->fw_name, fw_name, sizeof(ts->fw_name));
		ts->cfg_index = -1;
		sel_reason = "module param fw_name override";
	}
	if (!ts->fw_name[0]) {
		begonia_touch_diag_set_fw_selection("", "no name in DT/param",
						    ts->cfg_index, ts->nr_cfg);
		begonia_touch_diag_set_ladder(NVT_LAD_T11_FW_SELECT,
					      NVT_LAD_FAIL, -EINVAL,
					      "no firmware name in DT or fw_name param");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "no firmware name in DT or fw_name parameter\n");
		return -EINVAL;
	}
	begonia_touch_diag_set_fw_selection(ts->fw_name,
					    sel_reason ? sel_reason :
							"unspecified selection",
					    ts->cfg_index, ts->nr_cfg);
	begonia_touch_diag_set_ladder(NVT_LAD_T11_FW_SELECT, NVT_LAD_PASS, 0,
				      sel_reason ? sel_reason :
				      "firmware name selected");

	ret = 0;
	dev_info(ts->dev,
		 NVT_LOG_PREFIX "DT: reset_gpio=%d irq_gpio=%d swrst=0x%06x rd_fast=0x%06x spi_max=%u cfg_count=%u selected_cfg=%d fw=%s\n",
		 ts->reset_gpio, ts->irq_gpio, ts->swrst_addr,
		 ts->rd_fast_addr, ts->spi_max_freq, ts->nr_cfg,
		 ts->cfg_index, ts->fw_name);
	return ret;
}

static void nvt_regulator_action(void *data)
{
	struct regulator *reg = data;

	regulator_disable(reg);
}

static int __maybe_unused nvt_get_regulator(struct nvt_ts_data *ts, const char *name,
			     struct regulator **out)
{
	struct regulator *reg;
	unsigned int which = name[0] == 'v' ? 0U : 1U;
	int microvolt;
	int ret;

	*out = NULL;
	reg = devm_regulator_get_optional(ts->dev, name);
	if (IS_ERR(reg)) {
		ret = PTR_ERR(reg);
		begonia_touch_diag_set_regulator(which, false, false, ret, 0);
		if (ret == -ENODEV)
			return 0;
		if (ret != -EPROBE_DEFER)
			dev_warn(ts->dev,
				 NVT_LOG_PREFIX "optional regulator %s unavailable: %d\n",
				 name, ret);
		return ret;
	}
	ret = regulator_enable(reg);
	if (ret) {
		begonia_touch_diag_set_regulator(which, true, false, ret, 0);
		dev_err(ts->dev, NVT_LOG_PREFIX "regulator %s enable failed: %d\n",
			name, ret);
		return ret;
	}
	ret = devm_add_action_or_reset(ts->dev, nvt_regulator_action, reg);
	if (ret) {
		/* devm_add_action_or_reset already ran the disable action. */
		begonia_touch_diag_set_regulator(which, true, false, ret, 0);
		return ret;
	}
	/* Diagnostic only: read the rail chosen by DT; never sets voltage. */
	microvolt = regulator_get_voltage(reg);
	begonia_touch_diag_set_regulator(which, true, true, 0, microvolt);
	*out = reg;
	return 0;
}

/*
 * The live begonia DT names the touch pin states "pmx_ts_active" and
 * "pmx_ts_suspend", matching the vendor 4.14 driver.  The Linux device core
 * only selects a "default" pinctrl state automatically, so without this the
 * reset/irq pins can remain in their bootloader mux and the engineering
 * reset may never reach the controller.  Keep the lookup optional for
 * mainline-style nodes that rely on "default".
 */
static int nvt_pinctrl_init(struct nvt_ts_data *ts)
{
	int ret;

	ts->pinctrl = devm_pinctrl_get(ts->dev);
	if (IS_ERR_OR_NULL(ts->pinctrl)) {
		ret = ts->pinctrl ? PTR_ERR(ts->pinctrl) : -ENODEV;
		ts->pinctrl = NULL;
		begonia_touch_diag_set_pinctrl(false, false, false);
		if (!ts->strict_vendor && (ret == -ENODEV || ret == -ENOENT)) {
			begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
						      NVT_LAD_SKIP, 0,
						      "no vendor pinctrl states; core default only");
			return 0;
		}
		begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
					      NVT_LAD_FAIL, ret,
					      "devm_pinctrl_get failed");
		return ret;
	}

	ts->pinctrl_active = pinctrl_lookup_state(ts->pinctrl,
						  "pmx_ts_active");
	if (IS_ERR_OR_NULL(ts->pinctrl_active)) {
		ret = ts->pinctrl_active ? PTR_ERR(ts->pinctrl_active) : -ENODEV;
		/* Mainline style DT: the core has already selected "default". */
		ts->pinctrl_active = NULL;
		ts->pinctrl_suspend = NULL;
		begonia_touch_diag_set_pinctrl(true, false, false);
		if (ts->strict_vendor || ret == -EPROBE_DEFER) {
			begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
						      NVT_LAD_FAIL, ret,
						      "pmx_ts_active lookup failed or deferred");
			return ret;
		}
		begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
					      NVT_LAD_SKIP, ret,
					      "pmx_ts_active absent; core default only");
		return 0;
	}
	ts->pinctrl_suspend = pinctrl_lookup_state(ts->pinctrl,
						   "pmx_ts_suspend");
	if (IS_ERR_OR_NULL(ts->pinctrl_suspend)) {
		ret = ts->pinctrl_suspend ? PTR_ERR(ts->pinctrl_suspend) : -ENODEV;
		ts->pinctrl_suspend = NULL;
		begonia_touch_diag_set_pinctrl(true, false, false);
		if (ts->strict_vendor || ret == -EPROBE_DEFER) {
			begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
						      NVT_LAD_FAIL, ret,
						      "pmx_ts_suspend lookup failed or deferred");
			return ret;
		}
		begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
					      NVT_LAD_SKIP, ret,
					      "pmx_ts_suspend lookup failed; active not selected");
		return 0;
	}

	ret = pinctrl_select_state(ts->pinctrl, ts->pinctrl_active);
	if (ret) {
		begonia_touch_diag_set_pinctrl(true, false, true);
		begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL,
					      NVT_LAD_FAIL, ret,
					      "pinctrl_select_state(pmx_ts_active) failed");
		dev_err(ts->dev,
			NVT_LOG_PREFIX "pinctrl select pmx_ts_active failed: %d\n",
			ret);
		return ret;
	}
	begonia_touch_diag_set_pinctrl(true, true, true);
	begonia_touch_diag_set_ladder(NVT_LAD_T05_PINCTRL, NVT_LAD_PASS, 0,
				      "pmx_ts_active states acquired and selected");
	dev_info(ts->dev,
		 NVT_LOG_PREFIX "pinctrl active selected (pmx_ts_active)\n");
	return 0;
}

static int nvt_pinctrl_set_suspend(struct nvt_ts_data *ts)
{
	int ret;

	if (!ts->pinctrl || !ts->pinctrl_suspend)
		return ts->strict_vendor ? -ENODEV : 0;
	ret = pinctrl_select_state(ts->pinctrl, ts->pinctrl_suspend);
	if (ret)
		dev_warn(ts->dev,
			 NVT_LOG_PREFIX "pinctrl select pmx_ts_suspend failed: %d\n",
			 ret);
	return ret;
}

static int nvt_pinctrl_set_active(struct nvt_ts_data *ts)
{
	int ret;

	if (!ts->pinctrl || !ts->pinctrl_active)
		return ts->strict_vendor ? -ENODEV : 0;
	ret = pinctrl_select_state(ts->pinctrl, ts->pinctrl_active);
	if (ret)
		dev_warn(ts->dev,
			 NVT_LOG_PREFIX "pinctrl select pmx_ts_active failed: %d\n",
			 ret);
	return ret;
}

static ssize_t chip_id_show(struct device *dev, struct device_attribute *attr,
			    char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	ssize_t len;

	mutex_lock(&ts->lock);
	len = ts->chip_id_valid ? sysfs_emit(buf, "%02X%02X%02X%02X%02X%02X\n",
			ts->chip_id[0], ts->chip_id[1], ts->chip_id[2],
			ts->chip_id[3], ts->chip_id[4], ts->chip_id[5]) :
				  sysfs_emit(buf, "unknown\n");
	mutex_unlock(&ts->lock);
	return len;
}
static DEVICE_ATTR_RO(chip_id);

static ssize_t fw_version_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	ssize_t len;

	mutex_lock(&ts->lock);
	len = ts->fw_loaded ? sysfs_emit(buf, "0x%02x\n", ts->fw_ver) :
			      sysfs_emit(buf, "unknown\n");
	mutex_unlock(&ts->lock);
	return len;
}
static DEVICE_ATTR_RO(fw_version);

static ssize_t fw_name_show(struct device *dev, struct device_attribute *attr,
			    char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%s\n", ts->fw_name);
}
static DEVICE_ATTR_RO(fw_name);

static ssize_t fw_loaded_show(struct device *dev, struct device_attribute *attr,
			      char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%d\n", READ_ONCE(ts->fw_loaded) ? 1 : 0);
}
static DEVICE_ATTR_RO(fw_loaded);

static ssize_t project_id_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	ssize_t len;

	mutex_lock(&ts->lock);
	len = ts->fw_loaded ? sysfs_emit(buf, "0x%04x\n", ts->project_id) :
			      sysfs_emit(buf, "unknown\n");
	mutex_unlock(&ts->lock);
	return len;
}
static DEVICE_ATTR_RO(project_id);

static ssize_t resolution_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);

	return sysfs_emit(buf, "%ux%u\n", ts->abs_x_max, ts->abs_y_max);
}
static DEVICE_ATTR_RO(resolution);

static ssize_t config_show(struct device *dev, struct device_attribute *attr,
			   char *buf)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	int len = 0;
	unsigned int i;

	len += scnprintf(buf + len, PAGE_SIZE - len, "selected=%d\n",
			 ts->cfg_index);
	for (i = 0; i < ts->nr_cfg && len < PAGE_SIZE - 128; i++) {
		len += scnprintf(buf + len, PAGE_SIZE - len,
				 "cfg_%u tp_vendor=0x%02x display_maker=0x%02x fw=%s\n",
				 i, ts->cfg[i].tp_vendor,
				 ts->cfg[i].display_maker,
				 ts->cfg[i].fw_name);
	}
	return len;
}
static DEVICE_ATTR_RO(config);

static struct attribute *nvt_attrs[] = {
	&dev_attr_chip_id.attr,
	&dev_attr_fw_version.attr,
	&dev_attr_fw_name.attr,
	&dev_attr_fw_loaded.attr,
	&dev_attr_project_id.attr,
	&dev_attr_resolution.attr,
	&dev_attr_config.attr,
	NULL,
};

static const struct attribute_group nvt_attr_group = {
	.attrs = nvt_attrs,
};

static void nvt_sysfs_remove(void *data)
{
	struct nvt_ts_data *ts = data;

	sysfs_remove_group(&ts->dev->kobj, &nvt_attr_group);
}

static const char * const nvt_driver_compatible = "novatek,NVT-ts-spi";

static void nvt_board_diag(struct nvt_ts_data *ts, unsigned int known)
{
	begonia_touch_diag_set_board(ts->reset_gpio, ts->irq_gpio,
				     ts->pinctrl_active != NULL,
				     ts->pinctrl_suspend != NULL,
				     ts->vddi != NULL, ts->avdd != NULL,
				     !!(known & BEGONIA_TOUCH_BOARD_RESET_CLAIMED),
				     !!(known & BEGONIA_TOUCH_BOARD_IRQ_CLAIMED));
	begonia_touch_diag_set_board_ex(ts->reset_gpio, ts->irq_gpio, known);
}

static struct device_node *nvt_vendor_config(struct device_node *np)
{
#if defined(CONFIG_BEGONIA_DT_COMPAT) && defined(CONFIG_TOUCHSCREEN_NOVATEK_NVT_TS) && !defined(CONFIG_BEGONIA_TOUCH_HW_ISOLATION)
	extern int begonia_touch_dt_status;
	struct device_node *root;
	static const char * const props[] = { "pinctrl-names", "pinctrl-0", "pinctrl-1" };
	unsigned int i;

	if (begonia_touch_dt_status)
		return ERR_PTR(begonia_touch_dt_status);
	root = of_find_node_by_path("/spi5@11019000/touch_spi@0");
	if (np != root)
		goto invalid;
	of_node_put(root);
	if (!of_device_is_available(np) ||
	    of_find_property(np, "novatek,reset-gpio", NULL) ||
	    of_find_property(np, "novatek,irq-gpio", NULL) ||
	    of_find_property(np, "reset-gpios", NULL) ||
	    of_find_property(np, "novatek,fw-name", NULL))
		return ERR_PTR(-EINVAL);
	root = of_find_node_by_path("/ts_novatek");
	if (!root || !of_device_is_available(root) ||
	    !of_device_is_compatible(root, "novatek,NVT-ts-spi") ||
	    of_find_property(root, "reset-gpios", NULL))
		goto invalid;
	for (i = 0; i < ARRAY_SIZE(props); i++) {
		int l, r;
		const void *a = of_get_property(np, props[i], &l);
		const void *b = of_get_property(root, props[i], &r);

		if (!a || !b || l <= 0 || l != r || memcmp(a, b, l))
			goto invalid;
	}
	return root;
invalid:
	of_node_put(root);
	return ERR_PTR(-EINVAL);
#else
	return ERR_PTR(-ENODEV);
#endif
}

static struct device_node *nvt_resolve_config_node(struct device_node *np)
{
	struct device_node *root;

	if (!np)
		return ERR_PTR(-ENODEV);
	/* Mainline-style SPI children own the Novatek properties themselves. */
	if (of_device_is_compatible(np, "novatek,NVT-ts-spi") ||
	    of_device_is_compatible(np, "novatek,nt36672a"))
		return of_node_get(np);
	/* Some adapted vendor DT variants duplicate properties on the child. */
	if (of_find_property(np, "novatek,reset-gpio", NULL) ||
	    of_find_property(np, "novatek,fw-name", NULL))
		return of_node_get(np);
	/* Bind xiaomi,spi-for-tp, but read vendor config from root ts_novatek. */
	if (of_device_is_compatible(np, "xiaomi,spi-for-tp") ||
	    of_device_is_available(np)) {
		root = of_find_node_by_path("/ts_novatek");
		if (root && root != np && of_device_is_available(root) &&
		    (of_device_is_compatible(root, "novatek,NVT-ts-spi") ||
		     of_device_is_compatible(root, "xiaomi,spi-for-tp")))
			return root;
		if (root)
			of_node_put(root);
		root = of_find_compatible_node(NULL, NULL,
					       "novatek,NVT-ts-spi");
		if (root && root != np)
			return root;
		if (root)
			of_node_put(root);
	}
	return ERR_PTR(-ENODEV);
}

static bool nvt_controller_supported(struct device_node *node)
{
	return node && of_device_is_available(node) &&
	       (of_device_is_compatible(node, "mediatek,mt6765-spi") ||
		of_device_is_compatible(node, "mediatek,mt6785-spi"));
}

static int nvt_scan_child(struct device *dev, void *data)
{
	struct spi_device *spi;
	struct device_node *parent;
	bool match;

	if (!dev->of_node)
		return 0;
	spi = to_spi_device(dev);
	match = of_device_is_available(spi->dev.of_node) &&
		(of_device_is_compatible(spi->dev.of_node, "xiaomi,spi-for-tp") ||
		 of_device_is_compatible(spi->dev.of_node, "novatek,NVT-ts-spi") ||
		 of_device_is_compatible(spi->dev.of_node, "novatek,nt36672a"));
	if (!match)
		return 0;
	parent = of_get_parent(spi->dev.of_node);
	match = nvt_controller_supported(parent);
	of_node_put(parent);
	if (match)
		(*(int *)data)++;
	return 0;
}

/*
 * Task ladder T00: is there an available touch transport child node in
 * the live DT under an MTK SPI controller this driver supports?  A vendor
 * root node such as /ts_novatek ("novatek,NVT-ts-spi") is NOT an SPI child
 * because its parent is not one of those controllers, so it is not counted.
 */
static bool nvt_dt_has_transport_child(void)
{
	static const char * const compat[] = {
		"xiaomi,spi-for-tp",
		"novatek,NVT-ts-spi",
		"novatek,nt36672a",
	};
	struct device_node *np, *parent;
	unsigned int i;
	bool supported;

	for (i = 0; i < ARRAY_SIZE(compat); i++) {
		np = of_find_compatible_node(NULL, NULL, compat[i]);
		if (!np)
			continue;
		supported = false;
		if (of_device_is_available(np)) {
			parent = of_get_parent(np);
			supported = nvt_controller_supported(parent);
			of_node_put(parent);
		}
		of_node_put(np);
		if (supported)
			return true;
	}
	return false;
}

/* Counts spi_driver probe entries to check whether spi core matched a child. */
static atomic_t nvt_probe_entries = ATOMIC_INIT(0);

static DEFINE_MUTEX(nvt_owner_mutex);
static struct device *nvt_owner_device;
static unsigned int nvt_owner_bus;
static unsigned int nvt_owner_cs;

static int nvt_claim_owner(struct spi_device *spi)
{
	unsigned int bus = spi->master ? spi->master->bus_num : 0;
	unsigned int cs = spi->chip_select;
	unsigned int active = 0;
	int rc = 0;

	mutex_lock(&nvt_owner_mutex);
	if (!spi->controller) {
		rc = -ENODEV;
	} else if (nvt_owner_device && nvt_owner_device != &spi->dev) {
		rc = -EBUSY;
	} else {
		nvt_owner_device = &spi->dev;
		nvt_owner_bus = bus;
		nvt_owner_cs = cs;
		active = 1;
	}
	begonia_touch_diag_set_ownership(bus, cs, active, rc);
	mutex_unlock(&nvt_owner_mutex);
	return rc;
}

static void nvt_release_owner(struct spi_device *spi)
{
	mutex_lock(&nvt_owner_mutex);
	if (nvt_owner_device == &spi->dev) {
		nvt_owner_device = NULL;
		begonia_touch_diag_set_ownership(nvt_owner_bus, nvt_owner_cs, 0, 0);
	}
	mutex_unlock(&nvt_owner_mutex);
}

static int nvt_ts_probe_common(struct nvt_ts_data *ts, struct device *dev,
			       struct device_node *transport_np)
{
	struct spi_device *spi = ts->spi;
	struct device_node *config_np;
	unsigned int known = 0;
	u32 val;
	int ret;
	int irq;

	ts->dev = dev;
	ts->removing = false;
	ts->suspended = false;
	ts->fw_loaded = false;
	ts->irq_masked = true;
	ts->first_input_delivered = false;
	ts->irq_gpio = -ENOENT;
	ts->reset_gpio = -ENOENT;
	ts->id_attempts = 0;
	memset(ts->chip_id, 0, sizeof(ts->chip_id));
	mutex_init(&ts->lock);
	dev_set_drvdata(dev, ts);

	ts->strict_vendor = of_device_is_compatible(transport_np, "xiaomi,spi-for-tp") &&
		of_machine_is_compatible("mediatek,MT6785");
	if (IS_ENABLED(CONFIG_BEGONIA_NVT_SPLIT) && !ts->strict_vendor)
		return -ENODEV;
	if (ts->strict_vendor)
		config_np = nvt_vendor_config(transport_np);
	else if (IS_ENABLED(CONFIG_BEGONIA_TOUCH_ID_ONLY))
		config_np = ERR_PTR(-ENODEV);
	else
		config_np = nvt_resolve_config_node(transport_np);
	begonia_touch_diag_stage_begin(NVT_T05_DT_CONFIG,
				       "resolve vendor root or mainline properties and parse");
	if (IS_ERR(config_np)) {
		ret = PTR_ERR(config_np);
		config_np = NULL;
		begonia_touch_diag_stage_state(NVT_T05_DT_CONFIG,
					       ret == -ENODEV ?
					       NVT_STATE_NOT_PRESENT :
					       NVT_STATE_FAILED,
					       ret, "DT normalization or config ownership rejected");
		goto fail;
	}
	ret = nvt_parse_dt(ts, config_np);
	if (ret) {
		begonia_touch_diag_stage_result(NVT_T05_DT_CONFIG, ret,
					       ret == -EPROBE_DEFER ?
					       "waiting for GPIO or panel provider" :
					       "DT/firmware-config selection rejected");
		goto fail;
	}
	begonia_touch_diag_stage_result(NVT_T05_DT_CONFIG, 0,
					"DT parsed; firmware config selected");
	if (ts->reset_gpio >= 0)
		known |= BEGONIA_TOUCH_BOARD_RESET_VALID;
	if (ts->irq_gpio >= 0)
		known |= BEGONIA_TOUCH_BOARD_IRQ_VALID;
	nvt_board_diag(ts, known);

	/* Active drives reset high. Reserve BOTH lines before selecting it. */
	if (!ts->strict_vendor) {
		begonia_touch_diag_stage_begin(NVT_T06_PINCTRL, "optional vendor pinctrl");
		ret = nvt_pinctrl_init(ts);
		if (ret) {
			begonia_touch_diag_stage_result(NVT_T06_PINCTRL, ret,
							ret == -EPROBE_DEFER ?
							"pinctrl supplier deferred" :
							"pinctrl setup failed");
			goto fail;
		}
		if (ts->pinctrl_active) {
			known |= BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE;
			begonia_touch_diag_stage_result(NVT_T06_PINCTRL, 0,
						       "vendor active state selected");
		} else {
			begonia_touch_diag_stage_state(NVT_T06_PINCTRL,
						       NVT_STATE_NOT_PRESENT, 0,
						       "optional vendor pinctrl state not present");
		}
		if (ts->pinctrl_suspend)
			known |= BEGONIA_TOUCH_BOARD_PINCTRL_SUSPEND;
		nvt_board_diag(ts, known);
	}

	begonia_touch_diag_stage_begin(NVT_T07_RESET_GPIO,
				       "claim optional reset GPIO from DT");
	if (ts->reset_gpio >= 0) {
		if (ts->strict_vendor)
			ret = devm_gpio_request(dev, ts->reset_gpio, "NVT-tp-rst");
		else
			ret = devm_gpio_request_one(dev, ts->reset_gpio,
						    GPIOF_OUT_INIT_LOW, "NVT-tp-rst");
		if (ret) {
			begonia_touch_diag_set_ladder(NVT_LAD_T07_RESET,
						      NVT_LAD_FAIL, ret,
						      "reset GPIO claim failed");
			begonia_touch_diag_stage_result(NVT_T07_RESET_GPIO, ret,
							"reset GPIO claim failed");
			dev_err(dev, NVT_LOG_PREFIX "reset GPIO request failed: %d\n",
				ret);
			goto fail;
		}
		known |= BEGONIA_TOUCH_BOARD_RESET_CLAIMED;
		begonia_touch_diag_stage_result(NVT_T07_RESET_GPIO, 0,
					       "reset GPIO claimed");
	} else {
		begonia_touch_diag_stage_state(NVT_T07_RESET_GPIO,
					       NVT_STATE_NOT_PRESENT, 0,
					       "no reset GPIO property; software reset only");
	}
	nvt_board_diag(ts, known);

	begonia_touch_diag_stage_begin(NVT_T08_IRQ_RESOURCE,
				       "claim IRQ GPIO or use spi->irq");
	if (ts->irq_gpio >= 0) {
		ret = devm_gpio_request_one(dev, ts->irq_gpio, GPIOF_IN,
					    "NVT-int");
		if (ret) {
			begonia_touch_diag_stage_result(NVT_T08_IRQ_RESOURCE, ret,
							"IRQ GPIO claim failed");
			dev_err(dev, NVT_LOG_PREFIX "irq GPIO request failed: %d\n",
				ret);
			goto fail;
		}
		known |= BEGONIA_TOUCH_BOARD_IRQ_CLAIMED;
		irq = gpio_to_irq(ts->irq_gpio);
		if (ts->strict_vendor && (!irq || (irq > 0 && spi->irq > 0 &&
						    spi->irq != irq)))
			irq = -EINVAL;
		if (irq < 0) {
			begonia_touch_diag_stage_result(NVT_T08_IRQ_RESOURCE, irq,
							"gpio_to_irq failed");
			dev_err(dev, NVT_LOG_PREFIX "gpio_to_irq(%d) failed: %d\n",
				ts->irq_gpio, irq);
			ret = irq;
			goto fail;
		}
		ts->irq_flags = IRQ_TYPE_EDGE_RISING;
		if (!of_property_read_u32(config_np, "novatek,irq-flags", &val))
			ts->irq_flags = val & IRQ_TYPE_SENSE_MASK;
		if (!ts->irq_flags)
			ts->irq_flags = IRQ_TYPE_EDGE_RISING;
	} else if (spi->irq > 0) {
		irq = spi->irq;
		ts->irq_flags = irq_get_trigger_type(irq);
		if (!ts->irq_flags)
			ts->irq_flags = IRQ_TYPE_EDGE_RISING;
	} else {
		begonia_touch_diag_stage_state(NVT_T08_IRQ_RESOURCE,
					       NVT_STATE_NOT_PRESENT, -EINVAL,
					       "no IRQ GPIO or spi->irq in DT");
		dev_err(dev,
			NVT_LOG_PREFIX "no touch interrupt: novatek,irq-gpio and spi->irq are both absent\n");
		ret = -EINVAL;
		goto fail;
	}
	begonia_touch_diag_stage_result(NVT_T08_IRQ_RESOURCE, 0,
					"interrupt mapping resolved");
	nvt_board_diag(ts, known);

	if (ts->strict_vendor) {
		begonia_touch_diag_stage_begin(NVT_T06_PINCTRL, "required vendor pinctrl");
		ret = nvt_pinctrl_init(ts);
		begonia_touch_diag_stage_result(NVT_T06_PINCTRL, ret,
			ret ? "required vendor states failed" : "active selected, suspend present");
		if (ret)
			goto fail;
		known |= BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE | BEGONIA_TOUCH_BOARD_PINCTRL_SUSPEND;
		nvt_board_diag(ts, known);
	}

	begonia_touch_diag_stage_begin(NVT_T09_REGULATORS,
				       "optional vddi/avdd handles");
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
	/* Do not vote unknown rails. A missing mapping is not a voltage. */
	dev_info(dev, "E71 supplies root_vddi=%d root_avdd=%d spi_vddi=%d spi_avdd=%d votes=0\n",
		 !!of_find_property(config_np, "vddi-supply", NULL),
		 !!of_find_property(config_np, "avdd-supply", NULL),
		 !!of_find_property(transport_np, "vddi-supply", NULL),
		 !!of_find_property(transport_np, "avdd-supply", NULL));
	ret = 0;
#else
	ret = nvt_get_regulator(ts, "vddi", &ts->vddi);
	if (!ret && ts->vddi)
		known |= BEGONIA_TOUCH_BOARD_VDDI_HANDLE;
	nvt_board_diag(ts, known);
	if (!ret) {
		ret = nvt_get_regulator(ts, "avdd", &ts->avdd);
		if (!ret && ts->avdd)
			known |= BEGONIA_TOUCH_BOARD_AVDD_HANDLE;
		nvt_board_diag(ts, known);
	}
#endif
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T06_REGULATORS,
					      NVT_LAD_FAIL, ret,
					      ret == -EPROBE_DEFER ?
					      "regulator supplier deferred" :
					      "regulator enable/acquire failed");
		begonia_touch_diag_stage_result(NVT_T09_REGULATORS, ret,
						ret == -EPROBE_DEFER ?
						"regulator supplier deferred" :
						"regulator enable failed");
		goto fail;
	}
	if (ts->vddi || ts->avdd) {
		begonia_touch_diag_set_ladder(NVT_LAD_T06_REGULATORS,
					      NVT_LAD_PASS, 0,
					      "optional regulator(s) acquired and enabled");
		begonia_touch_diag_stage_result(NVT_T09_REGULATORS, 0,
						"at least one optional regulator handle enabled");
	} else {
		begonia_touch_diag_set_ladder(NVT_LAD_T06_REGULATORS,
					      NVT_LAD_SKIP, -ENODEV,
					      "no vddi/avdd handles; none enabled (not hw proof)");
		begonia_touch_diag_stage_state(NVT_T09_REGULATORS,
					       NVT_STATE_NOT_PRESENT, 0,
					       "no optional vddi/avdd handles; not hardware proof");
	}

	begonia_touch_diag_stage_begin(NVT_T10_SPI_SETUP,
				       "allocate wire buffers and configure mode 0/bits 8");
	ts->tx_buf = devm_kmalloc(dev, NVT_XFER_BUF_LEN, GFP_KERNEL);
	ts->rx_buf = devm_kmalloc(dev, NVT_XFER_BUF_LEN, GFP_KERNEL);
	if (!ts->tx_buf || !ts->rx_buf) {
		ret = -ENOMEM;
		begonia_touch_diag_set_ladder(NVT_LAD_T08_SPI_TRANSFER,
					      NVT_LAD_SKIP, ret,
					      "wire buffers unavailable; no transfer attempted");
		begonia_touch_diag_stage_result(NVT_T10_SPI_SETUP, ret,
						"SPI wire buffer allocation failed");
		goto fail;
	}
#ifdef CONFIG_BEGONIA_NVT_SPLIT
	if (ts->swrst_addr != 0x3f0fe || ts->rd_fast_addr != 0x3f310) {
		ret = -EINVAL;
		goto fail;
	}
	ts->split.spi = spi;
	ts->split.page = devm_kmalloc(dev, 3, GFP_KERNEL);
	ts->split.cmd = devm_kmalloc(dev, 1, GFP_KERNEL);
	ts->split.status = devm_kmalloc(dev, 1, GFP_KERNEL);
	ts->split.payload = devm_kmalloc(dev, NVT_XFER_BUF_LEN, GFP_KERNEL);
	if (!ts->split.page || !ts->split.cmd || !ts->split.status || !ts->split.payload) {
		ret = -ENOMEM;
		goto fail;
	}
#endif
	ts->wire.ops.ctx = ts;
	ts->wire.ops.transfer = nvt_spi_transfer_once;
	ts->wire.tx_buf = ts->tx_buf;
	ts->wire.rx_buf = ts->rx_buf;
	spi->mode = SPI_MODE_0;
	spi->bits_per_word = 8;
	if (spi->max_speed_hz && spi->max_speed_hz < ts->spi_max_freq)
		ts->spi_max_freq = spi->max_speed_hz;
	spi->max_speed_hz = ts->spi_max_freq;
#ifdef CONFIG_BEGONIA_NVT_PAD_AUDIT
	ret = begonia_spi5_pads(ts->irq_gpio, ts->reset_gpio, 0);
	if (ret) {
		dev_err(dev, "SPI5_A pre-setup pads rejected: %d\n", ret);
		goto fail;
	}
#endif
	ret = spi_setup(spi);
#ifdef CONFIG_BEGONIA_E71_BUS_TRACE
	begonia_bus_record(E71_OUTCOME, "attempt=0 action=spi_setup rc=%d speed=%u\n",
			   ret, spi->max_speed_hz);
#endif
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T08_SPI_TRANSFER,
					      NVT_LAD_SKIP, ret,
					      "spi_setup failed; no transfer attempted");
		begonia_touch_diag_stage_result(NVT_T10_SPI_SETUP, ret,
						ret == -EPROBE_DEFER ?
						"spi_setup deferred" :
						"spi_setup failed");
		dev_err(dev,
			NVT_LOG_PREFIX "spi_setup(mode=0, bits=8, max=%u) failed: %d\n",
			ts->spi_max_freq, ret);
		goto fail;
	}
	begonia_touch_diag_set_spi(spi, spi->mode, spi->max_speed_hz,
				   spi->bits_per_word);
	begonia_touch_diag_set_ladder(NVT_LAD_T08_SPI_TRANSFER,
				      NVT_LAD_RUNNING, 0,
				      "spi_setup ok; no completed read transfer yet");
	begonia_touch_diag_stage_result(NVT_T10_SPI_SETUP, 0,
					"SPI mode 0, 8 bits, wire buffers ready");
	dev_info(dev,
		 NVT_LOG_PREFIX "SPI setup: mode=%d bits=%d max_speed_hz=%u\n",
		 spi->mode, spi->bits_per_word, spi->max_speed_hz);

	mutex_lock(&ts->lock);
	ret = nvt_reset_for_id_locked(ts);
	mutex_unlock(&ts->lock);
	if (ret)
		goto fail;

	begonia_touch_diag_stage_begin(NVT_T12_CHIP_ID_GATED,
				       "reset followed by six-byte trim ID and validity gate");
	mutex_lock(&ts->lock);
	ret = nvt_identify_chip_locked(ts);
	mutex_unlock(&ts->lock);
	if (ret) {
		begonia_touch_diag_stage_result(NVT_T12_CHIP_ID_GATED, ret,
					       "chip ID absent/invalid; firmware forbidden");
		dev_err(dev,
			NVT_LOG_PREFIX "probe stops without confirmed controller; firmware forbidden\n");
		goto fail;
	}
	begonia_touch_diag_stage_result(NVT_T12_CHIP_ID_GATED, 0,
					"supported chip ID confirmed after reset");

	if (IS_ENABLED(CONFIG_BEGONIA_TOUCH_ID_ONLY)) {
		dev_info(dev, NVT_LOG_PREFIX "ID_ONLY trim accepted; stop before input, IRQ and firmware\n");
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST, NVT_LAD_SKIP, 0,
					      "ID_ONLY: no firmware");
		ret = -ENODEV;
		goto fail;
	}

	val = IRQ_TYPE_EDGE_RISING;
	if ((of_find_property(config_np, "novatek,irq-flags", NULL) &&
	     (of_property_count_u32_elems(config_np, "novatek,irq-flags") != 1 ||
	      of_property_read_u32(config_np, "novatek,irq-flags", &val))) ||
	    !nvt_irq_valid(irq, val, irq_get_trigger_type(irq))) {
		ret = -EINVAL;
		begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ, NVT_LAD_FAIL, ret,
					      "expected GPIO1 rising edge IRQ");
		goto fail;
	}

	begonia_touch_diag_stage_begin(NVT_T13_INPUT_REGISTERED,
				       "allocate and register multitouch input device");
	ts->input_dev = devm_input_allocate_device(dev);
	if (!ts->input_dev) {
		ret = -ENOMEM;
		begonia_touch_diag_stage_result(NVT_T13_INPUT_REGISTERED, ret,
						"input allocation failed");
		goto fail;
	}
	ts->input_dev->name = NVT_TS_NAME;
	ts->input_dev->phys = "input/ts";
	ts->input_dev->id.bustype = BUS_SPI;
	input_set_capability(ts->input_dev, EV_KEY, BTN_TOUCH);
	input_set_abs_params(ts->input_dev, ABS_MT_POSITION_X, 0,
			     ts->abs_x_max - 1, 0, 0);
	input_set_abs_params(ts->input_dev, ABS_MT_POSITION_Y, 0,
			     ts->abs_y_max - 1, 0, 0);
	input_set_abs_params(ts->input_dev, ABS_MT_TOUCH_MAJOR, 0, 255, 0, 0);
	input_set_abs_params(ts->input_dev, ABS_MT_PRESSURE, 0, 1000, 0, 0);
	ret = input_mt_init_slots(ts->input_dev, ts->max_fingers,
				  INPUT_MT_DIRECT);
	if (!ret)
		ret = input_register_device(ts->input_dev);
	if (ret) {
		begonia_touch_diag_set_ladder(NVT_LAD_T15_INPUT,
					      NVT_LAD_FAIL, ret,
					      "input allocation/registration failed");
		begonia_touch_diag_stage_result(NVT_T13_INPUT_REGISTERED, ret,
						"input registration failed");
		dev_err(dev, NVT_LOG_PREFIX "input registration failed: %d\n", ret);
		goto fail;
	}
	begonia_touch_diag_set_ladder(NVT_LAD_T15_INPUT, NVT_LAD_PASS, 0,
				      "multitouch input device registered");
	begonia_touch_diag_stage_result(NVT_T13_INPUT_REGISTERED, 0,
					"multitouch input registered");

	begonia_touch_diag_stage_begin(NVT_T14_IRQ_REQUESTED,
				       "request threaded IRQ then mask until firmware active");
	ts->irq = irq;
	begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ, NVT_LAD_RUNNING, 0,
				      "requesting threaded IRQ");
	ret = devm_request_threaded_irq(dev, irq, NULL, nvt_ts_irq_thread,
					ts->irq_flags | IRQF_ONESHOT | IRQF_NO_AUTOEN,
					NVT_DRV_NAME, ts);
	if (ret) {
		begonia_touch_diag_set_irq(irq, ts->irq_flags, false, false);
		begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ,
					      NVT_LAD_FAIL, ret,
					      "devm_request_threaded_irq failed");
		begonia_touch_diag_stage_result(NVT_T14_IRQ_REQUESTED, ret,
						"threaded IRQ request failed");
		dev_err(dev,
			NVT_LOG_PREFIX "devm_request_threaded_irq(%d, flags=0x%lx) failed: %d\n",
			irq, ts->irq_flags | IRQF_ONESHOT, ret);
		goto fail;
	}
	ts->irq_masked = true;
	begonia_touch_diag_set_irq(irq, ts->irq_flags, true, false);
	begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ, NVT_LAD_RUNNING, 0,
				      "IRQ acquired and masked until firmware ready");
	begonia_touch_diag_stage_result(NVT_T14_IRQ_REQUESTED, 0,
					"threaded IRQ requested and masked");

	begonia_touch_diag_stage_begin(NVT_T15_WORKQUEUE_SYSFS,
				       "allocate firmware workqueue and read-only sysfs");
	ts->fw_wq = alloc_ordered_workqueue("nvt_touch_wq", WQ_MEM_RECLAIM);
	if (!ts->fw_wq) {
		ret = -ENOMEM;
		begonia_touch_diag_stage_result(NVT_T15_WORKQUEUE_SYSFS, ret,
						"workqueue allocation failed");
		goto fail;
	}
	INIT_DELAYED_WORK(&ts->fw_work, nvt_fw_work_fn);
	ret = sysfs_create_group(&dev->kobj, &nvt_attr_group);
	if (ret)
		destroy_workqueue(ts->fw_wq);
	if (ret) {
		ts->fw_wq = NULL;
		begonia_touch_diag_stage_result(NVT_T15_WORKQUEUE_SYSFS, ret,
						"sysfs group creation failed");
		goto fail;
	}
	ret = devm_add_action_or_reset(dev, nvt_sysfs_remove, ts);
	if (ret) {
		sysfs_remove_group(&dev->kobj, &nvt_attr_group);
		destroy_workqueue(ts->fw_wq);
		ts->fw_wq = NULL;
		begonia_touch_diag_stage_result(NVT_T15_WORKQUEUE_SYSFS, ret,
						"sysfs devm action registration failed");
		goto fail;
	}
	begonia_touch_diag_stage_result(NVT_T15_WORKQUEUE_SYSFS, 0,
					"workqueue and read-only sysfs ready");
	begonia_touch_diag_set_driver(nvt_driver_compatible, 0, true);
	of_node_put(config_np);
	dev_info(dev,
		 NVT_LOG_PREFIX "probe complete: input=%s irq=%d flags=0x%lx fingers=%u chip_valid=%d auto_update=%d delay_ms=%u\n",
		 NVT_TS_NAME, irq, ts->irq_flags | IRQF_ONESHOT,
		 ts->max_fingers, ts->chip_id_valid, auto_update, fw_delay_ms);
	if (auto_update) {
		begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
					      "delayed firmware work queued; not started");
		begonia_touch_diag_reset_stage(NVT_T17_INPUT_EVENTS,
					      "firmware not ready; input events not attempted");
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
					      NVT_LAD_RUNNING, 0,
					      "delayed firmware work queued; not started");
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_RUNNING, 0,
					      "delayed firmware work queued; not ready");
		begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH,
					      NVT_LAD_RUNNING, 0,
					      "IRQ masked until firmware ready; no frame yet");
		begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD,
					      NVT_LAD_RUNNING, 0,
					      "awaiting firmware and in-range coordinate");
		queue_delayed_work(ts->fw_wq, &ts->fw_work,
				   msecs_to_jiffies(fw_delay_ms));
	} else {
		begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
					      "auto_update=0; firmware download disabled");
		begonia_touch_diag_reset_stage(NVT_T17_INPUT_EVENTS,
					      "auto_update=0; IRQ stays masked");
		begonia_touch_diag_set_ladder(NVT_LAD_T12_FW_REQUEST,
					      NVT_LAD_SKIP, 0,
					      "auto_update=0; firmware not requested");
		begonia_touch_diag_set_ladder(NVT_LAD_T13_FW_READY,
					      NVT_LAD_SKIP, 0,
					      "auto_update=0; firmware stays inactive");
		begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH,
					      NVT_LAD_SKIP, 0,
					      "auto_update=0; IRQ masked, no events");
		begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD,
					      NVT_LAD_SKIP, 0,
					      "auto_update=0; IRQ masked, no coordinate");
		dev_info(dev,
			 NVT_LOG_PREFIX "auto_update=0: firmware download and touch irq are disabled\n");
	}
	begonia_touch_diag_set_ladder(NVT_LAD_T04_PROBE, NVT_LAD_PASS, 0,
				      "probe exited successfully");
	begonia_touch_diag_probe_end(0);
	return 0;

fail:
	if (ts->strict_vendor && (known & BEGONIA_TOUCH_BOARD_PINCTRL_ACTIVE)) {
		int park = nvt_pinctrl_set_suspend(ts);

#ifdef CONFIG_BEGONIA_E6_TRACE
		begonia_e6_park(park);
#endif
		dev_info(dev, NVT_LOG_PREFIX "probe stop rc=%d suspend=%d\n", ret, park);
		if (park && ret == -ENODEV)
			ret = park;
	}
	begonia_touch_diag_set_ladder(NVT_LAD_T04_PROBE,
				      ret == -EPROBE_DEFER ? NVT_LAD_RUNNING : NVT_LAD_FAIL,
				      ret, ret == -EPROBE_DEFER ? "probe deferred" :
				      "probe exited with error; inspect prior layers");
	if (config_np)
		of_node_put(config_np);
	begonia_touch_diag_set_driver(nvt_driver_compatible, ret, false);
	begonia_touch_diag_probe_end(ret);
	return ret;
}

static void nvt_ts_remove_common(struct nvt_ts_data *ts)
{
	begonia_touch_diag_set_driver(nvt_driver_compatible, -ENODEV, false);
	begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
				      "driver removed; firmware inactive");
	begonia_touch_diag_reset_stage(NVT_T17_INPUT_EVENTS,
				      "driver removed; input events inactive");
	begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ, NVT_LAD_SKIP, -ENODEV,
				      "driver removed; IRQ unbound");
	begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH, NVT_LAD_SKIP,
				      -ENODEV, "driver removed; no touch events");
	begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD, NVT_LAD_SKIP,
				      -ENODEV, "driver removed; no coordinates");

	mutex_lock(&ts->lock);
	ts->removing = true;
	if (IS_ENABLED(CONFIG_BEGONIA_NVT_SPLIT))
		nvt_cancel_contacts_locked(ts);
	ts->fw_loaded = false;
	if (!ts->irq_masked) {
		disable_irq_nosync(ts->irq);
		ts->irq_masked = true;
	}
	mutex_unlock(&ts->lock);
	cancel_delayed_work_sync(&ts->fw_work);
	if (ts->fw_wq) {
		destroy_workqueue(ts->fw_wq);
		ts->fw_wq = NULL;
	}

	nvt_release_owner(ts->spi);
}

/* Caller holds lock. Only the reset/ID/firmware worker may unmask IRQ.
 * A failed suspend callback is not guaranteed a matching PM resume.
 */
static int nvt_pm_restart_locked(struct nvt_ts_data *ts)
{
	int ret;

	lockdep_assert_held(&ts->lock);
	ret = nvt_pinctrl_set_active(ts);
	if (ret)
		goto park;
	if (auto_update) {
		if (!ts->fw_wq) {
			ret = -ENODEV;
			goto park;
		}
		if (!queue_delayed_work(ts->fw_wq, &ts->fw_work, 0)) {
			ret = -EBUSY;
			goto park;
		}
	}
	ts->suspended = false;
	ts->park_error = 0;
	begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
			auto_update ? "PM reset/ID and firmware queued" : "PM auto_update disabled");
	begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ,
			auto_update ? NVT_LAD_RUNNING : NVT_LAD_SKIP, 0,
			"PM active pins; IRQ remains masked");
	return 0;
park:
	ts->park_error = nvt_pinctrl_set_suspend(ts);
	dev_err(ts->dev, NVT_LOG_PREFIX "PM restart failed=%d repark=%d\n",
		ret, ts->park_error);
	begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM,
			"PM restart failed; IRQ remains masked");
	return ret;
}

static int nvt_ts_suspend(struct device *dev)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	int ret = 0, recovery;
	int i;

	if (!ts)
		return 0;
	cancel_delayed_work_sync(&ts->fw_work);
	mutex_lock(&ts->lock);
	if (ts->removing || ts->suspended) {
		ret = ts->removing ? -ENODEV : ts->park_error;
		mutex_unlock(&ts->lock);
		return ret;
	}
#ifdef CONFIG_BEGONIA_E72_PANEL
	ts->panel_waits = 0;
#endif
	ts->suspended = true;
	if (!ts->irq_masked) {
		disable_irq_nosync(ts->irq);
		ts->irq_masked = true;
	}
	if (ts->fw_loaded) {
		/* Vendor deep-sleep command: host cmd 0x11. */
		ret = nvt_write_addr_locked(ts,
					    NVT_EVENT_BUF_ADDR |
					    NVT_EVENT_HOST_CMD, 0x11);
		if (ret)
			dev_warn(ts->dev,
				 NVT_LOG_PREFIX "deep-sleep command failed: %d\n",
				 ret);
		for (i = 0; i < ts->max_fingers; i++) {
			input_mt_slot(ts->input_dev, i);
			input_mt_report_slot_state(ts->input_dev,
						   MT_TOOL_FINGER, false);
		}
		input_report_key(ts->input_dev, BTN_TOUCH, false);
		input_sync(ts->input_dev);
		ts->contacts_live = false;
	}
	/* SRAM and ID evidence expire even on an ambiguous sleep write. */
	ts->fw_loaded = false;
	ts->chip_id_valid = false;
	begonia_touch_diag_reset_stage(NVT_T16_FIRMWARE_SRAM, "PM firmware invalidated");
	begonia_touch_diag_reset_stage(NVT_T17_INPUT_EVENTS, "PM input inactive");
	begonia_touch_diag_set_irq(ts->irq, ts->irq_flags, true, false);
	begonia_touch_diag_set_ladder(NVT_LAD_T14_IRQ, NVT_LAD_RUNNING, 0,
			"PM IRQ masked");
	begonia_touch_diag_set_ladder(NVT_LAD_T16_FIRST_TOUCH, NVT_LAD_SKIP, 0,
			"PM input inactive");
	begonia_touch_diag_set_ladder(NVT_LAD_T17_FIRST_COORD, NVT_LAD_SKIP, 0,
			"PM coordinates invalidated");
	if (!ret)
		ret = nvt_pinctrl_set_suspend(ts);
	if (ret) {
		recovery = nvt_pm_restart_locked(ts);
		dev_err(ts->dev, NVT_LOG_PREFIX "suspend aborted=%d restart=%d\n",
			ret, recovery);
	}
	mutex_unlock(&ts->lock);
	return ret;
}

static int nvt_ts_resume(struct device *dev)
{
	struct nvt_ts_data *ts = dev_get_drvdata(dev);
	int ret = 0;

	if (!ts)
		return 0;
	mutex_lock(&ts->lock);
	if (ts->removing)
		ret = -ENODEV;
	else if (ts->suspended)
		ret = nvt_pm_restart_locked(ts);
	mutex_unlock(&ts->lock);
	return ret;
}

static const struct dev_pm_ops nvt_ts_pm_ops = {
	.suspend = nvt_ts_suspend,
	.resume = nvt_ts_resume,
};

static const struct of_device_id nvt_spi_of_match[] = {
	/* Real vendor transport child under an MT6785 MTK SPI controller. */
	{ .compatible = "xiaomi,spi-for-tp" },
	/* Mainline-style touch child; the root node is NOT bound here. */
	{ .compatible = "novatek,NVT-ts-spi" },
	{ .compatible = "novatek,nt36672a" },
	{ }
};
MODULE_DEVICE_TABLE(of, nvt_spi_of_match);

/*
 * The only bus driver: ownership is the normal spi_device -> spi_driver
 * binding.  There is intentionally no platform_driver and no borrowed,
 * still-unbound spi_device, so one chip select can never produce two
 * controller instances.  A vendor root-only firmware DT has no transport
 * child and is reported NOT_PRESENT rather than guessed onto an SPI bus.
 */
static int nvt_ts_spi_probe(struct spi_device *spi)
{
	struct nvt_ts_data *ts;
	struct device_node *parent;
	bool controller_ok;
	int ret;

	/* Diagnostic state exists before allocation/DT/pinctrl/provider work. */
	begonia_touch_diag_early_init();
	atomic_inc(&nvt_probe_entries);
	begonia_touch_diag_probe_begin();
	begonia_touch_diag_set_ladder(NVT_LAD_T00_DT_NODE, NVT_LAD_PASS, 0,
				      "spi child DT node bound to this driver");
	begonia_touch_diag_set_ladder(NVT_LAD_T02_SPI_CHILD, NVT_LAD_PASS, 0,
				      "spi_device exists and reached driver probe");
	begonia_touch_diag_set_ladder(NVT_LAD_T03_DRIVER_MATCH, NVT_LAD_PASS,
				      0, "spi core matched child; probe entered");
	begonia_touch_diag_set_ladder(NVT_LAD_T04_PROBE, NVT_LAD_RUNNING, 0,
				      "spi_driver probe entered");
	begonia_touch_diag_stage_begin(NVT_T04_PROBE_ENTERED,
				       "real spi_driver probe entered");
	begonia_touch_diag_set_driver(nvt_driver_compatible, -115, false);

	ts = devm_kzalloc(&spi->dev, sizeof(*ts), GFP_KERNEL);
	if (!ts) {
		ret = -ENOMEM;
		begonia_touch_diag_stage_result(NVT_T04_PROBE_ENTERED, ret,
						"device state allocation failed");
		goto fail_no_owner;
	}
	ts->spi = spi;
	begonia_touch_diag_stage_result(NVT_T04_PROBE_ENTERED, 0,
					"spi_driver probe and device state ready");

	begonia_touch_diag_stage_begin(NVT_T02_SPI_PROVIDER,
				       "verify bound child's MTK controller parent");
	parent = of_get_parent(spi->dev.of_node);
	controller_ok = nvt_controller_supported(parent);
	of_node_put(parent);
	if (!spi->controller || !controller_ok) {
		ret = -EPROBE_DEFER;
		if (!spi->controller)
			begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER,
						      NVT_LAD_FAIL,
						      NVT_RC_EPROBE_DEFER,
						      "spi_device has no bound SPI controller");
		else
			begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER,
						      NVT_LAD_FAIL,
						      NVT_RC_EINVAL,
						      "controller parent missing or unsupported compatible");
		begonia_touch_diag_stage_result(NVT_T02_SPI_PROVIDER,
						spi->controller ?
						NVT_RC_EINVAL :
						NVT_RC_EPROBE_DEFER,
						spi->controller ?
						"unsupported parent controller compatible" :
						"SPI controller provider not ready");
		if (spi->controller) {
			ret = NVT_RC_EINVAL;
			goto fail_no_owner;
		}
		goto fail_no_owner;
	}
	begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER, NVT_LAD_PASS,
				      0, "bound SPI controller is MTK mt6765/mt6785 compatible");
	begonia_touch_diag_stage_result(NVT_T02_SPI_PROVIDER, 0,
					"MTK SPI controller and bound child present");

	begonia_touch_diag_stage_begin(NVT_T03_SPI_OWNERSHIP,
				       "claim single spi_driver instance on controller/chipselect");
	ret = nvt_claim_owner(spi);
	if (ret) {
		begonia_touch_diag_stage_result(NVT_T03_SPI_OWNERSHIP, ret,
						ret == -EBUSY ?
						"chip select already owned; duplicate rejected" :
						"ownership claim failed");
		goto fail_no_owner;
	}
	begonia_touch_diag_stage_result(NVT_T03_SPI_OWNERSHIP, 0,
					"single spi_device owner claimed");
	spi_set_drvdata(spi, ts);
	ret = nvt_ts_probe_common(ts, &spi->dev, spi->dev.of_node);
	if (ret) {
		/* The common path already recorded failure versus deferral. */
		spi_set_drvdata(spi, NULL);
		nvt_release_owner(spi);
		return ret;
	}
	return 0;

fail_no_owner:
	begonia_touch_diag_set_ladder(NVT_LAD_T04_PROBE, NVT_LAD_FAIL, ret,
				      "probe exited with error; inspect prior layers");
	begonia_touch_diag_set_driver(nvt_driver_compatible, ret, false);
	begonia_touch_diag_probe_end(ret);
	return ret;
}

static int nvt_ts_spi_remove(struct spi_device *spi)
{
	struct nvt_ts_data *ts = spi_get_drvdata(spi);

	if (ts) {
		nvt_ts_remove_common(ts);
		spi_set_drvdata(spi, NULL);
	}
	return 0;
}

static struct spi_driver nvt_spi_driver = {
	.driver = {
		.name = NVT_DRV_NAME,
		.of_match_table = nvt_spi_of_match,
		.pm = &nvt_ts_pm_ops,
	},
	.probe = nvt_ts_spi_probe,
	.remove = nvt_ts_spi_remove,
};

static int __init nvt_ts_init(void)
{
	bool dt_child;
	int ret;
	int candidates = 0;

	/* postcore_initcall initializes this too; idempotent explicit barrier. */
	begonia_touch_diag_early_init();
	begonia_touch_diag_stage_result(NVT_T00_CONFIG_COMPILED, 0,
					"Novatek driver compiled; inspect config= and Kconfig for deps");

	/* Inventory BEFORE registration so an unbound/no-match result is visible. */
	bus_for_each_dev(&spi_bus_type, NULL, &candidates, nvt_scan_child);
	dt_child = nvt_dt_has_transport_child();
	if (!dt_child) {
		begonia_touch_diag_set_ladder(NVT_LAD_T00_DT_NODE,
					      NVT_LAD_FAIL, -ENODEV,
					      "no spi child in DT");
		begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER,
					      NVT_LAD_SKIP, -ENODEV,
					      "no spi child in DT; controller binding not probed");
		begonia_touch_diag_set_ladder(NVT_LAD_T02_SPI_CHILD,
					      NVT_LAD_FAIL, -ENODEV,
					      "no spi child in DT");
		begonia_touch_diag_set_ladder(NVT_LAD_T03_DRIVER_MATCH,
					      NVT_LAD_SKIP, -ENODEV,
					      "no spi child in DT; no driver match possible");
	} else {
		begonia_touch_diag_set_ladder(NVT_LAD_T00_DT_NODE,
					      NVT_LAD_PASS, 0,
					      "available touch SPI child node present in DT");
		if (candidates) {
			begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER,
						      NVT_LAD_PASS, 0,
						      "spi_device enumerated under MTK SPI controller");
			begonia_touch_diag_set_ladder(NVT_LAD_T02_SPI_CHILD,
						      NVT_LAD_PASS, 0,
						      "spi_device exists on bus before driver registration");
		} else {
			begonia_touch_diag_set_ladder(NVT_LAD_T01_SPI_CONTROLLER,
						      NVT_LAD_UNKNOWN, 0,
						      "touch DT child present; controller binding not observed");
			begonia_touch_diag_set_ladder(NVT_LAD_T02_SPI_CHILD,
						      NVT_LAD_FAIL, -ENODEV,
						      "DT child present but no spi_device under supported controller");
			begonia_touch_diag_set_ladder(NVT_LAD_T03_DRIVER_MATCH,
						      NVT_LAD_SKIP, -ENODEV,
						      "no spi_device to match");
		}
	}
	if (candidates)
		begonia_touch_diag_stage_result(NVT_T02_SPI_PROVIDER, 0,
						"matching SPI child(ren) present before driver registration");
	else
		begonia_touch_diag_stage_state(NVT_T02_SPI_PROVIDER,
					       NVT_STATE_NOT_PRESENT, 0,
					       "no matching SPI child under mt6765/mt6785 controller pre-probe");

	begonia_touch_diag_stage_begin(NVT_T01_DRIVER_REGISTERED,
				       "register the sole spi_driver and bind matching children");
	ret = spi_register_driver(&nvt_spi_driver);
	begonia_touch_diag_set_driver_registration(ret == 0, ret);
	if (ret) {
		if (candidates)
			begonia_touch_diag_set_ladder(NVT_LAD_T03_DRIVER_MATCH,
						      NVT_LAD_FAIL, ret,
						      "spi_register_driver failed before any match");
		begonia_touch_diag_stage_result(NVT_T01_DRIVER_REGISTERED, ret,
						"spi_register_driver failed");
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
		nvt_panel_registration(false);
#endif
		return ret;
	}
	if (candidates && atomic_read(&nvt_probe_entries) == 0)
		begonia_touch_diag_set_ladder(NVT_LAD_T03_DRIVER_MATCH,
					      NVT_LAD_FAIL, -ENODEV,
					      "spi child exists but spi core never called probe (no match)");
	begonia_touch_diag_stage_result(NVT_T01_DRIVER_REGISTERED, 0,
					"single spi_driver registered");
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	nvt_panel_registration(true);
#endif
	pr_info(NVT_LOG_PREFIX "Novatek NVT-ts SPI driver loaded (sole spi_driver)\n");
	return 0;
}

static void __exit nvt_ts_exit(void)
{
#if IS_ENABLED(CONFIG_BEGONIA_CSOT_LOCKDOWN)
	nvt_panel_registration(false);
#endif
	spi_unregister_driver(&nvt_spi_driver);
}

module_init(nvt_ts_init);
module_exit(nvt_ts_exit);


MODULE_LICENSE("GPL");
MODULE_AUTHOR("Begonia GKI port");
MODULE_DESCRIPTION("Novatek NVT-ts SPI touchscreen driver (NT36672A)");
MODULE_FIRMWARE("novatek_nt36672a_g7_fw01.bin");
MODULE_FIRMWARE("novatek_nt36672a_g7_fw02.bin");
