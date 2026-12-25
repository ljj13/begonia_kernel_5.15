#ifndef _GDT_SHIM_OF_H
#define _GDT_SHIM_OF_H
struct device_node { const char *name; };
struct of_phandle_args { struct device_node *np; int args_count; unsigned int args[16]; };
struct device_node *of_find_compatible_node(struct device_node *from, const char *type, const char *compat);
void of_node_put(struct device_node *np);
#endif
