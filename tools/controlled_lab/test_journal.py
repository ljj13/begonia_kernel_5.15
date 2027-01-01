import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import hashlib
from pathlib import Path
import journal as j

SERIAL = 'lab-fixture'


class Journal(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(j, 'TARGET', hashlib.sha256(SERIAL.encode()).hexdigest()))
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.path = Path(td.name) / 'journal.sqlite'
        self.db = self.connection()
        self.other = self.connection()
        self.image = 'a'*64
        self.keys = tuple(x*64 for x in '1234')
        self.s = j.reserve(self.db, SERIAL, self.image)
        j.bind(self.db, self.s, *self.keys)
        self.exp = (self.s, 'experiment', *self.keys[:2], SERIAL, 'boot', self.image)
        self.rec = (self.s, 'recovery', *self.keys[2:], SERIAL, 'boot', j.STOCK)

    def connection(self):
        db = j._connect(self.path)
        self.addCleanup(db.close)
        return db

    def test_unknown_blocks_new_run_after_restart(self):
        j.consume(self.db, *self.exp)
        self.db.close()
        db = self.connection()
        with self.assertRaises(sqlite3.IntegrityError): j.reserve(db, SERIAL, self.image)
        with self.assertRaises(ValueError): j.consume(db, *self.exp)
        with self.assertRaises(ValueError): j.consume(db, *self.rec)
        with self.assertRaises(ValueError): j.cancel_before_write(db, self.s, self.image)

    def test_binding(self):
        for i, value in enumerate(['b'*64,'recovery',self.keys[2], self.keys[3], 'other','vbmeta',j.STOCK]):
            args = list(self.exp)
            args[i] = value
            with self.assertRaises(ValueError): j.consume(self.other, *args)
        j.consume(self.db, *self.exp)

    def test_closed_loop(self):
        with self.assertRaises(ValueError): j.consume(self.other, *self.rec)
        j.consume(self.db, *self.exp)
        j.record(self.db, self.s, 'experiment_written', 'b'*64)
        with self.assertRaises(ValueError): j.record(self.other, self.s, 'returned', 'c'*64)
        j.record(self.other, self.s, 'diagnostic_online', 'd'*64)
        j.record(self.other, self.s, 'returned', 'e'*64)
        j.consume(self.other, *self.rec)
        with self.assertRaises(ValueError): j.consume(self.db, *self.rec)
        health = (SERIAL,'begonia','4.14.356-openela-rc1-Suzakukernel-V2','1','green',j.SIZE,j.STOCK)
        with self.assertRaises(ValueError): j.close_verified(self.db, self.s, *health)
        j.record(self.other, self.s, 'recovery_written', 'f'*64)
        for i in range(len(health)):
            bad = list(health); bad[i] = 'invalid'
            with self.assertRaises(ValueError): j.close_verified(self.db, self.s, *bad)
        with self.assertRaises(sqlite3.IntegrityError): j.reserve(self.db, SERIAL, self.image)
        j.close_verified(self.db, self.s, *health)
        new = j.reserve(self.other, SERIAL, self.image)
        with self.assertRaises(sqlite3.IntegrityError): j.bind(self.other, new, *self.keys)
        j.cancel_before_write(self.other, new, self.image)


if __name__ == '__main__':
    unittest.main()
