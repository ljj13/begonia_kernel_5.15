#!/usr/bin/env python3
"""Offline vendor FDT resource preflight: no MMIO, rfkill, firmware or devices."""
import json,subprocess,sys
from pathlib import Path

def inspect(fdt):
    def get(n,k,t='x'):
        return subprocess.check_output(['fdtget','-t',t,str(fdt),n,k],text=True).strip()
    def cells(n,k):return [int(v,16) for v in get(n,k).split()]
    def need(condition,label):
        if not condition:raise ValueError(label)
    def enabled(n):
        props=subprocess.check_output(['fdtget','-p',str(fdt),n],text=True).splitlines()
        if 'status' in props:need(get(n,'status','s') in ('ok','okay'),n+' disabled')
        return props
    need('mediatek,MT6785' in get('/','compatible','s').split(),'soc')
    wifi='/wifi@18000000';bt='/btif@1100c000';conn='/consys@18002000'
    infra='/infracfg_ao@10001000';scp='/scpsys@10001000'
    for n,compat in [(wifi,'mediatek,wifi'),(bt,'mediatek,btif'),(conn,'mediatek,mt6785-consys'),(infra,'mediatek,infracfg_ao'),(scp,'mediatek,scpsys')]:
        enabled(n);need(compat in get(n,'compatible','s').split(),n)
    def regions(n,count):
        a=cells(n,'reg');need(len(a)==count*4,n+' resources');out=[]
        for i in range(0,len(a),4):
            h,b,z,s=a[i:i+4];need(not h and not z and s and b+s<=2**32,n+' range');out.append((b,b+s))
        return out
    w,=regions(wifi,1);r=regions(conn,12);b=regions(bt,3)
    need(w==(0x18000000,0x18100000) and r[0][0]==0x18002000,'CONSYS aperture')
    need(b==[(0x1100c000,0x1100d000),(0x11000b80,0x11000c00),(0x11000c00,0x11000c80)],'BTIF/APDMA')
    for n,irqs in [(wifi,[0,322,8]),(bt,[0,138,8,0,155,8,0,154,8]),(conn,[0,321,8,0,78,8,0,323,1])]:need(cells(n,'interrupts')==irqs,n+' irq')
    ph,=cells(infra,'phandle');sh,=cells(scp,'phandle');need(ph and sh and ph!=sh,'clock identity')
    for n,names,ids in [(bt,['btifc','apdmac'],[ph,27,ph,43]),(conn,['conn','ccif'],[sh,2,ph,102])]:
        need(get(n,'clock-names','s').split()==names and cells(n,'clocks')==ids,n+' clocks')
    for sub,size,c in [('wifi',3,'shared-dma-pool'),('consys',4,'mediatek,consys-reserve-memory')]:
        n='/reserved-memory/'+sub+'-reserve-memory';props=enabled(n)
        need(get(n,'compatible','s')==c and 'no-map' in props and 'reusable' not in props,n+' policy')
        need(cells(n,'size')==[0,size<<20] and cells(n,'alignment')==[0,1<<24] and cells(n,'alloc-ranges')==[0,0x40000000,0,0x80000000],n+' geometry')
        if sub=='wifi':need(cells(wifi,'memory-region')==cells(n,'phandle')!=[0],n+' link')
    overlap=[i for i,(lo,hi) in enumerate(r) if max(lo,w[0])<min(hi,w[1])]
    return dict(verified='DT shape only',wifi_overlaps_consys_reg_indices=overlap,independent_whole_wifi_claim_allowed=not overlap,btif_dma_windows=len(b)-1,radio_ready=False)
if __name__=='__main__':print(json.dumps(inspect(Path(sys.argv[1])),indent=2))
