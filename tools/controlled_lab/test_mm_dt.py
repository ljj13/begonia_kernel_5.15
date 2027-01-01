import unittest
from tools.controlled_lab import mm_dt as d


class MMGraph(unittest.TestCase):
    def setUp(self):
        c,r = d.cells,d.region
        self.tree = {
            d.SCP: [b'mediatek,scpsys\0',b''.join(r(a) for a in (0x10001000,0x10006000,0x1020e000,0x10000000,0x14019000)),c(1),c(42)],
            d.MM: [b'mediatek,mmsys_config\0syscon\0',r(0x14000000),c(1),c(53)],
            d.COMMON: [b'mediatek,smi_common\0',r(0x14019000),c(42,3,53,1),b'scp-dis\0mm-common\0',c(8),c(53)],
            d.LARB: [b'mediatek,smi_larb0\0mediatek,smi_larb\0',r(0x14017000),c(42,3,53,2),b'scp-dis\0mm-larb0\0',c(0)],
        }
        for key,props in d.PROPS.items():
            self.tree[key] = dict(zip(props,self.tree[key]),names=set(props))

    def test_dynamic_providers(self):
        self.assertIn('no retention',d.validate(self.tree))

    def test_conflict(self):
        for key,prop in ((d.SCP,'xiaomi,mm-retained-by-firmware'),(d.MM,'power-domains'),
                         (d.LARB,'mediatek,smi'),(d.COMMON,'phandle')):
            names = self.tree[key]['names']
            names.add(prop)
            with self.assertRaises(ValueError): d.validate(self.tree)
            names.remove(prop)

    def test_alias_and_selectors(self):
        for key,prop,value in ((d.SCP,'reg',self.tree[d.SCP]['reg'][:-16]+d.region(0x10211000)),
                               (d.LARB,'clocks',d.cells(42,3,53,1)),(d.COMMON,'clocks',d.cells(42,2,53,1)),
                               (d.MM,'phandle',d.cells(42)),(d.SCP,'#clock-cells',d.cells(2))):
            node = dict(self.tree[key]); node[prop]=value
            with self.assertRaises(ValueError): d.validate({**self.tree,key:node})
