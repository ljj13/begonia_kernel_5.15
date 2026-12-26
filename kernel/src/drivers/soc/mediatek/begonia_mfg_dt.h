/* SPDX-License-Identifier: GPL-2.0-only */
/* Called only on the private FDT after MT6359 regulator conversion. */
static bool __init mfg_available(const void *fdt, int node)
{
	int len;
	const char *s;

	if (node < 0)
		return false;
	s = fdt_getprop(fdt, node, "status", &len);
	return s ? len == 5 && !memcmp(s, "okay", 5) : len == -FDT_ERR_NOTFOUND;
}

static int __init begonia_mfg_bind(void *fdt)
{
	static const char * const nodes[] = { "buck_vgpu11", "buck_vpu" };
	static const char * const supplies[] = { "vgpu11-supply", "vpu-supply" };
	const char *path = "/pwrap@1000d000/mt6359-pmic/regulators";
	int gp = fdt_path_offset(fdt, "/gpufreq");
	int reg = fdt_path_offset(fdt, path);
	int i, j, len, ret, present = 0;
	u32 handles[2];

	if (!mfg_available(fdt, gp) || !mfg_available(fdt, reg) ||
	    !mfg_available(fdt, fdt_parent_offset(fdt, reg)) ||
	    !mfg_available(fdt, fdt_path_offset(fdt, "/pwrap@1000d000")) ||
	    fdt_node_check_compatible(fdt, 0, "mediatek,MT6785") ||
	    fdt_node_check_compatible(fdt, reg, "mediatek,mt6359-regulator") ||
	    fdt_node_check_compatible(fdt, gp, "mediatek,mt6785-gpufreq") ||
	    fdt_node_offset_by_compatible(fdt, -1, "xiaomi,simtray-status") < 0)
		return -ENODEV;

	for (i = 0; i < 2; i++) {
		int rail = fdt_subnode_offset(fdt, reg, nodes[i]);
		const char *s, *name = nodes[i] + 5;
		const fdt32_t *old;

		if (!mfg_available(fdt, rail))
			return -ENODEV;
		s = fdt_getprop(fdt, rail, "regulator-name", &len);
		if (!s || len != (int)strlen(name) + 1 || memcmp(s, name, len))
			return -EINVAL;
		handles[i] = fdt_get_phandle(fdt, rail);
		if (!handles[i] || handles[i] == ~0U ||
		    begonia_phandle_uses(fdt, handles[i]) != 1)
			return -EINVAL;
		old = fdt_getprop(fdt, gp, supplies[i], &len);
		if (old) {
			if (len != 4 || fdt32_to_cpu(*old) != handles[i])
				return -EEXIST;
			present++;
		} else if (len != -FDT_ERR_NOTFOUND) {
			return -EINVAL;
		}
	}
	if (present)
		return present == 2 ? 0 : -EEXIST;

	for (i = 0; i < 2; i++) {
		ret = fdt_setprop_u32(fdt, gp, supplies[i], handles[i]);
		if (ret) {
			for (j = 0; j < i; j++)
				if (fdt_delprop(fdt, gp, supplies[j]))
					return -EUCLEAN;
			return -ENOSPC;
		}
	}
	return 0;
}
