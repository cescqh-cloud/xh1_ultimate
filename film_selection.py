"""Optional compact Stage B and native I.Q. film visibility for X-H1 2.15."""
from __future__ import annotations

import struct
import subprocess
import tempfile
from pathlib import Path

import build_fastboot as fb
import patch_xh1_ultimate as ultimate
from patch_xh1_film_suite import wr_u32

ARM = Path(__file__).resolve().parent / "xh1_computational_engine/armv7"
DECODER = 0xe78f38
LOADER, MENU_CODE, TITLES, CORE = 0x31000, 0x31700, 0x31a00, 0x32000
MSG = 0x7813a0
LABELS = ("胶片显示设置", "开")
KEY, PARENT, TOGGLE = 0xef, 0x499, 0x49a
MANAGER, CHILDREN, CONVERSION = 0x78e600, 0x78f000, 0x10ecc40
MAIN, CUSTOM, FN = 0xf69b28, 0xf887c8, 0xf97638
Q = (0xf9d7f0, 0xf87798, 0xf51568, 0xf41748)
SOURCE_CHILDREN = (0xf99768, 0xf4ce00)
MOVIE = (0xf58e88, 0xf867e8, 0xf43430, 0xf67ae0, 0xf55ac0)
BRACKET = (0xf86c00, 0xf2ae80, 0xf67d18)
ROOTS = (MAIN, CUSTOM, FN, *Q[:2], *MOVIE, *BRACKET)
NATIVE_STATUS = 0x173b870
CALLERS = (0x157a27c, 0x157a6d8, 0x157a7a8, 0x157a84c, 0x1580230)
# Separate from the older favorites experiment, F-Log and the photo record.
OFFSET = 0xe64 + 3*32 + 16
RECORD = 0x13872cc + OFFSET
MAGIC = 0x314c4553
ACTIVE = 0x12f32e3
# Order on the 29-film flat selector. The setting uses native film IDs.
KEYS = (0,3,1,25,14,6,4,27,13,12,26,15,2,34,28,29,30,31,32,33,17,19,18,20,8,10,9,11,5)
IDS = (0,3,1,23,13,19,21,22,12,11,24,18,20,31,25,26,27,28,29,30,14,16,15,17,7,9,8,10,5)
MASK = sum(1 << i for i in IDS)
GROUPS = {7: (8,10,9,11), 16: (17,19,18,20)}


def words(*items):
    return struct.pack(f"<{len(items)}I", *items)


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def pack(src: bytes) -> bytes:
    """Minimize encoded length over literal, zero, near and far matches."""
    n = len(src)
    cost, choice = [0]*(n+1), [(0,0)]*n
    for i in range(n-1,-1,-1):
        best, size = min((1+j+cost[i+j],j) for j in range(1,min(n-i,31)+1))
        dist = 0
        if not src[i]:
            for j in range(1,min(n-i,32)+1):
                if src[i+j-1]:
                    break
                if 1+cost[i+j] < best:
                    best, size, dist = 1+cost[i+j], j, -1
        j = 3
        for window, limit in ((2047,18), (65535,322)):
            if window == 65535:
                j = max(4,j)
            while j <= min(limit,n-i):
                match = src.rfind(src[i:i+j],max(0,i-window),i+j-1)
                if match < 0:
                    break
                while j <= min(limit,n-i) and src[match+j-1] == src[i+j-1]:
                    price = cost[i+j] + (2 if window == 2047 else 3 if j < 67 else 4)
                    if price < best:
                        best, size, dist = price, j, i-match
                    j += 1
        cost[i], choice[i] = best, (size,dist)
    out = bytearray(b"\x80\x00")
    i = 0
    while i < n:
        size, dist = choice[i]
        if dist == -1:
            out.append(size+31)
        elif not dist:
            out.append(size)
            out.extend(src[i:i+size])
        elif size <= 18 and dist <= 2047:
            out.extend((128 | (dist>>4), ((dist&15)<<4) | (size-3)))
        else:
            out.append(min(size+60,127))
            if size >= 67:
                out.append(size-67)
            out.extend(struct.pack("<H", dist))
        i += size
    out.append(0)
    check(len(out) == cost[0]+3 and fb.lz_decompress(out,0) == (src,len(out)),
          "Compact stream failed round trip")
    return bytes(out)


def assemble(zig: Path, file: str, addr: int, symbols: dict[str,int],
             entries: tuple[str,...] = (), defines: dict[str,int] | None = None):
    assignments = "\n".join(f"{k} = {v:#x};" for k,v in symbols.items())
    exports = " ".join(f"LONG({k})" for k in entries)
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp)/"block.ld"
        script.write_text(f"""ENTRY(packet)
PHDRS {{ block PT_LOAD FLAGS(5); }}
{assignments}
SECTIONS {{
  . = {addr:#x};
  .text : {{ *(.text*) {exports} }} :block
  /DISCARD/ : {{ *(.ARM.exidx*) *(.ARM.extab*) *(.comment*) }}
}}
""", encoding="ascii")
        subprocess.run([str(zig.resolve()), "cc", "-target", "arm-freestanding-eabi",
                        "-mcpu=cortex_a9", "-mfloat-abi=soft", "-nostdlib",
                        "-Wl,-T,block.ld", "-Wl,-e,packet",
                        *(f"-D{k}={v:#x}" for k,v in (defines or {}).items()),
                        str(ARM/file), "-o", "block.elf"], cwd=tmp,check=True)
        elf = (Path(tmp)/"block.elf").read_bytes()
    ph = fb.rd32(elf,28)
    kind, off, va, _, size, mem, flags, _ = struct.unpack_from("<8I",elf,ph)
    check(kind == 1 and va == addr and size == mem and flags == 5, "Unexpected ARM section")
    data = elf[off:off+size]
    stop = size-len(entries)*4
    pointers = struct.unpack_from(f"<{len(entries)}I",data,stop)
    check(all(va <= p < va+stop and p%4 == 0 for p in pointers), "Invalid menu entry")
    return data[:stop], pointers


def rows(image, desc):
    table = fb.rd32(image,desc+20)
    for i in range(40):
        key, child = struct.unpack_from("<2I",image,table+8*i)
        if key == 0x7ffffffe:
            return
        yield key, child
    raise ValueError("Menu terminator missing")


def put(image, addr, data, limit):
    end = addr+len(data)
    check(end <= limit and not any(image[addr:end]), f"Menu space at {addr:#x}")
    image[addr:end] = data


def install_decoder(image: bytearray, zig: Path):
    """Replace only the copy loops in the v1.1.7 Stage B stub."""
    verifier, _ = assemble(zig, "compact_packets.S", DECODER, {"next_packet": 0xe78f28})
    current = fb.build_stage_b_stub(fb.STAGE_B_LZ_VA)[0]
    check(image[fb.STAGE_B_LZ_VA:fb.STAGE_B_LZ_VA+len(current)] == current
          and len(verifier) == 128, "Expected v1.1.7 Stage B")
    image[DECODER:DECODER+128] = verifier


def install(image: bytearray, zig: Path, first_label: int):
    """Install control descriptors and return extra Stage B blocks."""
    install_decoder(image, zig)
    symbols = dict(journal=0xd420fc, local_return=0xc066ac, native_status=NATIVE_STATUS)
    codes = dict(CHILD_BASE=CHILDREN, RECORD_ADDR=RECORD, RECORD_TAG=MAGIC,
                 JOURNAL_OFFSET=OFFSET, TOGGLE_ID=TOGGLE)
    code, pointers = assemble(zig, "film_visibility.S", MENU_CODE, symbols,
                              ("save","filter","film_ids","row_masks"), codes)
    setter, status, ids, masks = pointers
    check(MENU_CODE + len(code) <= TITLES and MASK == 0xffffffab, "Selector text size")
    check(tuple(k for k,_ in rows(image,Q[1])) == KEYS, "29-film selector order changed")
    native = dict(zip(KEYS,IDS))
    bits = [sum(1 << native[t] for t in GROUPS.get(i,(i,)) if t in native) for i in range(35)]
    code = bytearray(code)
    for addr, data in ((ids,bytes(IDS)),(masks,words(*bits))):
        put(code,addr-MENU_CODE,data,len(code))
    for site in CALLERS:
        wr_u32(image,site,fb.enc_b(site,status,link=True),fb.enc_b(site,NATIVE_STATUS,link=True),
               "film status")
    # All 13 top-level lists use the same UI keys, including the two
    # monochrome families. Keep the original shared menu tables intact.
    for root in ROOTS:
        leaves = []
        for k, c in rows(image,root):
            if c:
                check(k in GROUPS and tuple(x for x,_ in rows(image,c)) == GROUPS[k],
                      "Unknown monochrome group")
                leaves.extend(GROUPS[k])
            else:
                leaves.append(k)
        check(tuple(leaves) == KEYS, f"Unexpected film order at {root:#x}")
    names = {}
    for d in (MAIN,*SOURCE_CHILDREN):
        display = fb.rd32(image,d+24)
        for i,(key,child) in enumerate(rows(image,d)):
            if not child:
                names[key] = fb.rd32(image,display+48*i+8)
    check(set(names) == set(KEYS) and all(names.values()), "Film names incomplete")
    # One live setting, one conversion table, one choice display. Each child
    # supplies only its own descriptor, from which the native film is selected.
    choices = words(1,0,0,0,0x7ffffffe,0)
    title, show, hide = first_label, first_label+1, 0xfc8
    display = b"".join(words(0,msg,msg)+bytes(36) for msg in (show,hide))+b"\xff"*48
    kids = b"".join(words(0x42,TOGGLE,8,0,MANAGER,MANAGER+32,MANAGER+32+len(choices),0x396+i)
                     for i in range(29))
    entries = b"".join(words(i,CHILDREN+32*i) for i in range(29))+words(0x7ffffffe,0)
    labels = b"".join(words(title,0,names[k])+bytes(36) for k in KEYS)+b"\xff"*48
    header = words(0x42,PARENT,8,0,ultimate.IQ_MENU_NODE_VA,CHILDREN+len(kids),TITLES,0x395)
    put(image,MANAGER,header+choices+display,MANAGER+0x100)
    put(image,CHILDREN,kids+entries,0x78f4b0)
    check(TITLES+len(labels) <= CORE, "Title overflow")
    # Stage B1 always supplies the complete converter, even on warm restarts.
    conv = words(0,0x7ffffffe,0,1,1,0x7ffffffe,1,2,0xffff,0xffff,0xffff,0xffff)
    put(image,CONVERSION,conv,0x10ecf44)
    caps = image[0xf162a8:0xf162a8+24]+words(0x7ffffffe,0,0)
    put(image,MANAGER+0xd0,caps,MANAGER+0x100)
    put(image,0x78efd0,words(TOGGLE,MANAGER+0xd0,0,0),CHILDREN)
    for item in (PARENT,TOGGLE):
        check(fb.rd32(image,0x172c570+(item-9)*4)==0x1733884 and
              fb.rd32(image,0x1734ea8+(item-13)*4)==0x173a6e0, "Native selector dispatch")
    wr_u32(image,ultimate.SEG0_CONV_INDEX_VA+4*TOGGLE,CONVERSION,0,"selector conversion")
    wr_u32(image,ultimate.SEG0_NVRAM_READ_TBL+4*(TOGGLE-1),MENU_CODE,0xc10a80,"selector read")
    wr_u32(image,ultimate.SEG0_NVRAM_WRITE_TBL+4*(TOGGLE-1),setter,0xc06014,"selector write")
    for addr, data in ((MENU_CODE,code),(TITLES,labels)):
        check(image[addr:addr+len(data)] == b"\xff"*len(data), "Unexpected startup data")
        image[addr:addr+len(data)] = data
    return bytes(code), labels, conv
