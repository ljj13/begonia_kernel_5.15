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
		 * A negative x0 is an SMCCC error (for example
		 * SMCCC_RET_NOT_SUPPORTED when the firmware has no handler).
		 * MT67XX_RNG_MAGIC is an SMC64 call on arm64.  The vendor's
		 * u32 consumers also show that each success register supplies
		 * one 32-bit word; a negative 64-bit x0 therefore cannot be a
		 * zero-extended random word.
		 *
		 * MediaTek's upstream submission discussion states that an
		 * all-zero return indicates a hardware failure.  A stuck-zero
		 * RNG must not be credited as entropy, so do not consume or
		 * return any word from this block.
		 */
		if ((long)res.a0 < 0 ||
		    !(res.a0 | res.a1 | res.a2 | res.a3)) {
			if (copied)
				return (int)copied;
			return -EIO;
		}

		words[0] = (u32)res.a0;
		words[1] = (u32)res.a1;
		words[2] = (u32)res.a2;
		words[3] = (u32)res.a3;
		memcpy((u8 *)buf + copied, words, sizeof(words));
		copied += MT67XX_RNG_BLOCK_SIZE;
	}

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

	ret = devm_hwrng_register(&pdev->dev, rng);
	if (ret)
		dev_err(&pdev->dev, "failed to register hwrng: %d\n", ret);
	return ret;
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
