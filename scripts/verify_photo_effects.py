"""Unicorn checks. Set XH1_BASE to the v1.1.7 ZIP and XH1_FAST to the built ffboot.bin."""
from __future__ import annotations

import os
import struct
import sys
import unittest
from pathlib import Path

from unicorn import UC_ARCH_ARM, UC_HOOK_BLOCK, UC_HOOK_CODE, UC_MODE_ARM, Uc
from unicorn import UC_PROT_READ, UC_PROT_WRITE, UC_PROT_EXEC
from unicorn.arm_const import (
    UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1,
    UC_ARM_REG_SP,
)

ROOT = Path(__file__).resolve().parents[1]
LAB = Path(os.environ.get("XH1_LAB", ROOT.parent / "xh1_imaging_lab"))
sys.path[:0] = [str(ROOT), str(LAB / "src"),
                str(LAB / "handoff/2026-12-20-favorites-dispatch")]
import build_photo_effects as fx
import build_fastboot as fb
import film_selection as fs
from xh1_lab import firmware_black_mist_v2 as mist
from xh1_lab import firmware_film_datestamp as date
from verify_refresh import NativeProbe, probe, rows, state, refresh, IQ
from verify_wb_menu import PHOTO_CONTEXT, RETURN

STACK, STOP, DESC, FRAME = 0x3ffe000, 0x3fff000, 0x3fe1000, 0x08000000
NOW = bytes((26, 12, 26, 14, 59, 0))


def record(level: int, stamp: int, halo: int = 0, grain: int = 0,
           leak: int = 0, style: int = 0, rate: int = 0) -> bytes:
    word = level | halo << 4 | stamp << 8 | grain << 13 | leak << 2 | style << 10 | rate << 6
    tag = 0x5847 if grain or leak or style or rate else 0x5846
    return struct.pack("<HH", word, word ^ tag)


def machine(image: bytes) -> Uc:
    uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    uc.mem_map(0, 0x4000000)
    uc.mem_write(0, image)
    return uc


def call(uc: Uc, addr: int, *args: int, stop: int = STOP, count: int = 100000) -> int:
    uc.reg_write(UC_ARM_REG_SP, STACK)
    uc.reg_write(UC_ARM_REG_LR, STOP)
    for index, val in enumerate(args):
        uc.reg_write(UC_ARM_REG_R0 + index, val)
    uc.emu_start(addr, stop, count=count)
    if uc.reg_read(UC_ARM_REG_PC) != stop or uc.reg_read(UC_ARM_REG_SP) != STACK:
        raise AssertionError(f"ABI or timeout at {uc.reg_read(UC_ARM_REG_PC):#x}")
    return uc.reg_read(UC_ARM_REG_R0)


def native_map(uc):
    """Replay the kernel's original low-memory mappings. Skip CP15 effects."""
    def hardware(mu, pc, size, _):
        if pc == 0x57e64:
            mu.reg_write(UC_ARM_REG_R0, 0)
        mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

    handles = [uc.hook_add(UC_HOOK_CODE, hardware, begin=p, end=p)
               for p in (0x57e64, 0x58f84, 0x49130, 0x58f9c, 0x58c84)]
    try:
        uc.mem_write(0x5bb00, bytes(0x245e0))
        assert call(uc, 0x58868, count=500000) == 0x10c000
        assert uc.mem_read(0xd41000, 12) == fx.words(0xe3a00000, 0xe3a01901, 0xe1a02000)
        uc.mem_write(STACK, fx.words(0, 1))
        assert call(uc, 0x58748, 0, 0x4000, 0, 0, count=500000) == 0
        assert uc.mem_read(0x10c000, 4) == fx.words(0x8c001)
        assert uc.mem_read(0x8c0c0, 28) == fx.words(0x34435)*7
    finally:
        for handle in handles:
            uc.hook_del(handle)


def kernel_start(uc):
    if uc.mem_read(fx.BUNDLE_END-len(fx.BUNDLE_TAG), len(fx.BUNDLE_TAG)) == fx.BUNDLE_TAG:
        return fx.BUNDLE_CODE
    getter = fx.ultimate.SEG0_NVRAM_READ_TBL + 4*(fs.TOGGLE-1)
    return fs.CORE if uc.mem_read(getter, 4) == fx.words(fs.MENU_CODE) else fx.SD_CODE


def mount(uc: Uc, data: bytes | None, *, slot=b"A", close_error=0, read_error=False,
          stat_error=0, short=0, kernel=None, fail_core=False, sync_error=0, short_second=False):
    """Run original FS wrappers. Stub driver, OS scheduling and physical caches."""
    path, vtable = 0x3fbe000, 0x3fbd000
    stock = slot + b":\\FFDB\\FFXFER.DAT\x00"
    uc.mem_write(path, stock)
    uc.mem_write(0x12e9e58, fx.words(0, 0))
    uc.mem_write(0x12e8cc0, fx.words(vtable))
    events, handles = [], []
    payload, dest = None, 0
    film = uc.mem_read(fx.CONV5 + 4, 4) == fx.words(0x7ffffffe)
    info = fx.TONES if film else fx.MODULE
    core, cursor = False, 0

    def driver(mu, pc, size, _):
        nonlocal payload, dest, core, cursor
        a, b, c = (mu.reg_read(UC_ARM_REG_R0+i) for i in range(3))
        if pc == vtable+0x100:
            name = bytes(mu.mem_read(a, 32)).split(b"\x00")[0]
            events.append(name)
            assert b == 0
            if name == stock[:-1]:
                result = 0x4567
            else:
                core = name == b"A:\\XH1CORE.BIN"
                assert core or name == b"A:\\XH1FX.BIN"
                cursor = 0
                payload, dest = (kernel, kernel_start(uc)) if core else (data, info)
                result = 0 if payload is None else 0x1234
        elif pc == vtable+0xfc:
            assert (a, b) == (0x1234, info)
            events.append("stat")
            assert payload is not None
            mu.mem_write(b+0x40, struct.pack("<Q", len(payload)))
            result = stat_error if core == fail_core else 0
        elif pc == vtable+0x104:
            assert (a, b, c) == (0x1234, 0, 0)
            events.append("close")
            result = close_error if core == fail_core else 0
        elif pc == 0xd3a858:
            assert core and (a, b) == (kernel_start(uc), len(kernel))
            events.append("clean")
            result = sync_error
        elif pc == 0x58f9c:
            events.append("sync")
            result = 0
        else:
            assert payload is not None
            if film and not core:
                assert (a, b, c) == ((0x1234, 6144, fx.TONES) if cursor else (0x1234, 1024, fx.LIGHT))
                assert cursor in (0, 1024)
            else:
                assert (a, b, c) == (0x1234, len(payload), dest)
            assert b <= (fx.SD_END-kernel_start(uc) if core else fx.MODULE_SIZE)
            events.append("read")
            n = b - (short if core == fail_core else 0)
            if cursor and short_second:
                n -= 1
            if n:
                mu.mem_write(c, payload[cursor:cursor+n])
            cursor += n
            result = 0xffffffff if read_error and core == fail_core else n
        mu.reg_write(UC_ARM_REG_R0, result)
        mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

    for i in range(-1, 3):
        target = vtable+0x100+4*i
        uc.mem_write(vtable+0xd8+4*i, fx.words(target))
        handles.append(uc.hook_add(UC_HOOK_CODE, driver, begin=target, end=target))
    for target in (0xd3a858, 0x58f9c):
        handles.append(uc.hook_add(UC_HOOK_CODE, driver, begin=target, end=target))
    try:
        saved = tuple(range(0x104, 0x10c))
        assert call(uc, fx.SD_HOOK, path, 0, 0, 0, *saved, stop=fx.SD_HOOK+4, count=4000000) == 0x4567
        assert saved == tuple(uc.reg_read(UC_ARM_REG_R0+i) for i in range(4, 12))
        assert bytes(uc.mem_read(path, len(stock))) == stock
        assert events.pop() == stock[:-1]
        return events
    finally:
        for handle in handles:
            uc.hook_del(handle)


def render(image: bytes, pixels: bytes, width: int, height: int, *, level: int = 0,
           stamp: int = 0, halo: int = 0, rtc: bytes = NOW, stride: int = 0, x: int = 0, y: int = 0,
           busy: int = 0, unloaded: bool = False, tz: int = 0,
           grain: int = 0, leak: int = 0, style: int = 0, rate: int = 0, sequence: int = 0,
           stock_grain: int = 2, restored: bytes | None = None) -> tuple[bytes, list]:
    uc = machine(image)
    uc.mem_map(FRAME, (len(pixels) + 4095) & ~4095)
    uc.mem_write(FRAME, pixels)
    uc.mem_write(DESC, struct.pack("<6I", stride or width, x, y, width, height, FRAME))
    uc.mem_write(date.RTC_GLOBAL_NOW_VA, rtc)
    uc.mem_write(date.RTC_TZ_SIGN_BYTE_VA, bytes((0, tz, 0, int(bool(tz)))))
    saved = record(level, stamp, halo, grain, leak, style, rate) if restored is None else restored
    uc.mem_write(fx.PERSIST, saved)
    uc.mem_write(fx.BUSY, fx.words(busy, sequence))
    uc.mem_write(fx.STOCK_GRAIN, bytes([stock_grain]))
    if unloaded:
        uc.mem_write(fx.CODE, b"\xff" * (fx.CODE_LIMIT - fx.CODE))
        uc.mem_write(kernel_start(uc), b"\xff" * 64)
    caches, drivers = [], []

    def intercept(mu, pc, size, data):
        arg = mu.reg_read(UC_ARM_REG_R0)
        if pc == mist.JPEG_HW_DRV_VA:
            drivers.append(tuple(mu.reg_read(UC_ARM_REG_R0 + i) for i in range(13)))
        elif pc in (mist.DCACHE_CLEAN_RANGE_VA, mist.DCACHE_CLEAN_INV_RANGE_VA):
            length = mu.reg_read(UC_ARM_REG_R1)
            assert length and FRAME <= arg < arg + length <= FRAME + len(pixels)
            caches.append((pc, arg, length))
        else:
            assert pc in (date.RTC_LOCK_FN_VA, date.RTC_UNLOCK_FN_VA), hex(pc)
        mu.reg_write(UC_ARM_REG_R0, 0)
        mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

    for pc in (mist.JPEG_HW_DRV_VA, mist.DCACHE_CLEAN_INV_RANGE_VA, mist.DCACHE_CLEAN_RANGE_VA,
               mist.DCACHE_FULL_WRAP_VA, date.RTC_LOCK_FN_VA, date.RTC_UNLOCK_FN_VA, 0xd420fc):
        # The conditional Thumb BX return can skip Unicorn instruction callbacks
        # on the next ARM block. Intercept the driver's entire entry block.
        hook = UC_HOOK_BLOCK if pc == mist.JPEG_HW_DRV_VA else UC_HOOK_CODE
        uc.hook_add(hook, intercept, begin=pc, end=pc)
    args = (DESC, *range(101, 113))
    call(uc, mist.HWJPEG_ENTRY_VA, *args, count=3_000_000_000)
    assert drivers == [(*args[:11], STACK - 4, args[12])]
    assert bytes(uc.mem_read(fx.PERSIST, 4)) == saved
    assert uc.mem_read(fx.STOCK_GRAIN, 1) == bytes([stock_grain])
    assert bytes(uc.mem_read(fx.BUSY, 4)) == fx.words(busy)
    return bytes(uc.mem_read(FRAME, len(pixels))), caches


def highlight_reference(src: bytes, w: int, h: int, level: int) -> bytes:
    """Independent full-array model of the two rolling brightness fields."""
    import numpy as np
    frame = np.frombuffer(src, np.uint8).reshape(h, w//2, 4).copy()
    cell = 16 if w <= 3200 and h <= 2240 else 32

    def field(size, fine):
        step = size//8
        v, u = np.indices((8, 8))
        sx = u*step + (v % step // 2 * 2 if fine else step//2)
        sy = v*step + ((v+u) % step if fine else step//2)
        xx = np.minimum(w-2, np.arange(0, w, size)[:,None,None] + sx)
        yy = np.minimum(h-1, np.arange(0, h, size)[:,None,None] + sy)
        light = frame[yy[:,None], xx//2, :2].max(axis=-1).astype(np.int32)
        signal = np.minimum(255, (np.maximum(0, light-178)**2 + 8)//16)
        mean = (signal.sum(axis=(-2,-1), dtype=np.int32)+32)//64
        peak = signal.max(axis=(-2,-1))
        if fine:
            data = (mean + np.minimum(peak, mean*8) + 1)//2
        else:
            data = (3*mean + np.minimum(peak, mean*4) + 2)//4
        edges = np.pad(data, ((0,0),(1,1)), mode='edge')
        data = (edges[:,2:] + 2*data + edges[:,:-2] + 2)//4
        edges = np.pad(data, ((1,1),(0,0)), mode='edge')
        return (edges[2:] + 2*data + edges[:-2] + 2)//4

    def interpolate(data, x, y, scale):
        c, u = np.divmod(np.clip(x, 0, (data.shape[1]-1)*scale), scale)
        r, v = np.divmod(np.clip(y, 0, (data.shape[0]-1)*scale), scale)
        padded = np.pad(data, ((0,1),(0,1)), mode='edge')
        left = (scale-v[:,None])*padded[r[:,None], c] + v[:,None]*padded[r[:,None]+1,c]
        right = (scale-v[:,None])*padded[r[:,None],c+1] + v[:,None]*padded[r[:,None]+1,c+1]
        return left*(scale-u) + right*u

    near, broad = field(cell, True), field(cell*4, False)
    y, x = (2*np.arange(n, dtype=np.int32)-3 for n in near.shape)
    far = (interpolate(broad, x, y, 8)+32)//64
    energy = (5*near + 3*far + 4)//8
    grid = np.minimum(255, 2*energy-(energy**2+128)//256)
    x = np.arange(0, w, 2, dtype=np.int32) - cell//2
    for start in range(0, h, 128):
        y = np.arange(start, min(start+128, h), dtype=np.int32) - cell//2
        power = interpolate(grid, x, y, cell) * (72*level) // (cell*cell)
        lum = frame[start:start+128,:,:2]
        lum[:] = lum + ((255-lum)*power[:,:,None] + 32768)//65536
    return frame.tobytes()


class PhotoEffects(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.stock = (ROOT.parent / "analysis/stock_sd/ffboot.bin").read_bytes()
        base, _ = fx.read_base(Path(os.environ["XH1_BASE"]))
        cls.original = fx.expand(cls.stock, base)
        boot = Path(os.environ["XH1_FAST"])
        cls.mini = boot.read_bytes()
        cls.boot = fx.expand(cls.stock, cls.mini)
        cls.bundled = cls.mini.endswith(fx.BUNDLE_TAG)
        if cls.bundled:
            # Tests below exercise the live application after its native
            # initialization. Only the stage tests start with an inactive image.
            mu = machine(cls.boot)
            assert mu.mem_read(fx.SLOTS, 12) == fx.INITIAL_SLOTS
            assert call(mu, fx.APP_READY, stop=fx.APP_READY+4) == 0x100
            cls.boot = bytes(mu.mem_read(0, len(cls.boot)))
        cls.module = (cls.boot[fx.LIGHT:fx.LIGHT+1024] + cls.boot[fx.TONES:fx.TONES+6144]
                      if cls.bundled else boot.with_name("XH1FX.BIN").read_bytes())
        cls.selector = fb.rd32(cls.boot, fx.ultimate.SEG0_NVRAM_READ_TBL+4*(fs.TOGGLE-1)) == fs.MENU_CODE
        cls.code, cls.loader, cls.msg = ((fs.CORE, fs.LOADER, fs.MSG) if cls.selector
                                         else (fx.SD_CODE, fx.SD_LOADER, fx.MSG))
        cls.shift = cls.msg - fx.MSG
        cls.external = not cls.bundled and cls.boot[cls.code:cls.code+4] == fx.words(fx.PAGE_MARKER)
        cls.kernel = boot.with_name("XH1CORE.BIN").read_bytes() if cls.external else None
        if cls.bundled:
            cls.code = fx.BUNDLE_CODE
            cls.kernel = cls.mini[cls.code:-len(fx.BUNDLE_TAG)].rstrip(b"\0")
        cls.film = cls.boot[fx.CONV5+4:fx.CONV5+8] == fx.words(0x7ffffffe)
        cls.highlight = cls.film and cls.kernel.endswith(b"BM3!FX17")
        cls.image = cls.boot
        if cls.external or cls.bundled:
            mu = cls.start()
            if cls.bundled:
                # Model the lookup tables being unavailable in isolation.
                mu.mem_write(fx.STATUS, bytes(4))
            else:
                mount(mu, None, kernel=cls.kernel)
            assert mu.mem_read(fx.STATUS, 8) == fx.words(0, fx.CORE_READY)
            # Core-only state for the black mist and clock equivalence tests.
            cls.image = bytes(mu.mem_read(0, len(cls.boot)))

    @classmethod
    def start(cls):
        mu = machine(cls.boot)
        if cls.external or cls.bundled:
            native_map(mu)
        return mu

    def test_kernel_fail_closed(self):
        if self.bundled:
            src = mist._make_point_light_buf(2048, 1024, 2048)
            code = self.code
            length = len(self.kernel)
            ready = self.start()
            page = 0x8c000 + (code >> 10)
            for location in (0x10c000, page, page+4, fx.STATUS+4, code,
                             code+length//2, code+length-1):
                orig = ready.mem_read(location, 1)
                ready.mem_write(location, bytes([orig[0] ^ 1]))
                data = bytes(ready.mem_read(0, len(self.boot)))
                self.assertTrue(render(data, src, 2048, 1024, level=2, halo=1, stamp=2,
                                       grain=3, leak=2) == (src, []), hex(location))
                ready.mem_write(location, bytes(orig))
            return
        if not self.external:
            self.skipTest("embedded build")
        src = bytes((20, 20, 128, 128)) * 256
        code = self.kernel
        self.assertEqual(code, fx.compile_effects(fx.DEFAULT_ZIG, external=True, film=self.film,
                                                  highlight=self.highlight, selector=self.selector))
        self.assertFalse(code in self.mini or code in self.boot)
        self.assertEqual(self.boot[fx.CODE:fx.CODE_LIMIT], self.original[fx.CODE:fx.CODE_LIMIT])
        self.assertTrue(self.boot[self.code:fx.SD_END].count(fx.words(fx.PAGE_MARKER)) == 1 + (fx.SD_END-self.code)//4096)
        changed = bytearray(code)
        changed[len(code)//2] ^= 1
        for raw, args in ((None, {}), (b"", {}), (code[:-1], {}), (code+b"x", {}),
                          (bytes(changed), {}), (code, {"short": 1}), (code, {"close_error": 1}),
                          (code, {"read_error": True}), (code, {"stat_error": 1}),
                          (code, {"sync_error": 1})):
            mu = self.start()
            events = mount(mu, self.module, kernel=raw, fail_core=True, **args)
            self.assertEqual(events[0], b"A:\\XH1CORE.BIN")
            self.assertNotIn("sync", events)
            self.assertNotIn(b"A:\\XH1FX.BIN", events)
            self.assertEqual(mu.mem_read(fx.STATUS, 8), bytes(8))
            for address in (fx.MIST_SUFFIX, fx.STAMP_SUFFIX, fx.HALO_SUFFIX):
                self.assertNotEqual(mu.mem_read(address+self.shift, 2), bytes(2))
            disabled = bytes(mu.mem_read(0, len(self.boot)))
            self.assertTrue(render(disabled, src, 6000, 4000, level=2, stamp=2, halo=2) == (src, []))
        for address in (0x10c000, 0x8c000+(self.loader>>10), 0x8c0c8, 0x8c0d8, self.loader, self.code,
                        self.code+4096, fx.SD_END-4):
            mu = self.start()
            mu.mem_write(address, bytes(4))
            self.assertEqual(mount(mu, self.module, kernel=code), [])
            self.assertEqual(mu.mem_read(address, 4), bytes(4))
            self.assertEqual(mu.mem_read(fx.STATUS+4, 4), bytes(4))

    def test_slot_capacity(self):
        if self.bundled:
            base = fx.read_base(Path(os.environ["XH1_BASE"]))[0]
            self.assertEqual(self.mini[:fb.TBL_PTRS_VA], base[:fb.TBL_PTRS_VA])
            self.assertEqual(self.kernel, fx.compile_thumb(fx.DEFAULT_ZIG, "photo_effects",
                             "photo_effects.c", self.code, fx.BUNDLE_END, film=True, highlight=True))
            self.assertEqual(self.code, 0x32000)
            self.assertEqual(len(self.mini), 208*1024)
            # Preserve the native ARM copy and LZ loops, not just the
            # stage pointers or the decompressed data.
            start = fb.STAGE_B_LZ_VA
            self.assertEqual(self.boot[start:start+272], self.original[start:start+272])
            old = sorted(struct.unpack_from("<4I", base, fb.TBL_PTRS_VA))
            new = sorted(struct.unpack_from("<4I", self.mini, fb.TBL_PTRS_VA))
            for i in (0, 1):
                prefix = base[old[i]:old[i+1]-4]
                self.assertEqual(self.mini[new[i]:new[i]+len(prefix)], prefix)
            for a, b in zip(old, new):
                self.assertEqual(base[a:a+16], self.mini[b:b+16])
            self.assertTrue(4096 < len(self.kernel) <= 8192)
            self.assertLessEqual(len(self.mini), fb.SAFE_LIMIT_VA)
            self.assertTrue(self.boot[self.code:fx.BUNDLE_END] == self.mini[self.code:])
            self.assertTrue(self.boot[fx.CODE:fx.CODE_LIMIT] == self.original[fx.CODE:fx.CODE_LIMIT])
            return
        if not self.external:
            self.skipTest("embedded build")
        # In-memory boundary test only. The shipped kernel has no filler.
        near_limit = self.kernel[:-4].ljust(fx.SD_END-self.code-4, b"\x00")+self.kernel[-4:]
        boot = fx.compile_loader(fx.DEFAULT_ZIG, near_limit, self.module, film=self.film, selector=self.selector)
        data, _, gate, loader = fx.dispatch(fx.DEFAULT_ZIG, near_limit, self.module, boot, film=self.film, selector=self.selector)
        mu = self.start()
        mu.mem_write(fx.GET_BODY, data)
        mu.mem_write(fx.JPEG, fx.words(fb.enc_b(fx.JPEG, gate)))
        mu.mem_write(fx.SLOTS+8, fx.words(loader))
        mu.mem_write(self.loader, boot)
        mu.mem_write(fx.SD_END, b"G"*64)
        mount(mu, self.module, kernel=near_limit)
        self.assertEqual(mu.mem_read(self.code, len(near_limit)), near_limit)
        self.assertEqual(mu.mem_read(fx.SD_END, 64), b"G"*64)
        self.assertEqual(mu.mem_read(fx.STATUS, 8), fx.words(1, fx.CORE_READY))
        image = bytes(mu.mem_read(0, len(self.boot)))
        source = mist._make_point_light_buf(2048, 1024, 2048)
        self.assertTrue(render(image, source, 2048, 1024, level=1, halo=1)[0] != source)

    def test_sd_resources(self):
        path = b"A:\\XH1FX.BIN"
        data = self.module
        self.assertEqual(data, fx.effect_module())
        self.assertEqual(len(data), fx.MODULE_SIZE)
        mu = self.start()
        if self.bundled:
            self.assertEqual(self.boot[fx.SD_HOOK-4:fx.SD_HOOK+8],
                             self.original[fx.SD_HOOK-4:fx.SD_HOOK+8])
            for name in (path, b"A:\\XH1CORE.BIN"):
                self.assertNotIn(name, self.mini)
                self.assertNotIn(name, self.boot)
            for slot in (b"A", b"B"):
                for blob in (None, b"foreign", self.kernel):
                    self.assertEqual(mount(mu, data, kernel=blob, slot=slot), [])
                    self.assertEqual(mu.mem_read(fx.STATUS, 8), fx.words(1, fx.CORE_READY))
                    self.assertEqual(mu.mem_read(self.code, len(self.kernel)), self.kernel)
            return
        self.assertEqual(mount(mu, data, slot=b"B", kernel=self.kernel), [])
        core = [b"A:\\XH1CORE.BIN", "stat", "read", "close", "clean", "sync"] if self.external else []
        reads = ["read"] * (2 if self.film else 1)
        self.assertEqual(mount(mu, data, kernel=self.kernel), core+[path, "stat", *reads, "close"])
        if self.external:
            self.assertEqual(mu.mem_read(self.code, len(self.kernel)), self.kernel)
            self.assertEqual(mu.mem_read(fx.STATUS+4, 4), fx.words(fx.CORE_READY))
            for marker in (fx.MIST_SUFFIX, fx.STAMP_SUFFIX):
                self.assertEqual(mu.mem_read(marker+self.shift, 2), bytes(2))
        if self.film:
            for marker in (fx.GRAIN_SUFFIX, fx.LEAK_SUFFIX):
                self.assertEqual(mu.mem_read(marker+self.shift, 2), bytes(2))
            self.assertEqual(mu.mem_read(fx.LIGHT, 1024) + mu.mem_read(fx.TONES, 6144), data)
        else:
            self.assertEqual(mu.mem_read(fx.MODULE, len(data)), data)
        self.assertEqual(mu.mem_read(fx.STATUS, 4), fx.words(fx.READY))
        self.assertEqual(mu.mem_read(fx.HALO_SUFFIX+self.shift, 2), bytes(2))
        self.assertEqual(mount(mu, data, kernel=self.kernel), [])
        first = fx.TONES if self.film else fx.MODULE
        extra = [(data, {"short_second": True})] if self.film else []
        for raw, args in (*extra, (None, {}), (b"", {}), (data[:-1], {}), (data+b"x", {}),
                          (data[:-1]+bytes([data[-1]^1]), {}),
                          (data, {"close_error": 1}), (data, {"read_error": True}),
                          (data, {"stat_error": 1}), (data, {"short": 1}),
                          (data[:11]+bytes([data[11]^1])+data[12:], {})):
            mu = self.start()
            guard = bytes(mu.mem_read(first-16, 16))
            mu.mem_write(fx.MODULE+len(data)+1, b"W"*16)
            expected = core+[path]
            if raw is not None:
                expected.append("stat")
                if len(raw) == fx.MODULE_SIZE and not args.get("stat_error"):
                    expected.append("read")
                    if self.film and not args.get("short") and not args.get("read_error"):
                        expected.append("read")
                expected.append("close")
            self.assertEqual(mount(mu, raw, kernel=self.kernel, **args), expected)
            self.assertNotEqual(mu.mem_read(fx.STATUS, 4), fx.words(fx.READY))
            self.assertNotEqual(mu.mem_read(fx.HALO_SUFFIX+self.shift, 2), bytes(2))
            self.assertEqual(mu.mem_read(first-16, 16), guard)
            self.assertEqual(mu.mem_read(fx.MODULE+len(data)+1, 16), b"W"*16)
        mu = self.start()
        mu.mem_write(fx.STATUS, bytes(4))  # UI stage never installed
        self.assertEqual(mount(mu, data, kernel=self.kernel), [])

    def menu_event(self, p, mode, a=0x1d, b=0x25):
        p.uc.mem_write(0x137e6a4, struct.pack("<5I", 0x2d, mode, 0x42, a, b))
        try:
            result = p.call(0x159ca6c)
        except RuntimeError as exc:
            if "instruction budget" not in str(exc):
                raise
            p.uc.emu_start(p.uc.reg_read(UC_ARM_REG_PC), RETURN, count=2000000)
            self.assertEqual(p.uc.reg_read(UC_ARM_REG_PC), RETURN)
            result = p.uc.reg_read(UC_ARM_REG_R0)
        self.assertEqual(result, 0x56)
        for group in (0x1eab52e, 0x1eab592):
            self.assertEqual(p.uc.mem_read(group, 2), bytes(2))

    def test_three_choice_menu_warm_start(self):
        # Replay the actual Stage A records over nonzero RAM. A clean stock
        # image hides missing zero bytes in the first row and terminator.
        table = fb.rd32(self.boot, fx.ultimate.SEG0_CONV_INDEX_VA + fx.STAMP*4)
        warm = bytearray(self.stock)
        warm[table:table+64] = b"\xa5"*64
        stage_a = min(struct.unpack_from("<4I", self.mini, fb.TBL_PTRS_VA))
        self.assertTrue(fb.simulate_apply_group(warm, self.mini, stage_a))
        entries = [(10, fx.STAMP, 1)]
        if self.film:
            entries += [(12, fx.LEAK, 4), (14, fx.RATE, 6)]
        for index, item, field in entries:
            with self.subTest(item=hex(item)):
                self.assertEqual(fb.rd32(warm, fx.ultimate.SEG0_CONV_INDEX_VA + item*4), table)
                p = probe(self.boot, index)
                p.uc.mem_write(table, bytes(warm[table:table+64]))
                p.uc.mem_write(0x1381610, fx.words(0xffff8004))
                settings = [3, 2, 1, 3, 2, 4, 2] if self.film else [3, 2, 1]
                p.uc.mem_write(fx.PERSIST, record(*settings))
                # Both ways to reach OFF, and every other directed transition.
                for target in (0, 1, 2, 1, 0, 2):
                    old = settings[field]
                    self.menu_event(p, 0x16)
                    self.assertEqual(state(p)[2], old)
                    self.menu_event(p, 4 if target == (old+1) % 3 else 5, 1, 0)
                    self.assertEqual(state(p)[2], target)
                    self.menu_event(p, 0x17)
                    self.assertEqual((state(p)[0], state(p)[2]), (IQ, index))
                    self.assertEqual(p.get(item), target)
                    settings[field] = target
                    self.assertEqual(p.uc.mem_read(fx.PERSIST, 4), record(*settings))
                    # Read the parent's current value via the native I.Q. row builder.
                    out = p.uc.reg_read(UC_ARM_REG_SP) - 0xc000
                    self.assertEqual(p.call(0x157a1f4, 0x42, index, out), 1)
                    self.assertEqual(p.uc.mem_read(out+8, 4), fx.words(target))
                self.assertEqual(p.writes, [(fx.OFFSET, 4)]*6)
        self.assertEqual(warm[table:table+64], self.boot[table:table+64])

    def test_mist_parent_reentry(self):
        # Exercise the parent row cache, not just the four choices in the child.
        # Simulate a change of photo context before the I.Q. page is rebuilt.
        entries = rows(self.boot, IQ)
        p = probe(self.boot, 8)
        p.uc.mem_write(0x1381610, fx.words(0xffff8004))
        self.menu_event(p, 0x16)
        self.menu_event(p, 5, 1, 0)
        self.assertEqual((state(p)[2], p.get(fx.MIST)), (3, 3))
        for context in (0x20, 0x2c, 0x21):
            p.uc.mem_write(PHOTO_CONTEXT, bytes([context]))
            self.menu_event(p, 0x17)
            self.assertEqual(state(p)[0], IQ)
            count = 7 if self.film else 3
            self.assertEqual(p.uc.mem_read(0x12d2ee4+8, count), bytes(count), hex(context))
            self.assertEqual(state(p)[2], 8)
            self.menu_event(p, 0x16)
            self.assertEqual((state(p)[0], state(p)[2]), (entries[8][1], 3))
        self.assertEqual(p.writes, [(fx.OFFSET, 4)])
        self.menu_event(p, 4, 1, 0)
        self.assertEqual((state(p)[2], p.get(fx.MIST)), (0, 0))
        self.menu_event(p, 0x17)
        self.menu_event(p, 4, 1, 0)
        self.menu_event(p, 0x16)
        self.assertEqual(state(p)[0], entries[9][1])

    def test_native_menu(self):
        old = rows(self.original, IQ)
        new = rows(self.image, IQ)
        self.assertEqual(new[:8] + new[16 if self.selector else 15 if self.film else 11:], old)
        self.assertEqual(rows(self.image, 0xf746b8), rows(self.original, 0xf746b8))
        entries = [(8, fx.MIST, 4), (9, fx.HALO, 4), (10, fx.STAMP, 3), (7, 0x2cd, 3)]
        if self.film:
            entries += [(11, fx.GRAIN, 5), (12, fx.LEAK, 3), (13, fx.STYLE, 5), (14, fx.RATE, 3)]
        for index, item, count in entries:
            p = probe(self.image, index)

            p.uc.mem_write(0x1381610, fx.words(0xffff8004))

            start = int(item == 0x2cd)
            self.menu_event(p, 0x16)
            self.assertEqual((state(p)[0], state(p)[4], state(p)[2]), (new[index][1], count, start))
            for i in range(count + 1):
                self.menu_event(p, 4, 1, 0)
                expected = (start + i + 1) % count
                self.assertEqual((state(p)[2], p.get(item)), (expected, expected))
            self.menu_event(p, 0x17)
            self.assertEqual((state(p)[0], state(p)[2]), (IQ, index))
            self.menu_event(p, 0x16)
            self.assertEqual(state(p)[2], expected)
            if item != 0x2cd:
                self.assertEqual(refresh(p), [0, 62, 0, 1024])
                self.assertEqual(p.writes, [(fx.OFFSET, 4)] * (count+1))

    def test_set_get_and_capabilities(self):
        p = NativeProbe(self.image)
        for item, n in ((fx.MIST, 4), (fx.STAMP, 3), (fx.HALO, 4)):
            for value in range(n):
                self.assertEqual(p.set(item, value), 0)
                self.assertEqual(p.get(item), value)
                for mode in range(0x21, 0x25):
                    self.assertEqual(p.call(0xc13a84, mode, item, value), 1)
            self.assertEqual(p.get(item, default=1), 0)
            self.assertEqual(p.set(item, n), 0)
            self.assertEqual(p.set(item, 0, bank=1), 0)
        self.assertEqual(bytes(p.uc.mem_read(fx.PERSIST, 4)), record(3, 2, 3))
        for item in (fx.STAMP, fx.MIST, fx.HALO):
            self.assertEqual(p.set(item, 0x1affffff), 0)
            self.assertEqual(p.get(item), 0)
        self.assertEqual(bytes(p.uc.mem_read(fx.PERSIST, 4)), record(0, 0))

    def test_film_memory_and_upgrade(self):
        if not self.film:
            self.skipTest("legacy build")
        items = (fx.GRAIN, fx.LEAK, fx.STYLE, fx.RATE)
        p = probe(self.image, 11)
        p.uc.mem_write(fx.PERSIST, record(2, 2, 3))
        p.uc.mem_write(fx.PERSIST-16, b"F"*16)
        p.uc.mem_write(fx.PERSIST+4, b"G"*12)
        self.assertEqual([p.get(k) for k in items], [0]*4)
        for k, end in zip(items, (4, 2, 4, 2)):
            for v in range(end+1):
                p.set(k, v)
                self.assertEqual(p.get(k), v)
                self.assertEqual(p.call(0x173a758, 0x16, 0x16, 0x42, k), v)
                for mode in range(0x21, 0x25):
                    self.assertEqual(p.call(0xc13a84, mode, k, v), 1)
            n = len(p.writes)
            p.set(k, end+1)
            p.set(k, 0, bank=1)
            p.set(k, end)
            self.assertEqual(len(p.writes), n)
            self.assertEqual(p.get(k, default=1), 0)
        self.assertEqual(p.uc.mem_read(fx.PERSIST-16, 16), b"F"*16)
        self.assertEqual(p.uc.mem_read(fx.PERSIST+4, 12), b"G"*12)
        self.assertTrue(all(e == (fx.OFFSET, 4) for e in p.writes))
        self.assertEqual(p.call(0xd29420), 0)
        self.assertEqual(p.persisted[0x54:0x58], record(2, 2, 3, 4, 2, 4, 2))
        reboot = NativeProbe(self.image)
        reboot.uc.mem_write(0x11ef04c, p.persisted[4:0xc4])
        reboot.call(0xd29ea8, stop=0xd29eb8)
        self.assertEqual([reboot.get(i) for i in (fx.MIST, fx.STAMP, fx.HALO, *items)],
                         [2, 2, 3, 4, 2, 4, 2])
        for k in items:
            reboot.set(k, 0x1affffff)
        self.assertEqual(reboot.uc.mem_read(fx.PERSIST, 4), record(2, 2, 3))
        for bad in (record(1, 1, grain=5), record(1, 1, leak=3),
                    record(1, 1, style=5), record(1, 1, rate=3)):
            reboot.uc.mem_write(fx.PERSIST, bad)
            self.assertTrue(all(reboot.get(k) == 0 for k in (*items, fx.MIST, fx.HALO, fx.STAMP)))
            reboot.set(fx.GRAIN, 1)
            self.assertEqual(reboot.uc.mem_read(fx.PERSIST, 4), bad)

    def test_power_cycle_and_first_photo(self):
        # NativeProbe runs D420FC and the camera's shutdown/restore copies.
        # Only hardware storage, scheduling and low-level memory calls are modeled.
        backup = 0x13872cc
        offset = 0xeb4
        self.assertEqual(fx.PERSIST, backup+offset)
        p = NativeProbe(self.image)
        p.uc.mem_write(backup+0xe94, b"FLG1"+fx.words(2))
        p.uc.mem_write(backup+0xf24, bytes(range(256))*7)
        p.uc.mem_write(backup+0xea4, b"\xa5"*16)
        p.uc.mem_write(fx.PERSIST+4, b"\x5a"*12)
        previous = bytes(p.uc.mem_read(backup, 0x1658))
        p.set(fx.MIST, 0)
        p.set(fx.STAMP, 0)
        self.assertFalse(p.writes)
        for level in (2, 1, 3, 0):
            for stamp, halo in ((s, h) for s in (2, 1, 0) for h in (0, 1, 2, 3)):
                p.set(fx.MIST, level)
                p.set(fx.STAMP, stamp)
                p.set(fx.HALO, halo)
                n = len(p.writes)
                p.set(fx.MIST, level)
                p.set(fx.STAMP, stamp)
                p.set(fx.HALO, halo)
                self.assertEqual(len(p.writes), n)
                self.assertTrue(all(pair == (offset, 4) for pair in p.writes))
                self.assertEqual(p.call(0xd29420), 0)
                self.assertIsNotNone(p.persisted)
                self.assertEqual(p.persisted[0x54:0x58], record(level, stamp, halo))
                reboot = NativeProbe(self.image)
                reboot.uc.mem_write(0x11ef04c, p.persisted[4:0xc4])
                reboot.call(0xd29ea8, stop=0xd29eb8)
                restored = bytes(reboot.uc.mem_read(fx.PERSIST, 4))
                self.assertEqual(restored, record(level, stamp, halo))
                if (level, stamp, halo) == (2, 2, 2):
                    frame = mist._make_point_light_buf(2048, 1024, 2048)
                    fresh = self.start()
                    mount(fresh, self.module, kernel=self.kernel)
                    loaded = bytes(fresh.mem_read(0, len(self.image)))
                    got = render(loaded, frame, 2048, 1024, restored=restored)[0]
                    self.assertTrue(got == render(loaded, frame, 2048, 1024, level=2, stamp=2, halo=2)[0])
                    self.assertTrue(got != frame)
                self.assertEqual((reboot.get(fx.MIST), reboot.get(fx.STAMP)), (level, stamp))
                self.assertEqual(reboot.get(fx.HALO), halo)
                self.assertEqual(reboot.get(0x2cd), 2)
                self.assertEqual(reboot.writes, [])
        after = bytes(p.uc.mem_read(backup, 0x1658))
        self.assertTrue(previous[0x10:offset] == after[0x10:offset])
        self.assertTrue(previous[offset+4:] == after[offset+4:])
        p.set(fx.MIST, 3)
        p.set(fx.STAMP, 2)
        p.set(0x2cd, 1)
        self.assertEqual((p.get(fx.MIST), p.get(fx.STAMP)), (3, 2))
        self.assertEqual(p.call(0xd29b64, 2), 0)
        self.assertEqual(p.get(fx.HALO), 0)
        self.assertEqual((p.get(fx.MIST), p.get(fx.STAMP)), (0, 0))

    def test_invalid_records_and_failed_save(self):
        p = NativeProbe(self.image)
        for raw in (bytes(4), b"\xff"*4, record(4, 0), record(1, 3), record(0, 0, 4),
                    b"\x03\x02\x00\x00", b"\x03\x02\x45\x5b"):
            p.uc.mem_write(fx.PERSIST, raw)
            self.assertEqual((p.get(fx.MIST), p.get(fx.STAMP)), (0, 0))
            src = bytes(4096)
            self.assertEqual(render(self.image, src, 6000, 4000, restored=raw), (src, []))
        self.assertFalse(p.writes)
        p.uc.mem_write(fx.PERSIST, b"TEST")
        p.set(fx.STAMP, 1)
        self.assertEqual(bytes(p.uc.mem_read(fx.PERSIST, 4)), b"TEST")
        self.assertFalse(p.writes)
        p.uc.mem_write(fx.PERSIST, b"\xff"*4)
        p.set(fx.MIST, 2)
        self.assertEqual(bytes(p.uc.mem_read(fx.PERSIST, 4)), record(2, 0))

        def reject(mu, pc, size, data):
            mu.reg_write(UC_ARM_REG_R0, 0xffffffc1)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        p.uc.hook_add(UC_HOOK_CODE, reject, begin=0xd420fc, end=0xd420fc)
        p.set(fx.STAMP, 1)
        self.assertEqual((p.get(fx.MIST), p.get(fx.STAMP)), (2, 0))

    def test_mist_reference_and_combined_order(self):
        w, h = 2048, 1024
        src = mist._make_point_light_buf(w, h, w)
        for level, strength in enumerate((36, 72, 108), 1):
            rendered, calls = render(self.image, src, w, h, level=level)
            expected = (highlight_reference(src, w, h, level) if self.highlight else
                        mist.black_mist_reference_y0y1cbcr(src, w, h, w, strength=strength))
            self.assertTrue(rendered == expected, level)
            self.assertTrue(calls)
            for stamp in (1, 2):
                both = render(self.image, src, w, h, level=level, stamp=stamp)[0]
                self.assertTrue(both == render(self.image, expected, w, h, stamp=stamp)[0])
                self.assertTrue(both != expected)

    def test_mist_thin_lights_and_partial_cells(self):
        import numpy as np
        w, h = 2048, 1024
        scene = np.full((h,w//2,4), (16,16,128,128), np.uint8)
        dark = scene.tobytes()
        result, calls = render(self.image, dark, w, h, level=3)
        self.assertTrue(result == dark)
        self.assertFalse(any(pc == mist.DCACHE_CLEAN_RANGE_VA for pc, _, _ in calls))
        scene[512:516,100:-100,:2] = 255
        buf = scene.tobytes()
        for level in (1,2,3):
            out = render(self.image, buf, w, h, level=level)[0]
            if self.highlight:
                arr = np.frombuffer(out, np.uint8).reshape(scene.shape)
                self.assertTrue(np.array_equal(arr[:,:,2:], scene[:,:,2:]))
                self.assertTrue((arr[:,:,:2] >= scene[:,:,:2]).all())
                self.assertTrue(arr[511,512,0] > arr[502,512,0] > arr[497,512,0] > 16)
                self.assertEqual(arr[487,512,0], 16)
                self.assertTrue(out == highlight_reference(buf,w,h,level))
            else:
                self.assertTrue(out == buf)
        for w, h in ((2050,1009), (4098,1047)):
            x, y, stride = 22, 7, w+78
            frame = np.random.default_rng(215).integers(0,256,(h+y+3,stride//2,4),dtype=np.uint8)
            roi = frame[y:y+h,x//2:(x+w)//2]
            roi[:50,:,:2] = 24
            roi[-6:,-10:,:2] = 255
            src = frame.tobytes()
            out, _ = render(self.image, src, w, h, stride=stride, x=x, y=y, level=3)
            ref = (highlight_reference(roi.tobytes(),w,h,3) if self.highlight else
                   mist.black_mist_reference_y0y1cbcr(roi.tobytes(), w, h, w, strength=108))
            roi[:] = np.frombuffer(ref, np.uint8).reshape(roi.shape)
            self.assertTrue(out == frame.tobytes(), (w,h))

    def test_halation(self):
        w, h = 2048, 1024
        mu = self.start()
        mount(mu, self.module, kernel=self.kernel)
        ready = bytes(mu.mem_read(0, len(self.image)))
        dark = bytes((20, 20, 128, 128)) * (w*h//2)
        src = bytearray(dark)
        for y in range(494, 530):
            start = (y*w+1006)*2
            src[start:start+72] = b"\xff\xff\x80\x80"*18
        src = bytes(src)
        def shot(mode, **opts):
            return render(ready, src, w, h, halo=mode, **opts)[0]
        self.assertEqual(shot(0), src)
        self.assertTrue(render(self.image, src, w, h, halo=2) == (src, []))
        for sample in (dark, bytes((240, 240, 128, 128))*(w*h//2)):
            self.assertTrue(render(ready, sample, w, h, halo=2)[0] == sample)
        weak, strong, auto = (shot(i) for i in (1, 2, 3))
        edge = (512*w+1046)*2
        self.assertGreater(weak[edge+3], 128)
        self.assertGreater(strong[edge+3], weak[edge+3])
        self.assertGreater(auto[edge+3], weak[edge+3])
        self.assertNotEqual(strong[edge+3], auto[edge+3])
        self.assertLess(strong[edge+2], 128)
        self.assertGreater(strong[edge], 20)
        self.assertEqual(strong[(512*w+1024)*2:][:4], b"\xff\xff\x80\x80")
        self.assertTrue(strong[:w*400*2] == src[:w*400*2])
        self.assertTrue(strong[w*640*2:] == src[w*640*2:])
        for stamp in (0, 1, 2):
            combined = shot(2, level=2, stamp=stamp)
            expected = render(self.image, strong, w, h, level=2, stamp=stamp)[0]
            self.assertTrue(combined == expected)
            self.assertTrue(combined != render(self.image, src, w, h, level=2, stamp=stamp)[0])
            self.assertTrue(render(self.image, src, w, h, halo=2, level=2, stamp=stamp)[0] ==
                            render(self.image, src, w, h, level=2, stamp=stamp)[0])

    def test_halo_reference_with_padding(self):
        # Independent full-frame reference. Exercise a partial bottom and right
        # cell, nonzero offsets, timestamps left off, clipping and row padding.
        import numpy as np
        w, h, x, y, stride = 2050, 1009, 22, 7, 2112
        pixels = np.random.default_rng(215).integers(0, 256, (h+y+4, stride//2, 4), dtype=np.uint8)
        ref = pixels.copy()
        roi = ref[y:y+h, x//2:(x+w)//2]
        roi[-21:, -25:] = (255, 255, 128, 128)
        roi[:18, :20] = (255, 255, 128, 128)
        src = ref.tobytes()
        lut = np.frombuffer(self.module, dtype=np.uint8).astype(np.int32)
        nx, ny = (w+15)//16, (h+15)//16
        sy = np.minimum(np.arange(2, ny*16, 4), h-1)
        sx = np.minimum(np.arange(1, nx*8, 2), w//2-1)
        samples = roi[sy[:,None], sx].astype(np.int32)
        energy = lut[(samples[:,:,3]//16)*64 + samples[:,:,:2].max(axis=2)//4]
        grid = (energy.reshape(ny,4,nx,4).sum(axis=(1,3))+8)//16
        for _ in range(2):
            a = np.pad(grid, ((0,0),(1,1)), mode="edge")
            grid = (a[:,2:]+2*a[:,1:-1]+a[:,:-2]+2)//4
        a = np.pad(grid, ((2,3),(0,0)), mode="edge")
        grid = (a[:-4]+4*a[1:-3]+6*a[2:-2]+4*a[3:-1]+a[4:]+8)//16
        grid = np.pad(grid, ((0,0),(0,1)), mode="edge")
        iy, fy = np.divmod(np.maximum(np.arange(h)-8, 0), 16)
        ix, fxp = np.divmod(np.maximum(np.arange(0,w,2)-8, 0), 16)
        tmp = grid[iy]*(16-fy[:,None]) + grid[iy+1]*fy[:,None]
        index = (tmp[:,ix]*(16-fxp) + tmp[:,ix+1]*fxp)//1024
        glow = lut[3072 + (roi[:,:,:2].max(axis=2).astype(np.int32)//8)*64 + index]
        lift = (5*glow+4)//8
        delta = np.stack((lift,lift,-((3*glow+4)//8),glow), axis=2)
        roi[:] = np.clip(roi.astype(np.int32)+delta, 0, 255)
        mu = self.start()
        mount(mu, self.module, kernel=self.kernel)
        ready = bytes(mu.mem_read(0, len(self.image)))
        actual, _ = render(ready, src, w, h, halo=2, x=x, y=y, stride=stride)
        self.assertTrue(actual == ref.tobytes())

    def test_film_settings_combinations(self):
        if not self.film:
            self.skipTest("legacy build")
        import itertools
        mu = machine(self.boot)
        items = (fx.MIST, fx.STAMP, fx.HALO, fx.GRAIN, fx.LEAK, fx.STYLE, fx.RATE)
        cases = itertools.product(*(range(n) for n in (4, 3, 4, 5, 3, 5, 3)))
        for index, case in enumerate(cases, 1):
            mu.mem_write(fx.PERSIST, record(*case))
            got = tuple(call(mu, 0xc06810, key, 0, 0, 7, count=500) for key in items)
            self.assertEqual(got, case)
        self.assertEqual(index, 10800)

    def test_silver_grain(self):
        if not self.film:
            self.skipTest("legacy build")
        import numpy as np
        w, h = 2048, 1024
        pattern = np.full((h, w//2, 4), (128, 128, 83, 192), np.uint8)
        pattern[:16, :, :2] = (0, 255)
        pattern[16:32, :, :2] = (8, 247)
        src = pattern.tobytes()
        deviations = []
        for n in range(1, 5):
            raw, events = render(self.image, src, w, h, grain=n)
            out = np.frombuffer(raw, np.uint8).reshape(pattern.shape)
            self.assertTrue(np.array_equal(out[:,:,2:], pattern[:,:,2:]))
            self.assertTrue(np.array_equal(out[:16], pattern[:16]))
            self.assertEqual(len(events), 2*((h+63)//64))
            mid = out[32:,:,:2].astype(float)
            self.assertAlmostEqual(mid.mean(), 128, delta=.05)
            deviations.append(mid.std())
            self.assertLess(out[16:32,:,0].std(), mid.std()/4)
            self.assertLess(out[16:32,:,1].std(), mid.std()/4)
        self.assertTrue(all(b > a+1 for a,b in zip(deviations, deviations[1:])))
        self.assertGreater(deviations[0], 2)
        self.assertLess(deviations[-1], 16)
        self.assertTrue(render(self.image, src, w, h, grain=4, sequence=1)[0] != raw)
        for stock in (0, 1, 255):
            self.assertTrue(render(self.image, src, w, h, grain=4, stock_grain=stock) == (src, []))

    def test_light_leak_modes_and_probability(self):
        if not self.film:
            self.skipTest("legacy build")
        import numpy as np
        w, h = 2048, 1024
        src = bytes((38, 30, 128, 128))*(w*h//2)
        def shot(style, mode=2, rate=0, seq=0):
            return render(self.image, src, w, h, leak=mode, style=style, rate=rate, sequence=seq)[0]
        self.assertTrue(render(self.image, src, w, h, style=3, rate=2) == (src, []))
        styles = [shot(i) for i in range(1, 5)]
        self.assertEqual(len({fx.digest(v) for v in styles}), 4)
        self.assertTrue(shot(0) == styles[3])
        for output in styles:
            rows = np.frombuffer(output, np.uint8).reshape(h, w//2, 4)
            self.assertTrue((rows[:,:,:2] >= (38,30)).all())
            self.assertTrue((rows[:,3*w//16:] == (38,30,128,128)).all())
            self.assertGreater(rows[:,:,3].max(), 150)
            self.assertLess(rows[:,:,2].min(), 117)
        self.assertLess(max(shot(2, 1)[::4]), max(styles[1][::4]))
        self.assertTrue(shot(3, seq=1) != styles[2])
        for seq, half, quarter in ((0, False, False), (3, True, False), (5, True, True)):
            for rate, fired in ((1, half), (2, quarter)):
                self.assertEqual(shot(1, rate=rate, seq=seq) != src, fired)
        white = bytes((255,255,128,128))*(w*h//2)
        self.assertTrue(render(self.image, white, w, h, leak=2, style=4)[0] == white)

    def test_all_five_and_padding(self):
        if not self.film:
            self.skipTest("legacy build")
        import numpy as np
        mu = self.start()
        mount(mu, self.module, kernel=self.kernel)
        ready = bytes(mu.mem_read(0, len(self.boot)))
        w, h, x, y, stride = 2050, 1009, 22, 7, 2112
        buf = np.full((h+y+5, stride//2, 4), (73, 86, 118, 132), np.uint8)
        buf[500:560, 500:560] = (255, 255, 128, 128)
        src = buf.tobytes()
        def shot(raw, **kw):
            return render(ready, raw, w, h, x=x, y=y, stride=stride, sequence=5, **kw)[0]
        expected = src
        for args in (dict(halo=2), dict(level=2), dict(leak=2, style=4, rate=2), dict(grain=2), dict(stamp=2)):
            updated = shot(expected, **args)
            self.assertTrue(updated != expected, args)
            expected = updated
        got = shot(src, restored=record(2, 2, 2, 2, 2, 4, 2))
        self.assertTrue(got == expected)
        view = np.frombuffer(got, np.uint8).reshape(buf.shape)
        buf[y:y+h, x//2:(x+w)//2] = view[y:y+h, x//2:(x+w)//2]
        self.assertTrue(got == buf.tobytes())
        for opts in (dict(busy=1), dict(unloaded=True)):
            self.assertTrue(shot(src, grain=4, leak=2, **opts) == src)
        for sw, sh in ((160,120), (1620,1080)):
            self.assertTrue(render(ready, src, sw, sh, grain=3, leak=1) == (src, []))

    def test_guards(self):
        src = bytes((18, 18, 128, 128)) * 1024
        for w, h, kw in ((160, 120, {}), (1620, 1080, {}), (6000, 4000, {"x": 1, "stride": 6016}),
                         (6000, 4000, {"busy": 1}), (6000, 4000, {"unloaded": True}),
                         (6000, 4000, {"busy": 255}), (6000, 4000, {"x": 20}),
                         (6402, 4000, {}), (6000, 4481, {})):
            self.assertEqual(render(self.image, src, w, h, level=2, stamp=2, **kw), (src, []))
        self.assertEqual(render(self.image, src, 6000, 4000), (src, []))
        self.assertEqual(render(self.image, src, 6000, 4000, level=4, stamp=3), (src, []))
        for stamp in (1, 2):
            for rtc in (bytes(6), bytes((26, 2, 29, 0, 0, 0)), bytes((26, 12, 28, 24, 0, 0))):
                self.assertEqual(render(self.image, src, 6000, 4000, stamp=stamp, rtc=rtc), (src, []))


    def test_standalone_equivalence(self):
        w, h = 6000, 3376
        buf = mist._make_point_light_buf(w, h, w)
        legacy = mist._patch_ffboot_black_mist(self.stock)[0]
        self.assertEqual(fx.digest(legacy), "ed00d9abc9cd35346182b697565e89d8bff5bed9d87fa69300a2bb2c05f367cf")
        expected = mist._run_black_mist_unicorn(legacy, stride_px=w, x_off=0, y_off=0,
                                               width_px=w, height_px=h, src_buf=FRAME,
                                               init_buf=buf, max_insns=900_000_000)
        self.assertTrue(expected["abi_ok"])
        result = render(self.image, buf, w, h, level=2)[0]
        if self.highlight:
            self.assertTrue(result != expected["out_buf"])
            self.assertTrue(result == highlight_reference(buf, w, h, 2))
        else:
            self.assertTrue(result == expected["out_buf"])
        legacy = date._patch_ffboot_datestamp(self.stock)[0]
        self.assertEqual(fx.digest(legacy), "6bc1f20de573c5002d4f69eaa340418aa87302629acec5e661aa437a4a1e5c47")
        for w, h in ((6000, 3376), (3008, 1104)):
            buf = bytes((18, 42, 73, 160)) * (w*h//2)
            expected = date._run_datestamp_unicorn_case(
                legacy, self.stock, stride_px=w, x_off=0, y_off=0, width_px=w, height_px=h,
                src_buf=FRAME, init_buf=buf, rtc_bytes=NOW)
            self.assertTrue(expected["abi_ok"] and expected["modified_words"] > 0)
            self.assertTrue(render(self.image, buf, w, h, stamp=1)[0] == expected["out_buf"])

    def test_rtc_and_crop(self):
        for w, h in ((6000, 4000), (4240, 1568), (3008, 1104), (2000, 2000)):
            stride, x, y = w+64, 32, 16
            pitch = stride*2
            buf = bytes((228, 228, 128, 128)) * (stride*(h+y)//2)
            for mode in (1, 2):
                def shot(rtc: bytes, tz: int = 0) -> bytes:
                    got, calls = render(self.image, buf, w, h, stamp=mode, stride=stride,
                                        x=x, y=y, rtc=rtc, tz=tz)
                    self.assertEqual([a for a, _, _ in calls],
                                     [mist.DCACHE_CLEAN_INV_RANGE_VA, mist.DCACHE_CLEAN_RANGE_VA])
                    return got

                out = shot(bytes((26, 12, 26, 23, 30, 0)), 2)
                self.assertTrue(out == shot(bytes((26, 12, 27, 1, 30, 0))))
                self.assertEqual(out == shot(bytes((26, 12, 27, 1, 31, 0))), mode == 1)
                if mode == 1:
                    left, top, bw, bh, _ = date._expected_box(w, h, x, y)
                else:
                    scale = 8 if w >= 5000 else 6 if w >= 3600 else 4
                    bw, bh = 95*scale+2, 7*scale+2
                    left = x+w-((w >> 4) & ~1)-bw
                    top = y+h-((h >> 4) & ~1)-bh
                erased = bytearray(out)
                for row in range(top, top+bh):
                    off = row*pitch + left*2
                    if mode == 1:
                        self.assertGreaterEqual(min(out[off:off+bw*2:4]), 228)
                        self.assertGreaterEqual(min(out[off+1:off+bw*2:4]), 228)
                    erased[off:off+bw*2] = buf[off:off+bw*2]
                self.assertTrue(out != buf and erased == buf)

    def test_resources_and_unchanged_regions(self):
        uc = machine(self.boot)
        labels = fx.FILM_LABELS if self.film else fx.SD_LABELS if self.external else fx.LABELS
        if self.bundled:
            labels = fx.BUNDLED_LABELS
        if self.selector:
            labels += fs.LABELS
        expected = self.original[fx.OLD_MSG:fx.OLD_MSG+81*66] + b"".join(
            fx.build_msg_ext_entry(t, (0, 0, 30, 36, 48)) for t in labels)
        for i in range(81+len(labels)):
            va = call(uc, 0x029ffe98, 0xf75+i, 0)
            self.assertEqual(bytes(uc.mem_read(va, 66)), expected[i*66:i*66+66])
        # Confirm there are no unrelated changes to any segment.
        allowed = [(fx.GET_BODY, 416), (fx.STATUS, 4), (fx.SD_HOOK, 4),
                   (fx.JPEG, 4), (fx.CODE, fx.CODE_LIMIT-fx.CODE),
                   (self.msg, len(expected)), (fx.OLD_MSG, 81*66), (fx.CAP_END, 0x78f4b0-fx.CAP_END),
                   (0xf61b34, 8), (0x10ecf84, 80)]
        if self.film:
            allowed.append((fx.CONV5, 96))
        if self.selector:
            allowed.extend([(fs.DECODER, 128), (fs.CONVERSION, 48)])
            allowed.extend((a, 4) for a in fs.CALLERS)
        for base in (0x10d15b8, 0xc06828, 0xbcb320):
            allowed.append((base+fx.MIST*4, 12))
            if self.selector:
                allowed.append((base+fs.TOGGLE*4, 4))
            if self.film:
                allowed.extend((base+item*4, 4) for item in (fx.GRAIN, fx.LEAK, fx.STYLE, fx.RATE))
        allowed.extend((addr, 8) for addr in fx.MSG_EXT_BASE_REFS)
        allowed.extend((addr, 4) for addr in fx.MSG_EXT_MAX_F79_REFS+fx.MSG_EXT_MAX_F78_REFS)
        if self.external:
            allowed.append((self.loader, fx.SD_END-self.loader))
        allowed.extend([(fx.READ_ENTRY, 12), (fx.SLOT_LITERAL, 4), (fx.SLOTS, 12)])
        if not self.bundled:
            allowed.append((fx.FILE_ENTRY, 8))
        if self.bundled:
            allowed.extend([(fx.APP_READY, 4), (fx.READY_BODY, fx.READY_END-fx.READY_BODY),
                            (fx.STATUS, 8), (fx.LIGHT, 1024), (fx.TONES, 6144),
                            (self.code, fx.BUNDLE_END-self.code)])
        restored = bytearray(self.boot)
        for va, size in allowed:
            restored[va:va+size] = self.original[va:va+size]
        self.assertTrue(restored == self.original)

    def test_native_permissions(self):
        # Run the stock range setup, collecting its mapping requests. Replay
        # the same R/W/X arguments in the camera's actual page table builder.
        mu = machine(self.original)
        native_map(mu)
        ranges = []

        def observe(m, pc, size, _):
            ranges.append(tuple(m.reg_read(UC_ARM_REG_R0+i) for i in range(3)))
            m.reg_write(UC_ARM_REG_R0, 0)
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

        handle = mu.hook_add(UC_HOOK_CODE, observe, begin=0xd3a910, end=0xd3a910)
        call(mu, 0xd4101c, stop=0xd41064)
        call(mu, 0x157a028, stop=0x157a070)
        mu.hook_del(handle)
        self.assertEqual(ranges, [(0xb51000, 0x328000, 5), (0xe79000, 0x24e000, 1),
                                  (0x10c8000, 0x25000, 3), (0x156d000, 0x5b5000, 5),
                                  (0x1b22000, 0x1af000, 1), (0x1cd1000, 0x32000, 3)])

        def hardware(m, pc, size, _):
            if pc == 0x57e64:
                m.reg_write(UC_ARM_REG_R0, 0)
            m.reg_write(UC_ARM_REG_PC, m.reg_read(UC_ARM_REG_LR))

        for pc in (0x57e64, 0x58f84, 0x49130, 0x58f9c, 0x58c84):
            mu.hook_add(UC_HOOK_CODE, hardware, begin=pc, end=pc)
        for start, size, mode in ranges:
            mu.mem_write(STACK, fx.words((mode>>2)&1, int(not mode&8)))
            self.assertEqual(call(mu, 0x58748, start, size, mode&1, (mode>>1)&1,
                                  count=6000000), 0)

        def access(address):
            def word(va):
                return int.from_bytes(mu.mem_read(va, 4), "little")
            desc = word(0x10c000+4*(address>>20))
            if desc & 3 == 1:
                desc = word((desc&~1023)+4*((address>>12)&255))
                return (desc>>4)&3 | (desc>>7)&4
            return (desc>>10)&3 | (desc>>13)&4

        for address in (fx.SD_HOOK, 0xbcc060, 0xf61b34, fx.JPEG, fx.GET_BODY):
            self.assertEqual(access(address), 7, hex(address))
        self.assertEqual(access(fx.SLOTS), 3)
        for phase, addr in ((1, fx.SD_HOOK), (1, 0xbcc060), (2, fx.JPEG), (3, fx.GET_BODY)):
            with self.assertRaisesRegex(ValueError, "protected segment"):
                fx.check_stage_writes(phase, [(addr, bytes(4))])
        fx.check_stage_writes(1, [(fx.SLOTS, bytes(12)), (fx.GET_BODY, bytes(416))])

    def test_before_seg1(self):
        # Seg1 isn't accessible. Test the exact Stage A set of changes with
        # no mapping there, so even a speculative settings probe fails.
        va = fb.PATCH_DATA_START
        stage_a = bytearray(self.stock)
        self.assertTrue(fb.simulate_apply_group(stage_a, self.mini, va))
        base = fx.read_base(Path(os.environ["XH1_BASE"]))[0]
        expected = bytearray(self.stock)
        self.assertTrue(fb.simulate_apply_group(expected, base, va))
        # The immutable segment-zero tables use early entries before B1.
        # Check stock fallbacks even if the RAM held stale pointers.
        self.assertEqual(stage_a[fx.SLOTS:fx.SLOTS+12], fx.INITIAL_SLOTS)
        expected[0xb51000:0x10ed000] = self.boot[0xb51000:0x10ed000]
        expected[fx.SLOTS:fx.SLOTS+12] = fx.INITIAL_SLOTS
        if self.selector:
            expected[fs.MENU_CODE:fs.TITLES] = self.boot[fs.MENU_CODE:fs.TITLES]
        self.assertTrue(stage_a == expected)
        mu = machine(bytes(stage_a))
        mu.mem_unmap(0x156d000, 0x1d03000-0x156d000)
        self.assertEqual(mount(mu, self.module, kernel=self.kernel), [])
        # Reject either wrong Stage B1 fingerprint before updating any
        # dispatch, I.Q. or image-processing address.
        ptr = fb.rd32(self.mini, fb.TBL_PTRS_VA)
        for field in (ptr, ptr+8):
            addr = fb.rd32(self.mini, field)
            original = fb.rd32(self.mini, field+4)
            mu = machine(bytes(stage_a))
            mu.mem_write(0, self.mini)
            mu.mem_write(addr, fx.words(original ^ 1))
            a = fb.SEG0_HOOK_B1_VA
            call(mu, a, 0, stop=a+4)
            self.assertTrue(mu.mem_read(0xb51000, 0x10ed000-0xb51000) == expected[0xb51000:0x10ed000])
            for dest in (fx.JPEG, fx.GET_BODY, fx.BUSY, self.loader, self.code):
                self.assertEqual(mu.mem_read(dest, 4), self.mini[dest:dest+4] if dest < len(self.mini)
                                 else expected[dest:dest+4])
        p = NativeProbe(bytes(stage_a), early=True)
        for item in (fx.MIST, fx.HALO, fx.STAMP, fx.GRAIN, fx.LEAK, fx.STYLE,
                     fx.RATE, fs.PARENT, fs.TOGGLE):
            for bank in (0, 1):
                self.assertEqual(p.get(item, bank=bank), int(self.selector and item == fs.TOGGLE))
                self.assertEqual(p.set(item, 0x1affffff, bank=bank), 0)
        self.assertFalse(p.writes)

    def test_bundled_handoff(self):
        if not self.bundled:
            return
        # Seg1 is initially data. A read between B1 and the OS handover
        # must not fetch either of the application's new settings handlers.
        pure = fb.unpack_pure_flash_215(ROOT.parent / "analysis/FWUP0015.DAT")
        uc = machine(pure)
        uc.mem_write(0, self.mini)
        uc.mem_write(fx.SLOTS, b"\xa5"*12)
        uc.mem_write(fx.BUSY, b"\xff"*8)
        uc.mem_write(fx.PERSIST, record(2, 1, 3, 4, 2, 3, 1))
        items = (fx.MIST, fx.STAMP, fx.HALO, fx.GRAIN, fx.LEAK, fx.STYLE, fx.RATE)

        def cache(mu, pc, size, data):
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        for addr in (fb.LOADER_CACHE_FN, fb.SEG0_CACHE_FN):
            uc.hook_add(UC_HOOK_CODE, cache, begin=addr, end=addr)
        a = fb.LOADER_STAGE_A_AT
        call(uc, a, 0, stop=a+4, count=500000)
        uc.mem_protect(0xb51000, 0xe79000-0xb51000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_protect(0xe79000, 0x10c7000-0xe79000, UC_PROT_READ)
        uc.mem_protect(0x156d000, 0x796000, UC_PROT_READ | UC_PROT_WRITE)
        for hook in (fb.SEG0_HOOK_B1_VA, fb.SEG0_HOOK_B2_VA, fb.SEG0_HOOK_B3_VA):
            call(uc, hook, 0, stop=hook+4, count=5000000)
            for item in items:
                self.assertEqual(call(uc, 0xb510b8, item, 0), 0)
            self.assertEqual(uc.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
        self.assertEqual(uc.mem_read(fx.BUSY, 8), b"\xff"*8)
        self.assertEqual(uc.mem_read(fx.PERSIST, 4), record(2, 1, 3, 4, 2, 3, 1))

        # Follow the stock segment table and its actual entry point. Reflect
        # the OS's original permission requests in the emulator in order.
        requests = []
        def native_permissions(mu, pc, size, data):
            lo, length, flags = (mu.reg_read(UC_ARM_REG_R0+i) for i in range(3))
            requests.append((lo, length, flags))
            self.assertEqual(mu.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
            mu.mem_protect(lo, length, flags & 7)
            mu.reg_write(UC_ARM_REG_R0, 0)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        uc.hook_add(UC_HOOK_CODE, native_permissions, begin=0xd3a910, end=0xd3a910)
        uc.reg_write(UC_ARM_REG_SP, STACK)
        uc.reg_write(UC_ARM_REG_LR, STOP)
        uc.emu_start(0xd4165c, fx.APP_READY, count=10000)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), fx.APP_READY)
        self.assertEqual(requests, [(0x156d000, 0x796000, 7),
                                    (0x156d000, 0x5b5000, 5), (0x1b22000, 0x1af000, 1),
                                    (0x1cd1000, 0x32000, 3), (0x1cd1000, 0x1b000, 11),
                                    (0x1d03000, 0x955000, 3), (0x1d03000, 0x8000, 11)])
        preserved = [UC_ARM_REG_R0+i for i in range(1, 13)] + [UC_ARM_REG_SP, UC_ARM_REG_LR]
        before = [uc.reg_read(reg) for reg in preserved]
        uc.emu_start(fx.APP_READY, fx.APP_READY+4, count=100)
        self.assertEqual(uc.reg_read(UC_ARM_REG_PC), fx.APP_READY+4)
        self.assertEqual(uc.reg_read(UC_ARM_REG_R0), 0x100)
        self.assertEqual([uc.reg_read(reg) for reg in preserved], before)
        self.assertEqual(uc.mem_read(fx.BUSY, 8), bytes(8))
        self.assertEqual(uc.mem_read(fx.SLOTS, 12), self.boot[fx.SLOTS:fx.SLOTS+12])
        self.assertEqual([call(uc, 0xb510b8, item, 0) for item in items], [2, 1, 3, 4, 2, 3, 1])
        self.assertEqual(uc.mem_read(fx.PERSIST, 4), record(2, 1, 3, 4, 2, 3, 1))

    def test_fastboot_arm_stages(self):
        from scripts.verify_fastboot_grip import check_cpu
        for core in (0, 1):
            for source in (0, 1, 2):
                check_cpu(self.mini, True, core, source)
        base = fx.read_base(Path(os.environ["XH1_BASE"]))[0]
        self.assertEqual(self.mini[:fb.TBL_PTRS_VA], base[:fb.TBL_PTRS_VA])
        self.assertEqual(len(self.mini), 208*1024 if self.bundled else 204800)
        pure = fb.unpack_pure_flash_215(ROOT.parent / "analysis/FWUP0015.DAT")
        uc = machine(pure)
        uc.mem_write(0, self.mini)
        if self.bundled:
            # No boot stage or FFDB call may even read the bundled engine.
            uc.mem_unmap(self.code, fx.BUNDLE_END-self.code)
        lcd, end = fb.lcd_exposure_span(self.image)
        uc.mem_write(lcd, b"\xff"*(end-lcd))
        size = 8 if self.film else 4
        uc.mem_write(fx.BUSY, b"\xff"*size)
        uc.mem_write(fx.GET_BODY, b"\xff"*416)
        uc.mem_write(fx.SLOTS, b"\xa5"*12)
        table = fb.rd32(self.boot, fx.ultimate.SEG0_CONV_INDEX_VA + fx.STAMP*4)
        uc.mem_write(table, b"\xa5"*64)
        calls = []

        def cache(mu, addr, size, data):
            calls.append(addr)
            mu.reg_write(UC_ARM_REG_PC, mu.reg_read(UC_ARM_REG_LR))

        for addr in (fb.LOADER_CACHE_FN, fb.SEG0_CACHE_FN):
            uc.hook_add(UC_HOOK_CODE, cache, begin=addr, end=addr)
        a = fb.LOADER_STAGE_A_AT
        call(uc, a, 1, stop=a+4)
        self.assertFalse(calls)
        self.assertEqual(bytes(uc.mem_read(fx.BUSY, size)), b"\xff"*size)
        call(uc, a, 0, stop=a+4, count=500000)
        self.assertEqual(uc.mem_read(table, 64), self.boot[table:table+64])
        self.assertEqual(uc.mem_read(fx.SLOTS, 12), fx.INITIAL_SLOTS)
        self.assertEqual(bytes(uc.mem_read(fx.BUSY, size)), b"\xff"*size)
        self.assertEqual(bytes(uc.mem_read(lcd, end-lcd)), self.image[lcd:end])
        for item in (fx.MIST, fx.STAMP, fx.HALO):
            self.assertEqual(call(uc, 0xc06810, item, 0, 0, 7), 0)
        for dirty in (0, 1, 0xffffffff, 0xaaaaaaaa, 0xdeadbeef):
            uc.mem_write(0x156df8c, fx.words(dirty))
            self.assertEqual(call(uc, 0xc06810, 0x2cd, 0, 0, 7), 1)
        uc.mem_write(fx.GET_BODY, pure[fx.GET_BODY:0x1b21a80])
        uc.mem_write(0x156df8c, pure[0x156df8c:0x156df90])
        if self.external:
            uc.mem_write(fx.STATUS, fx.words(1, fx.CORE_READY))
        for hook in (fb.SEG0_HOOK_B1_VA, fb.SEG0_HOOK_B2_VA, fb.SEG0_HOOK_B3_VA):
            # Model the original segment permissions instead of Unicorn's
            # fully writable defaults. A later write must stop the replay.
            if hook == fb.SEG0_HOOK_B1_VA:
                uc.mem_protect(0xb51000, 0xe79000-0xb51000, UC_PROT_READ | UC_PROT_EXEC)
                uc.mem_protect(0xe79000, 0x10c7000-0xe79000, UC_PROT_READ)
            if hook == fb.SEG0_HOOK_B2_VA:
                uc.mem_protect(0x156d000, 0x1b22000-0x156d000, UC_PROT_READ | UC_PROT_EXEC)
                uc.mem_protect(0x1b22000, 0x1cd1000-0x1b22000, UC_PROT_READ)
            call(uc, hook, 0, stop=hook+4, count=5000000)
            slots = fx.INITIAL_SLOTS if self.bundled else self.boot[fx.SLOTS:fx.SLOTS+12]
            self.assertEqual(uc.mem_read(fx.SLOTS, 12), slots)
            if self.bundled and hook != fb.SEG0_HOOK_B3_VA:
                self.assertEqual(uc.mem_read(fx.JPEG, 4), self.boot[fx.JPEG:fx.JPEG+4])
                for item in (fx.MIST, fx.STAMP, fx.HALO, fx.GRAIN, fx.LEAK, fx.RATE, fx.STYLE):
                    self.assertEqual(call(uc, 0xc06810, item, 0, 0, 7), 0)
        if self.bundled:
            self.assertEqual(call(uc, fx.APP_READY, stop=fx.APP_READY+4), 0x100)
        self.assertEqual(bytes(uc.mem_read(fx.BUSY, size)), bytes(size))
        if self.selector:
            for a, n in ((fs.MENU_CODE, fs.TITLES-fs.MENU_CODE), (fs.TITLES, 30*48)):
                block = self.boot[a:a+n]
                self.assertEqual(uc.mem_read(a, n), block.rstrip(b"\xff").ljust(n, b"\x00")
                                 if a == fs.MENU_CODE else block)
        self.assertEqual(calls, [fb.LOADER_CACHE_FN]+[fb.SEG0_CACHE_FN]*3)
        expected = bytearray(pure)
        for p in sorted(struct.unpack_from("<4I", base, fb.TBL_PTRS_VA)):
            self.assertTrue(fb.simulate_apply_group(expected, base, p))
        for lo, hi in ((0xb51000, 0x10ed000), (0x156d000, 0x1d03000), (0x2658000, 0x30dc000),
                       (0x1e0000, 0x620000), (0x6f0000, 0x790000)):
            # Only the SD-loader variants of three stock instructions differ from pure.
            block = bytearray(self.boot[lo:hi])
            for start, stop in fb.EXCLUDED_RANGES:
                if lo <= start < hi:
                    block[start-lo:stop-lo] = expected[start:stop]
            self.assertTrue(uc.mem_read(lo, hi-lo) == block, hex(lo))
        if self.external:
            self.assertEqual(uc.mem_read(fx.STATUS, 8), fx.words(fx.PENDING, 0))
            loader = fx.compile_loader(fx.DEFAULT_ZIG, self.kernel, self.module, film=self.film, selector=self.selector)
            self.assertEqual(uc.mem_read(self.loader, len(loader)), loader)
            for va in (*range(self.code, fx.SD_END, 4096), fx.SD_END-4):
                self.assertEqual(uc.mem_read(va, 4), fx.words(fx.PAGE_MARKER))
            native_map(uc)
            mount(uc, self.module, kernel=self.kernel)
            self.assertEqual(uc.mem_read(fx.STATUS, 8), fx.words(1, fx.CORE_READY))
        if self.bundled:
            self.assertEqual(mount(uc, None), [])
            self.assertEqual(uc.mem_read(fx.STATUS, 8), fx.words(1, fx.CORE_READY))


if __name__ == "__main__":
    unittest.main()
