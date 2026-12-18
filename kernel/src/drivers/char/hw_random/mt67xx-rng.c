// SPDX-License-Identifier: GPL-2.0-only
/*
 * MediaTek MT67xx TrustZone-backed hardware RNG driver.
 *
 * Based on the MediaTek vendor driver drivers/char/hw_random/mt67xx-rng.c.
 * On the MT6785 the RNG is not memory mapped to the normal world: firmware
 * returns four 32-bit words through a MediaTek SIP SMC.
 *
 * The vendor driver consumes all four SMC return registers without checking
 * them.  Here, an all-zero response (the failure indication described by
 * MediaTek in the upstream mtk-sec-rng review) and an SMCCC error status are
 * rejected instead of being fed to the hwrng core as entropy.
 */

#include <linux/arm-smccc.h>
#include <linux/hw_random.h>
#include <linux/module.h>
#include <linux/of.h>
#include <linux/platform_device.h>
#include <linux/soc/mediatek/mtk_sip_svc.h>
#include <linux/string.h>
#include <linux/types.h>

#define MT67XX_RNG_MAGIC		0x74726e67
#define MT67XX_RNG_SMC_FUNC		0x26a
#define MT67XX_RNG_SMC_ID		MTK_SIP_SMC_CMD(MT67XX_RNG_SMC_FUNC)
#define MT67XX_RNG_WORDS		4
#define MT67XX_RNG_BLOCK_SIZE		(sizeof(u32) * MT67XX_RNG_WORDS)

/*
 * Distinguish an SMCCC error or a stuck-zero block from entropy.
 *
 * MT67XX_RNG_SMC_ID is an SMC64 call, so a conforming firmware reports an
 * error as a small canonical negative s64 in x0.  Testing bit 63 alone would
 * also reject a legitimate full 64-bit random word about half of the time
 * (the vendor driver only consumes the low 32 bits of each register, which
 * does not prove the upper halves are always zero).  Accept any non-error
 * value instead; the chance of a random x0 matching an SMCCC error code is
 * negligible.  A zero-extended 32-bit negative error is also caught.
 */
static bool mt67xx_rng_smc_failed(const struct arm_smccc_res *res)
{
	s64 status = (s64)res->a0;

	if (!(res->a0 | res->a1 | res->a2 | res->a3))
		return true;

	if (status < 0 && status >= -4096)
		return true;

	if (!(res->a0 >> 32) && (s32)res->a0 < 0 && (s32)res->a0 >= -4096)
		return true;

	return false;
}

static int mt67xx_rng_read(struct hwrng *rng, void *buf, size_t max, bool wait)
{
	size_t copied = 0;

	(void)rng;
	(void)wait;

	while (max - copied >= MT67XX_RNG_BLOCK_SIZE) {
		struct arm_smccc_res res;
		u32 words[MT67XX_RNG_WORDS];

		/*
		 * x0 is the SMC function ID and x1 carries the MT67xx TRNG
		 * service selector "trng" (0x74726e67).  The vendor client
		 * passes zero in x2-x7.  The firmware returns four words in
		 * x0-x3 through the normal arm_smccc_smc() result structure.
		 */
		arm_smccc_smc(MT67XX_RNG_SMC_ID, MT67XX_RNG_MAGIC,
			      0, 0, 0, 0, 0, 0, &res);

		/*
		 * Reject an SMCCC error (for example SMCCC_RET_NOT_SUPPORTED when
		 * the firmware has no handler) and an all-zero block: MediaTek's
		 * upstream submission discussion states that an all-zero return
		 * indicates a hardware failure.  Do not consume or return any word
		 * from a rejected block.
		 */
		if (mt67xx_rng_smc_failed(&res)) {
			if (copied)
				return (int)copied;
			if (res.a0)
				pr_warn_once("mt67xx-rng: firmware rejected SMC %#x (status %#llx); no entropy returned\n",
					     MT67XX_RNG_SMC_ID, (u64)res.a0);
			else
				pr_warn_once("mt67xx-rng: firmware returned an all-zero block; no entropy returned\n");
			return -EIO;
		}

		words[0] = (u32)res.a0;
		words[1] = (u32)res.a1;
		words[2] = (u32)res.a2;
		words[3] = (u32)res.a3;
		memcpy((u8 *)buf + copied, words, sizeof(words));
		copied += MT67XX_RNG_BLOCK_SIZE;
	}

	/* One-line proof that the SMC path actually served entropy; never logs bytes. */
	if (copied)
		pr_info_once("mt67xx-rng: first SMC %#x read returned %zu bytes\n",
			     MT67XX_RNG_SMC_ID, copied);

	return (int)copied;
}

static int mt67xx_rng_probe(struct platform_device *pdev)
{
	struct hwrng *rng;
	int ret;

	/*
	 * With COMPILE_TEST on a non-SMCCC architecture, arm_smccc_smc() is
	 * an all-zero stub.  Do not register an hwrng backed by that stub.
	 */
	if (!IS_ENABLED(CONFIG_HAVE_ARM_SMCCC))
		return -ENODEV;

	rng = devm_kzalloc(&pdev->dev, sizeof(*rng), GFP_KERNEL);
	if (!rng)
		return -ENOMEM;

	rng->name = KBUILD_MODNAME;
	rng->read = mt67xx_rng_read;
	/* Same self-declared quality as the vendor driver. */
	rng->quality = 900;

	dev_info(&pdev->dev, "matched compatible \"mediatek,mt67xx-rng\"\n");

	ret = devm_hwrng_register(&pdev->dev, rng);
	if (ret) {
		dev_err(&pdev->dev, "failed to register hwrng: %d\n", ret);
		return ret;
	}

	dev_info(&pdev->dev,
		 "registered hwrng \"%s\" quality=%u; device /dev/hw_random, state /sys/class/misc/hw_random/rng_current\n",
		 rng->name, rng->quality);
	return 0;
}

static const struct of_device_id mt67xx_rng_of_match[] = {
	{ .compatible = "mediatek,mt67xx-rng" },
	{ }
};
MODULE_DEVICE_TABLE(of, mt67xx_rng_of_match);

static struct platform_driver mt67xx_rng_driver = {
	.probe = mt67xx_rng_probe,
	.driver = {
		.name = KBUILD_MODNAME,
		.of_match_table = mt67xx_rng_of_match,
	},
};
module_platform_driver(mt67xx_rng_driver);

MODULE_DESCRIPTION("MediaTek MT67xx TrustZone Random Number Generator Driver");
MODULE_AUTHOR("MediaTek Inc.");
MODULE_LICENSE("GPL");
