#include <linux/begonia_regulator_diag.h>
#include <stdio.h>
int main(void)
{
	struct begonia_regulator_diag_status st = {0};
	begonia_reg_diag_get(&st);
	printf("stub audit=%d\n", begonia_reg_diag_audit_mode());
	return begonia_reg_diag_audit_mode() ? 1 : 0;
}
