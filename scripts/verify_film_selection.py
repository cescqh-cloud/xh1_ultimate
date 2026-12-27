"""Test the delivered v1.1.7 I.Q. selector. Same inputs as verify_photo_effects."""
from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_C1_C0_2, UC_ARM_REG_FPEXC,
                               UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0)
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.verify_photo_effects import (IQ, RETURN, ROOT, NativeProbe, call, fb, fs, fx,
                                         machine, probe, record, rows, state)

CURRENT = 0x12d2ec4


def preference(bits):
    return fx.words(fs.MAGIC, bits, bits ^ 0xffffffff)


def selector_probe(image):
    """Replay the original input handler. Only trap the OS and driver calls
    from NativeProbe, instead of paying for a Python callback per ARM op."""
    p = probe(image, 15)
    mu = machine(bytes(p.uc.mem_read(0, len(image))))
    mu.mem_map(0x5000000, 0x10000)
    mu.mem_map(RETURN, 0x1000)
    p.uc = mu
    mu.reg_write(UC_ARM_REG_C1_C0_2, 0xf00000)
    mu.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
    for addr in (0xd420fc, 0xd27864, 0xd373d4, 0xd37af4, 0xd37b40, 0xca13bc,
                 0xb51098, 0xbcb2e8, 0xd420d0, 0xd3b5b0, 0xd3b3cc):
        mu.hook_add(UC_HOOK_CODE, p.on_code, begin=addr, end=addr)
    return p


def event(p, mode, a=0x1d, b=0x25):
    p.uc.mem_write(0x1381610, fx.words(0xffff8004))
    p.uc.mem_write(0x137e6a4, fx.words(0x2d, mode, 0x42, a, b))
    p.uc.mem_write(0x1377208, bytes(8))
    try:
        result = p.call(0x159ca6c)
    except RuntimeError as exc:
        if "instruction budget" not in str(exc):
            raise
        p.uc.emu_start(p.uc.reg_read(UC_ARM_REG_PC), RETURN, count=2000000)
        result = p.uc.reg_read(UC_ARM_REG_R0)
    assert p.uc.reg_read(UC_ARM_REG_PC) == RETURN
    assert p.uc.mem_read(0x1eab52e, 2) == p.uc.mem_read(0x1eab592, 2) == bytes(2)
    return result


class FilmSelection(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        stock = (ROOT.parent / "analysis/stock_sd/ffboot.bin").read_bytes()
        cls.orig = fx.expand(stock, fx.read_base(Path(os.environ["XH1_BASE"]))[0])
        cls.mini = Path(os.environ["XH1_FAST"]).read_bytes()
        cls.img = fx.expand(stock, cls.mini)
        assert rows(cls.img, IQ)[15] == (fs.KEY, fs.MANAGER)

    def test_navigation(self):
        p = selector_probe(self.img)
        self.assertEqual(event(p, 0x16), 0x56)
        hidden = 0
        for hide in (True, False):
            for i, film in enumerate(fs.IDS):
                self.assertEqual(state(p)[:3], (fs.MANAGER, 0x395, i))
                self.assertEqual(event(p, 0x16), 0x56)
                self.assertEqual(state(p)[0], fs.CHILDREN + 32*i)
                self.assertEqual(p.get(fs.TOGGLE), int(not (hidden & (1 << film))))
                if hide and i == 28:
                    self.assertEqual(state(p)[4], 1)  # Only On is selectable.
                    self.assertIn(event(p, 4, 1, 0), (0, 0x56))
                    self.assertEqual(state(p)[2], 0)
                    p.set(fs.TOGGLE, 0)
                elif i < 28:
                    self.assertEqual(event(p, 4, 1, 0), 0x56)
                    hidden ^= 1 << film
                    self.assertEqual(state(p)[2], int(hide))
                self.assertEqual(p.uc.mem_read(fs.RECORD, 12), preference(hidden))
                self.assertEqual(event(p, 0x17), 0x56)
                self.assertEqual(state(p)[2], i)
                self.assertEqual(event(p, 4, 1, 0), 0x56)
        self.assertEqual(event(p, 0x17), 0x56)
        self.assertEqual(state(p)[:3], (IQ, 0x42, 15))
        self.assertEqual(p.writes, [(fs.OFFSET, 12)]*56)
        self.assertEqual(hidden, 0)

    def test_guard_and_restore(self):
        p = selector_probe(self.img)
        p.uc.mem_write(fx.PERSIST, record(2, 2, 3, 4, 2, 4, 2))
        adjacent = fs.RECORD-16
        p.uc.mem_write(adjacent, b"a"*16)
        p.uc.mem_write(fs.RECORD+12, b"b"*4)
        for addr in (IQ, fs.MANAGER, fs.CHILDREN-32, fs.CHILDREN+1, fs.CHILDREN+29*32):
            p.uc.mem_write(CURRENT, fx.words(addr))
            p.set(fs.TOGGLE, 0)
        p.uc.mem_write(CURRENT, fx.words(fs.CHILDREN))
        for data in (b"ABC!"*3, preference(fs.MASK), preference(4), fx.words(fs.MAGIC, 1, 0)):
            p.uc.mem_write(fs.RECORD, data)
            self.assertEqual(p.get(fs.TOGGLE), 1)
            p.set(fs.TOGGLE, 0)
            self.assertEqual(p.uc.mem_read(fs.RECORD, 12), data)
        p.uc.mem_write(fs.RECORD, b"\xff"*12)
        p.set(fs.TOGGLE, 0, bank=1)
        p.set(fs.TOGGLE, 3)
        self.assertEqual(p.writes, [])
        for i in (0, 13, 28):
            p.uc.mem_write(CURRENT, fx.words(fs.CHILDREN+32*i))
            p.set(fs.TOGGLE, 0)
            p.set(fs.TOGGLE, 0)
            self.assertEqual(p.get(fs.TOGGLE), 0)
            self.assertEqual(p.get(fs.TOGGLE, default=1), 1)
            self.assertEqual(p.get(fs.TOGGLE, bank=1), 1)
        self.assertEqual(p.writes, [(fs.OFFSET,12)]*3)
        self.assertEqual(p.call(0xd29420), 0)
        expected = preference((1 << 31) | 33)
        self.assertEqual(p.persisted[0x74:0x80], expected)
        self.assertEqual(p.persisted[0x64:0x74], b"a"*16)
        self.assertEqual(p.persisted[0x80:0x84], b"b"*4)
        reboot = NativeProbe(self.img)
        reboot.uc.mem_write(0x11ef04c, p.persisted[4:0xc4])
        reboot.call(0xd29ea8, stop=0xd29eb8)
        self.assertEqual(reboot.uc.mem_read(fs.RECORD, 12), expected)
        for i in range(29):
            reboot.uc.mem_write(CURRENT, fx.words(fs.CHILDREN+32*i))
            self.assertEqual(reboot.get(fs.TOGGLE), int(i not in (0,13,28)))
        self.assertEqual(reboot.uc.mem_read(fx.PERSIST, 4), record(2, 2, 3, 4, 2, 4, 2))

        def fail(mu, pc, size, data):
            mu.reg_write(UC_ARM_REG_R0, 0xffffffc1)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        reboot.uc.hook_add(UC_HOOK_CODE, fail, begin=0xd420fc, end=0xd420fc)
        reboot.set(fs.TOGGLE, 1)
        self.assertEqual(reboot.uc.mem_read(fs.RECORD, 12), expected)

    def test_native_film_paths(self):
        mu = selector_probe(self.img).uc
        dests = {site+8+((fb.rd32(self.img, site) & 0xffffff) - (1 << 24))*4
                 for site in fs.CALLERS}
        self.assertEqual(len(dests), 1)
        dest, = dests
        self.assertTrue(fs.MENU_CODE <= dest < fs.TITLES)
        descs = set(fs.ROOTS)
        ids = dict(zip(fs.KEYS, fs.IDS))
        for root in fs.ROOTS:
            descs.update(c for _,c in rows(self.img, root) if c)
        self.assertEqual((len(fs.ROOTS), len(descs)), (13, 23))
        cases = 0
        for desc in descs:
            item = fb.rd32(self.img, desc+4)
            self.assertEqual(rows(self.img, desc), rows(self.orig, desc))
            for key, _ in rows(self.img, desc):
                bits = sum(1 << ids[k] for k in fs.GROUPS.get(key, (key,)))
                mu.mem_write(fs.ACTIVE, bytes([ids[fs.GROUPS.get(key, (key,))[0]]]))
                stock = call(mu, fs.NATIVE_STATUS, item, key, 0, 0)
                for hidden, status in ((0, stock), (bits, 3), (bits & (bits-1), stock)):
                    mu.mem_write(fs.RECORD, preference(hidden))
                    self.assertEqual(call(mu, dest, item, key, 0, 0), status, (hex(desc), key))
                    cases += 1
        self.assertEqual(cases, 3*(8*23 + 5*29 + 10*4))
        for item in (0x26a, 0x26b, fx.MIST, 0x2cd):
            for k in (0, 1):
                self.assertEqual(call(mu, dest, item, k, 0, 0),
                                 call(mu, fs.NATIVE_STATUS, item, k, 0, 0))

    def test_native_main_and_q(self):
        p = selector_probe(self.img)
        p.uc.mem_write(fs.RECORD, preference(1 | (1<<23)))
        p.uc.mem_write(fs.ACTIVE, bytes(1))
        for root, desc in ((0x42, fs.MAIN), (3, fs.Q[1])):
            for index, (key, _) in enumerate(rows(self.img, desc)):
                if key in (0, 25, 3):
                    self.assertEqual(p.row(root, 0x264, index), (key, 0 if key == 3 else 3))
        self.assertEqual(p.uc.mem_read(fs.ACTIVE, 1), bytes(1))
        self.assertFalse(p.writes)

    def test_compact_streams(self):
        import random
        random_source = random.Random(215)
        far = random_source.randbytes(2304)
        for raw in (b"", bytes(32), b"x"*800, bytes(range(256))*3, far+far[:380],
                    bytes(512)+far+bytes(1024), random_source.randbytes(997)):
            packed = fs.pack(raw)
            self.assertEqual(fb.lz_decompress(packed,0), (raw,len(packed)))
            legacy = fx.optimal_lz(raw)
            self.assertEqual(fb.lz_decompress(legacy,0), (raw,len(legacy)))
        for broken in (b"\x80\0\x80\0", b"\x80\0\x40\x01\0", b"\x80\0\x20"):
            with self.assertRaises(ValueError):
                fb.lz_decompress(broken,0)

if __name__ == "__main__":
    unittest.main()
