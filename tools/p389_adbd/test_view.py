# SPDX-License-Identifier: Apache-2.0
import re
import subprocess
import sys
from pathlib import Path
from mt_frames import frames
from mt_view import plot


def main(log):
    lines = Path(log).read_text(errors='replace').splitlines()
    rows = [s for s in lines[lines.index('C113_MT_BEGIN')+1:lines.index('C113_MT_END')]
            if not s.startswith('+ ')]
    dev = int(re.search(r'/event(\d+):', rows[0])[1])
    a,b,c = frames(rows,dev,2,3)
    assert '| ' in plot(a,2400,2400,20,10) and '*' in plot(a,2400,2400,20,10).split('+')[2]
    assert 'x 420  y 801' in plot(b,2400,2400,20,10)
    assert 'Observed 0   Released slots: 1, 0' in plot(c,2400,2400,20,10)
    a['observed'][0]['x'] = None
    assert 'x ?' in plot(a,2400,2400,20,10)
    try:
        plot(b,400,2400,20,10)
    except ValueError:
        pass
    else:
        raise AssertionError('accepted axis overflow')
    cmd=[sys.executable,'-B',str(Path(__file__).with_name('mt_view.py')),'--event',str(dev),
         '--slots','2','--xmax','2400','--ymax','2400','--reports','3','--source','synthetic','--plain']
    wire='\n'.join(rows)+'\n'
    for raw,rc in ((wire,0),(wire[:-1].rsplit('\n',1)[0]+'\n',2),(wire+rows[0]+'\n',2)):
        p=subprocess.run(cmd,input=raw,capture_output=True,text=True,timeout=5)
        assert p.returncode==rc and ('EOF / 3 reports verified' in p.stdout)==(rc==0)
        assert '\033' not in p.stdout and 'SYNTHETIC' in p.stdout
    print('PASS terminal rendering: collision, axes, delta, release, incomplete and excess reports')


if __name__=='__main__':
    main(sys.argv[1])
