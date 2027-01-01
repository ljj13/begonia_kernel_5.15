import io
import stat
import unittest
from unittest.mock import patch

if __package__:
    from . import first_stage_paths as p
else:
    import first_stage_paths as p


def entry(name, data=b'x', mode=stat.S_IFREG):
    return dict(name=name, mode=mode, nlink=1, data=data)


def fixture():
    lines = []
    for name, avb in p.LOGICAL.items():
        keys = ',avb_keys=/avb/q-gsi.avbpubkey:/avb/r-gsi.avbpubkey' if name == 'system' else ''
        lines.append(f'{name} /{name} erofs ro wait,{avb},logical,first_stage_mount{keys}')
    return [entry('fstab.mt6785', '\n'.join(lines).encode()), entry('init', b'avb_keys='),
            entry('avb', b'', stat.S_IFDIR), entry('avb/q-developer-gsi.avbpubkey'),
            entry('avb/r-gsi.avbpubkey')]


class FirstStage(unittest.TestCase):
    def test_non_matching_filename(self):
        result = p.inspect(fixture())
        self.assertEqual(result['missing'], ['/avb/q-gsi.avbpubkey'])
        self.assertEqual(result['result'], 'RAMDISK_PATH_GAP')
        self.assertEqual(result['logical']['vendor']['avb'], 'avb=vbmeta')

    def test_matching_names_not_trust(self):
        result = p.inspect(fixture() + [entry('avb/q-gsi.avbpubkey')])
        self.assertEqual(result['result'], 'LITERAL_PATHS_ONLY')
        self.assertIn('root_vbmeta_chain', result['unverified'])

    def test_ambiguous_cpio(self):
        for extra in (entry('./avb/r-gsi.avbpubkey'), entry('avb/../q'),
                      entry('avb/q-gsi.avbpubkey', mode=stat.S_IFLNK), entry('avb/empty', b'')):
            with self.assertRaises(ValueError):
                p.inspect(fixture() + [extra])

    def test_fstab_drift(self):
        for old, new in ((b'avb=vbmeta', b'avb'), (b'first_stage_mount', b'nofail'),
                         (b'/avb/q-', b'/avb/../q-'), (b'avb_keys=', b'avb_keys=,'),
                         (b'odm /odm', b'system /odm'), (b'logical', b'logical,logical')):
            items = fixture()
            items[0]['data'] = items[0]['data'].replace(old, new, 1)
            with self.assertRaises(ValueError):
                p.inspect(items)

    def test_changed_candidate_rejected(self):
        with patch.object(p, 'read_boot', side_effect=[(b'a', ['system']), (b'b', ['system'])]), \
                patch.object(p, 'unpack', return_value=fixture()), self.assertRaises(ValueError):
            p.compare('original', 'candidate')

    def test_conflicting_super(self):
        h = dict(header_version=2, page_size=2048, cmdline_raw=b'androidboot.super_partition=system',
                 extra_raw=b'androidboot.super_partition=super')
        with patch.object(p, 'parse_header', return_value=h), \
                patch.object(p, 'header_layout', return_value={'ramdisk': (2048, 2050)}), \
                patch.object(p.Path, 'open', return_value=io.BytesIO(bytes(2050))), \
                self.assertRaisesRegex(ValueError, 'super_partition'):
            p.read_boot(p.Path('fixture'))


if __name__ == '__main__':
    unittest.main()
