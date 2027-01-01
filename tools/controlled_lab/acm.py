"""Resolve a present composite ACM by parent devnode, never by COM alias alone."""
import ctypes as c
from ctypes import wintypes as w
import json
import os
import re
import uuid

from . import journal as j, usb_path

PARENT = 'USB\\VID_18D1&PID_D6D8\\' + usb_path.DIAG
GUID = '86e0d1e0-8089-11d0-9ce4-08003e301f73'
CHILD = r'USB\\VID_18D1&PID_D6D8&MI_0([01])\\[A-Z0-9&]+'


def select(children):
    matches = {}
    for instance,service in children:
        m = re.fullmatch(CHILD,instance.upper())
        j.require(m and m[1] not in matches,'unexpected or duplicate composite interface')
        j.require(service.lower()==('usbser' if m[1]=='1' else 'winusb'),'interface driver')
        matches[m[1]] = instance
    j.require(set(matches)=={'0','1'},'incomplete composite')
    return matches['1']


def checked_link(instance,paths,alias):
    m = re.fullmatch(CHILD,instance.upper())
    j.require(m and m[1]=='1' and re.fullmatch(r'COM[1-9][0-9]{0,3}',alias),'ACM identity')
    expected = '\\\\?\\'+instance.replace('\\','#')+'#{'+GUID+'}'
    j.require(len(paths)==1 and paths[0].lower()==expected.lower(),'ambiguous ACM device link')
    return alias,paths[0]


def _interfaces():
    import winreg
    cm = c.WinDLL('cfgmgr32.dll',winmode=0x800)
    dev = w.DWORD()
    def node(fn,arg):
        rc = fn(c.byref(dev),arg,0)
        j.require(rc in (0,13),'devnode query')
        return dev.value if rc==0 else None
    parent = node(cm.CM_Locate_DevNodeW,c.c_wchar_p(PARENT))
    j.require(parent is not None,'missing diagnostic parent')
    child = node(cm.CM_Get_Child,parent)
    children = []
    enum = 'SYSTEM\\CurrentControlSet\\Enum\\'
    while child is not None:
        j.require(len(children)<2 and node(cm.CM_Get_Parent,child)==parent,'unexpected parent')
        buf = c.create_unicode_buffer(512)
        flags,problem = w.DWORD(),w.DWORD()
        j.require(cm.CM_Get_Device_IDW(child,buf,len(buf),0)==0 and
                  cm.CM_Get_DevNode_Status(c.byref(flags),c.byref(problem),child,0)==0 and
                  not problem.value and flags.value & 8 and not flags.value & 0x400,'interface not started')
        j.require(re.fullmatch(CHILD,buf.value.upper()),'unexpected child')
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,enum+buf.value) as key:
            children.append((buf.value,winreg.QueryValueEx(key,'Service')[0]))
        child = node(cm.CM_Get_Sibling,child)
    instance = select(children)
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,enum+instance+'\\Device Parameters') as key:
        alias = winreg.QueryValueEx(key,'PortName')[0]
    guid = c.create_string_buffer(uuid.UUID(GUID).bytes_le)
    links = c.create_unicode_buffer(2048)
    j.require(cm.CM_Get_Device_Interface_ListW(guid,c.c_wchar_p(instance),links,len(links),0)==0,
              'present COM interface list')
    return checked_link(instance,[s for s in links[:].split('\0') if s],alias)


def resolve(serial,port):
    expected = 'diagnostic',j.token(port)
    j.require(os.name=='nt' and j.target(serial) and usb_path.sample(serial)==expected,'wrong parent')
    result = _interfaces()
    j.require(usb_path.sample(serial)==expected,'parent changed')
    return result


def bind(collector,serial,port):
    expected = resolve(serial,port)
    attempted = False
    class Bound(collector.Win32Serial):
        def _device_path(self):
            nonlocal attempted
            j.require(not attempted and self.port==expected[0],'ACM reopen or alias changed')
            attempted = True
            j.require(resolve(serial,port)==expected,'ACM changed before open')
            return expected[1]

        def write(self,data):
            j.require(resolve(serial,port)==expected,'ACM changed before TX')
            return super().write(data)
    return expected[0],Bound


COMMANDS = 'VERSION,UPTIME,USB,RTC,WDT_DETAIL,TOUCH_DETAIL,MT6360,BATTERY_DETAIL,VBIF,REGULATOR_DETAIL,ANDROID_OBS'


def options(collector,alias,out):
    return collector.build_parser().parse_args([
        'collect','--port',alias,'--usb-profile','composite','--fresh-hello','--out',str(out),
        '--duration','310','--commands',COMMANDS,'--detail-periodic','on','--max-sessions','1',
        '--no-usb-events','--no-reconnect','--require-initial-pong','--command-timeout','30',
        '--ping-interval','10','--pong-timeout','5','--handshake-timeout','12'])


def evidence(summary):
    """Quality assessment only; never a device identity or recovery permission."""
    ident = summary['identity']
    fields = dict(proto='3',serial=usb_path.DIAG,vid='0x18d1',pid='0xd6d8',profile='p3d9-combined',
                  combined='BEGONIA-COMBINED-0001',transport='cdc-acm',readonly='1')
    j.require(all(ident.get(k)==v for k,v in fields.items()) and
              re.fullmatch(r'cmd_hello_[0-9a-f]{32}',ident['reason']) and
              summary['simulated'] is False and summary['hello_received'] is True and
              summary['handshake']['fresh_hello_required'] is True and
              summary['close_reason']=='duration_reached','invalid ACM session')
    for source,keys in ((summary,'crc_errors bad_frames dropped_frames terminal_partial_frames'),
                        (summary['win32_rx'],'query_failures error_mask rx_overflow_reports overrun_reports'),
                        (summary['keepalive'],'pongs_late unsolicited_pongs pong_timeouts')):
        j.require(all(type(source[k]) is int and source[k]==0 for k in keys.split()),'ACM loss')
    count = summary['v3_frames']
    keep,cmd = summary['keepalive'],summary['commands']
    j.require(count==summary['frames_received']>0 and keep['pings_sent']==keep['pongs_ok']>0 and
              cmd['completed'] is True and cmd['mode']=='queued' and
              cmd['total']==cmd['sent_count']==cmd['responded_count']>=len(COMMANDS.split(',')) and
              cmd['results']=={'response':cmd['total']},'incomplete ACM exchange')
    return dict(frames=count,responses=cmd['total'],pongs=keep['pongs_ok'])


def capture(db,doc,serial,root,watcher_pid,collector):
    """Use in an isolated experiment process with the staged collector loaded."""
    from pathlib import Path
    from . import dispatch, witness
    session,port = j.token(doc['session']),j.token(doc['port'])
    j.require(root.name==session and root.resolve(strict=True)==root and
              Path(collector.__file__).resolve(strict=True)==root/'experiment/tools/usb_diag_collector/usb_diag_collector.py',
              'private collector required')
    dispatch.verify(db,doc,'recovery',serial,'diagnostic_online',750)
    witness.check(root,session,port,watcher_pid,'online')
    alias,transport = bind(collector,serial,port)
    out = root/'acm'
    # RunContext owns exclusive creation below the private session directory.
    j.require(not out.exists() and not out.is_symlink(), 'ACM output already exists')
    args = options(collector,alias,out)
    collector.TARGET_PID = collector.COMPOSITE_PID
    j.require(collector.collect_live(args,bound_serial=transport)==0,'ACM collector failed')
    return evidence(json.loads((out/'session_001/session_summary.json').read_bytes()))
