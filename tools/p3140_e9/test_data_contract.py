import io
from unittest import TestCase, main
from unittest.mock import Mock

from data_contract import inspect, read_fstab


SOURCE = '/dev/block/platform/bootdevice/by-name/userdata'
FLAGS = 'wait,quota,latemount,fileencryption=aes-256-xts:aes-256-cts:v1'
FSTAB = (f'{SOURCE} /data ext4 noatime,inlinecrypt {FLAGS}\n'
         f'{SOURCE} /data f2fs noatime,inlinecrypt {FLAGS},fsverity\n')
CONFIG = ''.join('CONFIG_' + k + '=y\n' for k in (
    'FS_ENCRYPTION FS_ENCRYPTION_ALGS CRYPTO_XTS CRYPTO_AES CRYPTO_CBC CRYPTO_CTS '
    'FS_ENCRYPTION_INLINE_CRYPT BLK_INLINE_ENCRYPTION QUOTA QUOTACTL EXT4_FS '
    'EXT4_FS_SECURITY F2FS_FS F2FS_FS_SECURITY FS_VERITY').split())


class DataContract(TestCase):
    def test_both_alternatives_and_optional_paths(self):
        outcome = inspect('# ignored\n' + FSTAB, CONFIG)
        self.assertEqual(outcome['result'], 'STATIC_MATCH')
        self.assertEqual(outcome['optional_paths']['CONFIG_SCSI_UFS_CRYPTO'], 'absent')
        self.assertIn('ufs_keyslots', outcome['unverified'])

    def test_inlinecrypt_not_proven_by_mount_flag(self):
        config = CONFIG.replace('CONFIG_FS_ENCRYPTION_INLINE_CRYPT=y',
                                '# CONFIG_FS_ENCRYPTION_INLINE_CRYPT is not set')
        result = inspect(FSTAB, config)
        self.assertEqual(result['result'], 'BUILTIN_GAP')
        for row in result['alternatives'].values():
            self.assertEqual(row['not_builtin'], {'CONFIG_FS_ENCRYPTION_INLINE_CRYPT': 'n'})

    def test_module_and_absence_are_distinct(self):
        config = CONFIG.replace('CONFIG_FS_VERITY=y', '').replace('EXT4_FS=y', 'EXT4_FS=m')
        rows = inspect(FSTAB, config)['alternatives']
        self.assertEqual(rows['ext4']['not_builtin'], {'CONFIG_EXT4_FS': 'm'})
        self.assertEqual(rows['f2fs']['not_builtin'], {'CONFIG_FS_VERITY': 'absent'})

    def test_reject_changed_input_contract(self):
        for text in (FSTAB + FSTAB, FSTAB.splitlines()[0], FSTAB.replace('v1', 'v2'),
                     FSTAB.replace('inlinecrypt', 'noinlinecrypt'), FSTAB.replace(SOURCE, '/other'),
                     FSTAB.replace('fsverity', 'nofsverity'), FSTAB.replace('wait', 'fileencryption=x')):
            with self.subTest(text=text), self.assertRaises(ValueError):
                inspect(text, CONFIG)
        with self.assertRaises(ValueError):
            inspect(FSTAB, CONFIG + '# CONFIG_FS_VERITY is not set\n')

    def test_truncated_or_wrong_boot(self):
        header = bytearray(2048)
        header[:8] = b'ANDROID!'
        header[16:20] = (100).to_bytes(4, 'little')
        header[36:40] = (2048).to_bytes(4, 'little')
        header[40:44] = (2).to_bytes(4, 'little')
        for content in (b'', header, bytes(2048)):
            image = Mock()
            image.open.return_value = io.BytesIO(content)
            with self.assertRaises(ValueError):
                read_fstab(image)


if __name__ == '__main__':
    main()
