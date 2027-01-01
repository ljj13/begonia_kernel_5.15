import unittest
from tools.controlled_lab import touch_dt as dt


class TouchDT(unittest.TestCase):
    def setUp(self):
        c = dt.cell
        self.ts = dict(dt.EXPECTED)
        self.ts.update({dt.GPIO[0]:c(8)+c(2)+c(0),dt.GPIO[1]:c(8)+c(1)+c(0x2001),
                        'pinctrl-0':c(10)+c(11),'pinctrl-1':c(12)+c(13),
                        'pinctrl-names':b'pmx_ts_active\0pmx_ts_suspend\0'})
        self.pins = {'phandle':c(8),'compatible':b'mediatek,mt6785-pinctrl\0','#gpio-cells':c(2)}
        for i,name in enumerate(dt.STATES):
            self.pins[name+'/phandle']=c(10+i)
            self.pins[name+'/pins_cmd_dat/pinmux']=c(256*(1+i%2))

    def test_dynamic_ids(self):
        dt.validate(dt.CFG,self.ts)
        dt.validate_links(self.ts,self.pins)

    def test_override_and_config(self):
        for name in ('novatek,fw-name','novatek,fw-cfg-index','novatek,cfg_2'):
            with self.assertRaises(ValueError): dt.validate((*dt.CFG,name),self.ts)
        for key in (*dt.EXPECTED,*dt.GPIO):
            with self.assertRaises(ValueError): dt.validate(dt.CFG,{**self.ts,key:self.ts[key][:-1]})

    def test_crossed_links(self):
        for key in dt.LINKS:
            with self.assertRaises(ValueError): dt.validate_links({**self.ts,key:self.ts[key][::-1]},self.pins)
        for key in dt.PIN_FILES:
            with self.assertRaises(ValueError): dt.validate_links(self.ts,{**self.pins,key:dt.cell(0)})


if __name__=='__main__':
    unittest.main()
