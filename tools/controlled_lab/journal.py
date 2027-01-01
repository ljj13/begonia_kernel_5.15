"""Persistent serial interlock. No ADB/fastboot execution or policy issuance here.

Only the station calls this module after checking pinned actors and live evidence.
An intent commits BEFORE dispatch. Missing results are never treated as failures
that can be retried. Production has one machine path, not a path per checkout.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

TARGET = '9b6f0d2c7f4e7a2660e08c45090be6fef52374fccf8c601c9772bb19618bc2e2'
STOCK = '4fe9e8460b5582e75d623a3c95579b974edc7e6cea82f2dee87de83f4e9a0d84'
SIZE = 67108864


def require(condition, msg):
    if not condition:
        raise ValueError(msg)


def machine_db():
    require(os.name == 'nt', 'Windows station required')
    path = ctypes.create_unicode_buffer(260)
    require(ctypes.windll.shell32.SHGetFolderPathW(None, 35, None, 0, path) == 0, 'ProgramData')
    root = Path(path.value) / 'Begonia-Controlled-Lab'
    root.mkdir(mode=0o700, exist_ok=True)
    require(root.is_dir() and root.resolve() == root and not root.lstat().st_file_attributes & 1024, 'redirect')
    file = root / 'journal.sqlite'
    require(not file.is_symlink() and (not file.exists() or (file.is_file() and
            not file.lstat().st_file_attributes & 1024 and file.stat().st_nlink == 1)), 'journal redirect')
    return _connect(file)


def _connect(path):
    db = sqlite3.connect(path, timeout=5, isolation_level='IMMEDIATE')
    db.execute('PRAGMA synchronous=FULL')
    db.execute('PRAGMA foreign_keys=ON')
    db.executescript('''
    CREATE TABLE IF NOT EXISTS runs(
      session TEXT PRIMARY KEY, serial TEXT NOT NULL, candidate TEXT NOT NULL,
      phase TEXT NOT NULL, created INTEGER NOT NULL);
    CREATE UNIQUE INDEX IF NOT EXISTS active_serial ON runs(serial)
      WHERE phase NOT IN ('closed', 'cancelled');
    CREATE TABLE IF NOT EXISTS grants(
      session TEXT REFERENCES runs(session), role TEXT NOT NULL,
      pin TEXT UNIQUE NOT NULL, nonce TEXT UNIQUE NOT NULL, PRIMARY KEY(session,role));
    CREATE TABLE IF NOT EXISTS events(
      session TEXT REFERENCES runs(session), phase TEXT NOT NULL,
      at_ns INTEGER NOT NULL, evidence TEXT NOT NULL, PRIMARY KEY(session,phase));
    ''')
    return db


def token(value):
    require(isinstance(value, str) and re.fullmatch('[a-f0-9]{64}', value), 'invalid digest')
    return value


def reserve(db, serial, candidate):
    require(target(serial) and token(candidate) != STOCK, 'wrong device or candidate')
    session = secrets.token_hex(32)
    with db:
        db.execute('INSERT INTO runs VALUES(?,?,?,?,?)', (session, TARGET, candidate, 'reserved', time.time_ns()))
    return session


def target(serial):
    return type(serial) is str and serial.isascii() and hashlib.sha256(serial.encode()).hexdigest() == TARGET


def _advance(db, session, before, after, evidence):
    cursor = db.execute('UPDATE runs SET phase=? WHERE session=? AND serial=? AND phase=?',
                        (after, token(session), TARGET, before))
    require(cursor.rowcount == 1, 'unexpected session or phase: ' + before)
    db.execute('INSERT INTO events VALUES(?,?,?,?)', (session, after, time.time_ns(), token(evidence)))


def bind(db, session, experiment_pin, experiment_nonce, recovery_pin, recovery_nonce):
    items = (experiment_pin, experiment_nonce, recovery_pin, recovery_nonce)
    require(len(set(items + (session,))) == 5, 'cross-role reuse')
    with db:
        _advance(db, session, 'reserved', 'bound', experiment_pin)
        for role, pin, nonce in [('experiment', experiment_pin, experiment_nonce),
                                 ('recovery', recovery_pin, recovery_nonce)]:
            db.execute('INSERT INTO grants VALUES(?,?,?,?)', (session, role, token(pin), token(nonce)))


def cancel_before_write(db, session, evidence):
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT phase FROM runs WHERE session=?', (session,)).fetchone()
        require(row and row[0] in ('reserved','bound'), 'cannot cancel after intent')
        _advance(db, session, row[0], 'cancelled', evidence)


def consume(db, session, role, pin, nonce, serial, partition, image):
    require(target(serial) and partition == 'boot', 'target')
    require(role in ('experiment','recovery'), 'role')
    with db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('''SELECT candidate FROM runs JOIN grants USING(session)
                            WHERE session=? AND role=? AND pin=? AND nonce=?''',
                         (session, role, pin, nonce)).fetchone()
        require(row and image == (STOCK if role == 'recovery' else row[0]), 'binding')
        before = 'bound' if role == 'experiment' else 'returned'
        _advance(db, session, before, role + '_unknown', image)


def record(db, session, event, evidence):
    # Only the successful postcondition advances each stage. There is no reset.
    prior = {'experiment_written':'experiment_unknown', 'diagnostic_online':'experiment_written',
             'returned':'diagnostic_online', 'recovery_written':'recovery_unknown'}
    require(event in prior, 'unrecognized event')
    with db:
        _advance(db, session, prior[event], event, evidence)


def close_verified(db, session, serial, product, kernel, completed, verified, size, readback):
    require(target(serial) and (product, completed, verified, size, readback) ==
            ('begonia', '1', 'green', SIZE, STOCK) and
            kernel == '4.14.356-openela-rc1-Suzakukernel-V2', 'stock readback or health')
    with db:
        _advance(db, session, 'recovery_written', 'closed', readback)
