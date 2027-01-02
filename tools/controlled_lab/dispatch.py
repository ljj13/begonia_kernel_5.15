"""Single-use controlled-lab dispatch. No CLI, no arbitrary partitions or commands.

An offline PASS alone does not enable an image. ENABLED must be reviewed for
unattended risk independently, after the station drill, before issuing a pair.
"""
import hashlib
import json
import os
import secrets
import time

from . import journal as j, stock, usb_path, witness
from ..e5_experiment.gate import PinnedImage
from ..e5_experiment.windows_fastboot import WindowsFastbootAdapter

# Separate grants for the C139 baseline and read-only DIS trials.
ENABLED = {
    'fast': ('58904d83aea5704e8bdd7cf97ecd3c2ab3a3e4874c5eb086941017e7d6bd82b3', 17258496),
    'dis161': ('ff42118605807f9b0ed7774fa3dafa8171026c937c59c1db3c0e9290f297f9e4', 17260544),
    'dis163': ('f70636e8ec315bec638d4859f855810ad0b70538be05e223a2c73e47441fd0bd', 17260544),
    'dis166': ('d2444877b289ab35ff1dbda2dde3b80fda303e5ed42ac9d1f8db32e9b7e85c7f', 17262592),
    'dis167': ('a1dedfec1c70a6ff9242204c632a39fd6802b947f1d8168e84826994630d05b5', 17262592),
    # C169: one-shot inherited MM clock vote; never cleared after enable.
    'dis169': ('4afab88fefcad8045905f1c8e8336abdcabe7becf0c680b69716ab5bbb59425b', 17268736),
    # C170: same pinned kernel, corrected built-in parameter name.
    'dis170': ('081b85ba1bf6f607638ebdefd73b6c35feac4197bfd3724c31274b94bdc842fe', 17268736),
    # C171: independent session and grant to verify the hardened watcher on
    # the same already-tested binary (no new kernel or image bytes).
    'dis171': ('081b85ba1bf6f607638ebdefd73b6c35feac4197bfd3724c31274b94bdc842fe', 17268736),
    # C172: inherited DIS clock pin plus the opt-in MM SPM power hold probe.
    'dis172': ('c4dd1cc495bdaae0b0523b4aa094b1421204a58456c328905a2f7bd64139dd50', 17268736),
    # C173: independent session/grant on the same pinned C172 kernel to
    # verify the watcher fix for transient completion/verification properties.
    'dis173': ('c4dd1cc495bdaae0b0523b4aa094b1421204a58456c328905a2f7bd64139dd50', 17268736),
    'dis174': ('d6b7e0edeef67fcae7e85aa34a4558ab038ebdddcf23c436c2766cfa66bbde63', 17270784),
    # C175: C174 semantics corrected for BUS_PROT_WR_IGN. Success here means
    # the five releases were issued, not that stale MM STA1 or COMMON/LARB
    # became accessible.
    'dis175': ('9c09181d0416f712ebc12dc315415b95fa9548cd4a1c861b435abca5bae5b96d', 17272832),
    # C176: narrow opt-in inherited MM SMI gate votes after the pin/hold/bus
    # chain. The grant is fresh and the image is independently verified.
    'dis176': ('aa8756b1c9d43c617b179f32997af26ae8d577b33288153953a07e7f420ad628', 17274880),
    # C177: read-only stable fingerprint of the inherited SMI COMMON/LARB0/1
    # configuration after the verified C176 gate chain.
    'dis177': ('b3ad329e23b6a3f15e0ca207167fa39169337fe49aeb85a9eca9dfe9d492e2d5', 17274880),
    # C178: guarded MM island power-cycle transaction compiled in; default
    # parameters remain off, so this fresh grant accepts only the verified
    # C178 image for the no-power-cycle integration/regression trial.
    'dis178': ('9839dca86570c594177b16e1c6b0f5f950a05162c5c4186126ec322d19671171', 17281024),
    # C179: fresh grant on the same verified image, now explicitly enabling
    # the guarded MM island cycle (real power-down, wake and release trial).
    'dis179': ('bc8b334ff7a72cd6938937486e4a4eac4d3f8fdd9ecdd483cabd3b4693e112a2', 17281024),
    'dis180': ('120e8f8e4e3ca6bb34a9a68a2f0477a035282cf968cf824bc77dc5633edb977e', 17281024),
    # C181: isolated MM power requests without entering the guarded SPM
    # power cycle (mm_cycle remains off). Fresh grant, exact image only.
    'dis181': ('aea14d7c5148229e111af077fcdce326a2cfdb7a3c631e94d95f7e70ec4987c7', 17285120),
    # C182: corrected split MM/clamp masks; same guarded mm_power request.
    'dis182': ('fefa9b549453879029efef1bcb7201413a0f5c71b40db7f169e25d36d28dc176', 17283072),
}
TTL = {'experiment': 900, 'recovery': 7200}


def pin(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def pair(db, serial, mode, port, tools, *, reserved=None):
    j.require(j.target(serial) and mode in ENABLED and set(tools) == set(TTL), 'not cleared')
    j.require(usb_path.sample(serial) == ('stock', j.token(port)), 'stock identity')
    j.require(len({j.token(v) for v in tools.values()}) == 2, 'independent tools')
    candidate, size = ENABLED[mode]
    j.require(0 < size < j.SIZE, 'image size')
    session = j.reserve(db, serial, candidate) if reserved is None else j.token(reserved)
    row = db.execute('SELECT serial,candidate,phase FROM runs WHERE session=?', (session,)).fetchone()
    j.require(row == (j.TARGET,candidate,'reserved'), 'wrong reservation')
    issued = time.time_ns()
    docs = {}
    for role in TTL:
        image, length = (candidate, size) if role == 'experiment' else (j.STOCK, j.SIZE)
        docs[role] = dict(schema='begonia-controlled/1', session=session, target=j.TARGET,
                          port=port, product='begonia', partition='boot', mode=mode, role=role,
                          issued=issued, nonce=secrets.token_hex(32), toolkit=tools[role],
                          image=image, size=length, candidate=candidate)
    j.bind(db, session, *(item for role in ('experiment','recovery') for item in
                          (pin(docs[role]), docs[role]['nonce'])))
    return docs


def verify(db, doc, role, serial, phase, margin=0):
    j.require(role in TTL and j.target(serial) and doc['mode'] in ENABLED, 'unknown capability')
    candidate, size = ENABLED[doc['mode']]
    image = (j.STOCK, j.SIZE) if role == 'recovery' else (candidate, size)
    j.require((doc['schema'],doc['role'],doc['target'],doc['product'],doc['partition'],doc['candidate']) ==
              ('begonia-controlled/1',role,j.TARGET,'begonia','boot',candidate) and
              (doc['image'],doc['size']) == image, 'scope mismatch')
    j.require(0 <= margin < TTL[role] and 0 <= time.time_ns() - doc['issued'] < (TTL[role]-margin)*10**9,
              'authorization lifetime')
    row = db.execute('''SELECT serial,candidate,phase FROM runs JOIN grants USING(session)
                        WHERE session=? AND role=? AND pin=? AND nonce=?''',
                     (j.token(doc['session']),role,pin(doc),j.token(doc['nonce']))).fetchone()
    j.require(row == (j.TARGET,candidate,phase), 'unbound or spent')


def _standby(db, doc, serial, root):
    """Stay armed through a pending intent; never infer success from USB alone."""
    session = doc['session']
    actor = witness.identity.inspect_actor(witness.identity.default_probe(), os.getpid(),
                                           role='recovery-watcher', session_nonce=session)
    deadline = time.monotonic() + TTL['experiment'] + 120
    seq = 0
    while time.monotonic() < deadline:
        phase, = db.execute('SELECT phase FROM runs WHERE session=?', (session,)).fetchone()
        if phase == 'experiment_written':
            verify(db, doc, 'recovery', serial, phase, 2400)
            return witness.observe(db, session, serial, doc['port'], root, actor)
        if phase == 'cancelled':
            return None
        j.require(phase in ('bound','experiment_unknown'), 'unexpected standby phase')
        witness.publish(root, session, doc['port'], actor, 'armed', seq)
        seq += 1
        time.sleep(0.2)
    raise TimeoutError('no confirmed write; no recovery dispatch')


def dispatch(db, doc, serial, role, manifest, pinned, root, watcher_pid):
    """Caller holds the pinned image handle. Never attempt a retry after intent."""
    recovery = role == 'recovery'
    before = 'diagnostic_online' if recovery else 'bound'
    verify(db, doc, role, serial, 'bound', 3600 if recovery else 120)
    j.require(type(pinned) is PinnedImage and (pinned.sha256,pinned.size) ==
              (doc['image'],doc['size']) and not pinned._closed, 'pinned copy')
    def ready(previous=-1):
        return witness.check(root, doc['session'], doc['port'], watcher_pid, 'armed', previous)
    if recovery:
        j.require(os.getpid() == watcher_pid, 'recovery owner')
    else:
        j.require(os.getpid() != watcher_pid, 'independent watcher')
        first = ready()
    def fast():
        j.require(usb_path.sample(serial) == ('fastboot',doc['port']), 'wrong port or mode')
    if not recovery:
        fast()
    with WindowsFastbootAdapter(serial=serial, toolkit_path=manifest, toolkit_sha256=doc['toolkit'],
                                 boot_sha256=doc['image'], recovery=recovery) as adapter:
        if recovery:
            evidence = _standby(db, doc, serial, root)
            if evidence is None:
                j.require(db.execute('SELECT phase FROM runs WHERE session=?', (doc['session'],)).fetchone()
                          == ('cancelled',), 'missing return evidence')
                return
            fast()
        adapter.preflight(serial)
        if not recovery:
            time.sleep(0.25)
            latest = ready(first['seq'])
            j.require(latest['challenge'] != first['challenge'] and latest['actor'] == first['actor'], 'watcher changed')
        fast()
        verify(db, doc, role, serial, before, 100)
        if recovery:
            j.record(db, doc['session'], 'returned', evidence)
        j.consume(db, doc['session'], role, pin(doc), doc['nonce'], serial, 'boot', doc['image'])
        result = adapter.write_boot(pinned, serial=serial, timeout_s=75.0)
        j.require(not result.timed_out and result.status == 'success', 'write uncertain; no retry')
        j.record(db, doc['session'], role + '_written', pin(doc))
        fast()
        reboot = adapter.reboot(serial)
        j.require(not reboot.timed_out and reboot.status == 'success', 'reboot uncertain; no retry')
        if recovery:
            stock.await_stock(db,doc['session'],root/'recovery/adb.exe',serial,doc['port'])
