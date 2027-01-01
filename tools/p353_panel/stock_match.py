"""Feed one ephemeral 8+56+32 byte stock comparison to the actual driver predicates."""
from pathlib import Path
import subprocess
import sys
import tempfile

src = Path(__file__).resolve().parents[2]/'kernel/src/drivers/input/touchscreen/novatek'
protocol = (src/'nvt_ts_protocol.h').read_text()
code = protocol[protocol.index('static inline int nvt_panel_index('):protocol.index('/* Stock INT_TRIGGER_TYPE')]
program = '''
#include <stdbool.h>
#include <string.h>
#include <stdio.h>
#include <errno.h>
#include "nvt_e72.h"
#define NVT_RC_ENODEV (-ENODEV)
#define NVT_RC_EINVAL (-EINVAL)
''' + code + '''
int main(void) {
    unsigned char data[96];
    if (fread(data,1,sizeof(data),stdin)!=sizeof(data) || getchar()!=EOF) return 2;
    int index=nvt_panel_index(data,8);
    if (index!=0 || !nvt_e72_csot(data+8,56) || nvt_image_match(index,118784,data+64)) return 3;
    puts("STOCK_CACHE_CSOT_INDEX_0 + LK_CSOT + REPORT_FW01: agree; no live 5.15 measurement");
    return 0;
}
'''
with tempfile.TemporaryDirectory() as tmp:
    exe = Path(tmp)/'stock-match'
    subprocess.run(['cc','-Wall','-Werror','-std=c11','-I',src,'-x','c','-','-o',exe],
                   input=program,text=True,check=True)
    sys.exit(subprocess.run([exe],input=sys.stdin.buffer.read(97),timeout=4).returncode)
