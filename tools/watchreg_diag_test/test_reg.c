/* Host behavioral tests for P3 regulator live proc rendering.  Compile without
 * BEGONIA_HOST_TEST intentionally exercises the production renderer; core
 * inventory is represented by the stub at bottom, while both real structs and
 * all formatting/audit/lifecycle code of begonia_regulator_diag.c are linked. */
#include <linux/begonia_regulator_diag.h>
#include <linux/regulator/driver.h>
#include <linux/printk.h>
#include <linux/proc_fs.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
char rdt_log[65536]; size_t rdt_log_len;
struct proc_dir_entry wrt_proc_entry; int (*wrt_proc_callback)(struct seq_file *, void *); int wrt_proc_creates;
static int failures;
#define CHECK(x) do { if (!(x)) { printf("FAIL line %d: %s\n", __LINE__, #x); failures++; } } while (0)
static s64 fake_ms=1000;
ktime_t ktime_get(void){return fake_ms;}
int begonia_reg_diag_rdev_is_enabled(struct regulator_dev *r){return r->use_count ? 1 : 0;}
static struct regulator_desc descs[4]; static struct regulation_constraints cons[4];
static struct regulator_dev vs1,vcore,vaux;
static void init(void){memset(descs,0,sizeof(descs));memset(&vs1,0,sizeof(vs1));memset(&vcore,0,sizeof(vcore));memset(&vaux,0,sizeof(vaux));memset(cons,0,sizeof(cons));descs[0].name="vs1";vs1.desc=&descs[0];vs1.constraints=&cons[0];vs1.use_count=1;cons[0].always_on=1;cons[0].boot_on=1;cons[0].valid_ops_mask=0x5f;descs[1].name="vcore";vcore.desc=&descs[1];vcore.constraints=&cons[1];descs[2].name="vaux";vaux.desc=&descs[2];vaux.constraints=NULL;}
/* Real consumers represented by core snapshot: one external and one internal. */
static int snap(unsigned idx, struct begonia_reg_diag_rdev_snapshot *o){memset(o,0,sizeof(*o));if(idx==0){o->identity=&vs1;strcpy(o->name,"vs1");o->constraints_present=true;o->always_on=true;o->boot_on=true;o->valid_ops_mask=0x5f;o->enabled_rc=1;o->use_count=1;o->relation_count=2;o->external_relation_count=1;o->internal_relation_count=1;o->relation_shown=2;strcpy(o->supply_regulator,"vsys");strcpy(o->supply_lookup,"vcharger");strcpy(o->relations[0].supply,"charger-vs1");strcpy(o->relations[0].device,"charger");o->relations[0].enable_count=1;strcpy(o->relations[1].supply,"regulator.3-SUPPLY");strcpy(o->relations[1].device,"regulator.3");o->relations[1].enable_count=1;o->relations[1].internal_supply=true;return 1;}if(idx==1){o->identity=&vcore;strcpy(o->name,"vcore");o->constraints_present=true;o->enabled_rc=-95;strcpy(o->supply_lookup,"vcore_parent");return 1;}if(idx==2){o->identity=&vaux;strcpy(o->name,"vaux");o->enabled_rc=0;return 1;}return 0;}
static unsigned core_count=3;
unsigned int begonia_reg_diag_registered_count(void){return core_count;}
int begonia_reg_diag_rdev_snapshot(unsigned int idx,struct begonia_reg_diag_rdev_snapshot *o){return snap(idx,o);}
int main(void){char out[65536]={0};struct seq_file seq={out,sizeof(out),0};struct begonia_regulator_diag_status st;bool ok;init();begonia_reg_diag_register(&vs1,1);begonia_reg_diag_register(&vcore,1);begonia_reg_diag_register(&vaux,1);begonia_reg_diag_init_scheduled(30000);CHECK(wrt_proc_creates==1);CHECK(wrt_proc_callback!=NULL);fake_ms=31000;begonia_reg_diag_cleanup_enter();begonia_reg_diag_skip(&vs1,"always_on");ok=begonia_reg_diag_examine(&vcore,1);CHECK(ok);begonia_reg_diag_skip(&vcore,ok?"audit_mode":"normal");begonia_reg_diag_cleanup_exit();if(wrt_proc_callback)wrt_proc_callback(&seq,NULL);printf("%s",out);
#define HAS(x) CHECK(strstr(out,(x))!=NULL)
HAS("begonia-regulator-diag v1 readonly=1 source=live_regulator_core registered=3");
HAS("legacy_initial_consumer_supplies=3 legacy_always_on=1");HAS("audit enabled=1 audit_mode=1");HAS("skipped=2");
HAS("name=vs1 enabled=1 state=ENABLED enabled_rc=1 use_count=1");HAS("constraints=present boot_on=1 always_on=1 valid_ops_mask=0x5f");HAS("relations=2 external=1 internal=1");HAS("audit_state=skipped audit_reason=always_on");
HAS("relation regulator=vs1 supply=charger-vs1 device=charger kind=external_consumer enable_count=1");
HAS("relation regulator=vs1 supply=regulator.3-SUPPLY device=regulator.3 kind=internal_supply enable_count=1");
HAS("name=vcore enabled=unknown state=UNKNOWN enabled_rc=-95");HAS("audit_state=skipped audit_reason=audit_mode");HAS("name=vaux enabled=0 state=DISABLED enabled_rc=0");HAS("key_rails vs1=ENABLED vs1_rc=1 vs2=UNAVAILABLE vs2_rc=-1 vcore=UNKNOWN vcore_rc=-95");HAS("constraints=unavailable boot_on=unknown always_on=unknown valid_ops_mask=unknown");HAS("audit_state=pending");HAS("END\n");
begonia_reg_diag_get(&st);CHECK(st.registered==3);CHECK(st.enabled==1);CHECK(st.always_on==1);CHECK(st.vs1_enabled);begonia_reg_diag_unregister(&vaux);core_count--;begonia_reg_diag_get(&st);CHECK(st.registered==2);CHECK(st.consumers==2);CHECK(st.always_on==1);memset(out,0,sizeof(out));seq.len=0;if(wrt_proc_callback)wrt_proc_callback(&seq,NULL);HAS("registered=2 legacy_registered_events=2 legacy_initial_consumer_supplies=2");
if(!failures)printf("PASS regulator_host: live proc snapshot, external/internal relation, unknown hardware status, missing constraints, audit outcomes, unregister accounting\n");return failures?1:0;}
