"""Unicorn regressions for the EB/PF 29-film imaging experiment. No camera I/O."""
import argparse
import hashlib
import json
import random
import struct
import verify_extra_films as vf
from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE
from unicorn.arm_const import (UC_ARM_REG_R0 as R0, UC_ARM_REG_R1 as R1, UC_ARM_REG_R2 as R2,
    UC_ARM_REG_R3 as R3, UC_ARM_REG_R5 as R5, UC_ARM_REG_PC as PC, UC_ARM_REG_LR as LR)
from pathlib import Path
from unicorn import UC_HOOK_MEM_WRITE
from verify_awb_focus import (NativeMachine, PHOTO_CONTEXT, RECORD, CALLERS, native_capture,
    device_gains, pack_gains, preview, WARM, INDOOR, DAYLIGHT, PRIORITIES)
from verify_shooting_standby import CameraProbe, UI_MODE, KEYS, RENDER_SCREEN, AUTO_OFF_START, STANDBY_EVENT

STATE=0x01D02F80
S1,S2=128,256
RAW=(302,440,752)
def word(x):
    return struct.pack('<I',x)

def strength(grb):
    g,r,b=grb
    if not min(grb):
        return 0
    return max(0,min(256,((256*b-269*r)*140*302)//(65536*g)))

def target(base,raw,ui):
    if ui not in PRIORITIES or strength(raw)==0:
        return base
    g,r,b=base
    dr,db=PRIORITIES[ui]
    def gain(v,k):
        return min(0x7fff,(v*(262144+k*strength(raw))+131072)//262144)
    return (g,gain(r,dr),gain(b,db))

def machine(image):
    m=NativeMachine(image)
    m.initialise_defaults()
    native_capture(m,0,WARM)
    m.uc.mem_write(PHOTO_CONTEXT,b'\x21')
    m.uc.mem_write(UI_MODE,b'\x03')
    m.uc.mem_write(KEYS,word(0))
    return m

def stable(image):
    m=machine(image)
    base=(302,430,710)
    result={}
    for ui in (0,12,13):
        assert m.set_wb(ui)==1
        outputs=[preview(m,CALLERS[i%2],tuple(int(n*k) for n in RAW),base)
                 for i,k in enumerate((1,.5,1.5,2,1))]
        result[ui]=outputs
        assert outputs==[target(base,RAW,ui)]*5,(ui,outputs)
    return result

def sequence(image):
    m=machine(image)
    write=m.uc.mem_write
    base=device_gains(m,0)
    recorded={}
    for ui in (0,12,13):
        assert m.set_wb(ui)==1
        out=[]
        for i,(mask,raw,ref) in enumerate(((0,INDOOR,INDOOR),(S1,WARM,INDOOR),
                (S1|S2,WARM,INDOOR),(S2,WARM,INDOOR),(S1,(0,0,0),INDOOR),
                (0,INDOOR,INDOOR),(0,DAYLIGHT,DAYLIGHT),(S1,WARM,DAYLIGHT),(0,WARM,WARM))):
            write(KEYS,word(mask))
            write(RECORD+0x296C,pack_gains(raw))
            before=bytes(m.uc.mem_read(RECORD,0x4000))
            live=preview(m,CALLERS[i%2],raw,base)
            still=device_gains(m,0)
            assert bytes(m.uc.mem_read(RECORD,0x4000))==before
            assert live==still==target(base,ref,ui),(ui,i,live,still,target(base,ref,ui))
            out.append(live)
        recorded[ui]=out
    return recorded

def transitions(image):
    m=machine(image)
    w=m.uc.mem_write
    base=(302,430,710)
    def read():
        return bytes(m.uc.mem_read(STATE,4))
    def live(ui,mask,raw,ref,values=base):
        assert m.set_wb(ui)==1
        w(KEYS,word(mask))
        assert preview(m,CALLERS[1],raw,values)==target(values,ref,ui)
    writes=[]
    m.uc.hook_add(UC_HOOK_MEM_WRITE,lambda u,a,p,n,v,d:writes.append((p,n)),
                  begin=STATE-64,end=STATE+63)
    assert read()==word(0)
    live(12,S1,WARM,WARM)
    live(12,0,INDOOR,INDOOR)
    live(12,S1,WARM,INDOOR,(390,510,923))
    live(13,S1,WARM,WARM)
    live(0,S1,INDOOR,INDOOR)
    assert read()==word(0)
    live(12,0,INDOOR,INDOOR)
    w(PHOTO_CONTEXT,b'\x22')
    live(12,S1,WARM,WARM)
    w(UI_MODE,b'\x04')
    live(12,S1,DAYLIGHT,DAYLIGHT)
    assert read()==word(0)
    w(UI_MODE,b'\x03')
    for ctx,mode in ((0x1d,0),(0x2c,0),(0x21,7)):
        w(PHOTO_CONTEXT,b'\x21')
        w(PHOTO_CONTEXT+0x56,b'\0')
        live(12,0,INDOOR,INDOOR)
        w(PHOTO_CONTEXT,bytes([ctx]))
        w(PHOTO_CONTEXT+0x56,bytes([mode]))
        w(KEYS,word(S1))
        assert preview(m,CALLERS[0],WARM,base)==base
        assert read()==word(0)
    assert writes and set(writes)=={(STATE,4)}
    return dict(writes=len(writes))

def numeric(image):
    m=machine(image)
    rng=random.Random(302)
    cases=[(0,380,877),(302,0,877),(302,380,0),(1,1,65535),(65535,1,65535),
           (302,256,269),(302,256,270),(302,256,271),RAW,WARM,DAYLIGHT,INDOOR]
    cases += [(rng.randint(1,65535),rng.randint(1,65535),rng.randint(1,65535)) for _ in range(180)]
    total=0
    for ui in (12,13,0):
        assert m.set_wb(ui)==1
        for i,raw in enumerate(cases):
            base=(302,32766,32767) if i%3==0 else (302,441,715)
            actual=preview(m,CALLERS[i%2],raw,base)
            assert actual==target(base,raw,ui),(raw,ui,actual,target(base,raw,ui))
            total+=1
    return total

def release(image):
    c=CameraProbe(image)
    test=0xa5000034
    for keys in (S1,S1|S2,S2,0):
        c.put(STATE,test)
        c.put(KEYS,keys)
        c.event(7 if keys else 0x407)
        assert c.get(STATE)==(test if keys else 0)
    c.put(STATE,test)
    c.run(AUTO_OFF_START)
    expiry=c.calls[-1][4]
    c.run(expiry)
    c.event(STANDBY_EVENT,loop=True)
    assert c.get(RENDER_SCREEN,2)==0x41aa and c.get(STATE)==0
    return True

def film_reader(image):
    """Run the actual film dispatch and both curve paths with a stub stock generator."""
    u,b=vf.ultimate,vf.base
    c=vf.CONTEXT
    bw_slot = 7 if len(film_ids(image)) == 24 else 11
    cpu=Uc(UC_ARCH_ARM,UC_MODE_ARM)
    cpu.mem_map(0x1000,((len(image)+4095)&~4095)-4096)
    cpu.mem_write(0x1000,image[0x1000:])
    cpu.mem_map(vf.RAM,0x10000)
    def stock(arm,addr,size,data):
        arm.mem_write(arm.reg_read(R1),struct.pack('<28H',*([4096]*28)))
        arm.mem_write(arm.reg_read(R2),struct.pack('<H',0))
        arm.mem_write(arm.reg_read(R3),struct.pack('<H',0x3fff))
        arm.reg_write(PC,arm.reg_read(LR))
    cpu.hook_add(UC_HOOK_CODE,stock,begin=b.XH1_BUILD_CURVE_1CH_VA,end=b.XH1_BUILD_CURVE_1CH_VA)
    def read(ui,ce,fx):
        cpu.mem_write(c,bytes(512))
        cpu.mem_write(c+0x51,bytes([1]))
        cpu.mem_write(u.NVRAM_MAIN_BASE+u.CCE_MAIN_OFF,bytes([ce,fx]))
        mode=vf.convert(cpu,0x264,ui,0,3)
        vf.run(cpu,b.XH1_MODE_JUMP_VA,regs={R0:c+b.CTX_PRESET_OFF,R1:mode})
        if ui==32:
            assert mode==29 and cpu.mem_read(c+b.CTX_CUSTOM_SLOT_OFF,1)[0]==bw_slot
        cpu.mem_write(vf.FRAME-0x6c,struct.pack("<9q",1024,0,0,0,1024,0,0,0,1024))
        vf.run(cpu,b.XH1_MATRIX_HOOK_VA,stop=b.XH1_MATRIX_HOOK_VA+4,regs={R5:c})
        m=struct.unpack('<9q',cpu.mem_read(vf.FRAME-0x6c,72))
        vf.run(cpu,0x01754c24,stop=0x01754c28,regs={R0:c,R1:vf.CURVES,R2:vf.CURVES+168,R3:vf.CURVES+170})
        live=bytes(cpu.mem_read(vf.CURVES,168))
        cpu.mem_write(vf.PARAMS,bytes(256))
        vf.run(cpu,b.XH1_STILL_CURVE_COPY_VA,regs={R0:c,R1:vf.PARAMS})
        still=b''.join(cpu.mem_read(vf.PARAMS+k,56) for k in (0x4a,0x86,0xc2))
        assert live==still
        return m,live
    return cpu, read


def film_ids(image):
    table = struct.unpack_from("<I", image, 0xF87798 + 0x14)[0]
    ids = []
    for i in range(30):
        ui = struct.unpack_from("<I", image, table + 8 * i)[0]
        if ui == 0x7ffffffe:
            break
        ids.append(ui)
    assert len(set(ids)) == len(ids) in (24, 29) and 32 in ids
    return ids


def compare_films(before, after):
    """Compare 29 x 3 x 3 matrix and live/still curve pairs, independent of WB."""
    ids = film_ids(after)
    if len(ids) == 24:
        assert ids == [ui for ui in film_ids(before) if ui not in (28, 29, 30, 31, 34)]
    else:
        assert ids == film_ids(before)
    old_cpu, old = film_reader(before)
    new_cpu, new = film_reader(after)
    changed = []
    for ui in ids:
        for cce in range(3):
            for blue in range(3):
                m0, v0 = old(ui, cce, blue)
                m1, v1 = new(ui, cce, blue)
                if len(ids) == 24:
                    assert m0 == m1, (ui, cce, blue)
                    if ui in (2, 32):
                        p = struct.unpack("<84H", v0)
                        q = struct.unpack("<84H", v1)
                        step = [b - a for a, b in zip(p, q)]
                        assert step[:28] == step[28:56] == step[56:]
                        assert not step[0] and not any(step[13:28])
                        assert min(step) == 0 and 0 < max(step) <= (205 if ui == 2 else 164)
                        assert all(list(q[i:i+28]) == sorted(q[i:i+28]) for i in (0, 28, 56))
                if (m0, v0) != (m1, v1):
                    changed.append([ui, cce, blue])
    if len(ids) == 24:
        assert sorted(changed) == [[ui, c, b] for ui in (2, 32) for c in range(3) for b in range(3)], changed
        print("[PASS] 216 combinations, 198 unchanged, 18 shadow curve changes for BW and EB only")
        return {"combinations": 216, "changed": changed}
    expected = [[32, c, b] for c in range(3) for b in range(3) if c or b]
    assert changed == expected, changed
    print("[PASS] 261 film/effect combinations, 253 unchanged, 8 RICOH B&W changes")
    return {"combinations": 261, "changed": changed}


def monochrome(image):
    """Test both image pipelines, plus a nonzero B-only curve as a negative control."""
    u = vf.ultimate
    cpu, read = film_reader(image)
    checked={}
    for ce in range(3):
        for fx in range(3):
            m,v=read(32,ce,fx)
            assert m==(308,600,116)*3,(ce,fx,m)
            assert v[:56]==v[56:112]==v[112:]
            if fx==0:
                checked[ce]=v
            assert checked[ce]==v
    assert len(set(checked.values()))==3, 'CCE must still adjust luminance'
    controls={ui:read(ui,2,2) for ui in (2,27,33,34) if ui in film_ids(image)}
    # Stock FX Blue currently supplies an all-zero curve. Mutate it in
    # a disposable emulator only. A missing BW curve guard must fail.
    cpu.mem_write(u.SEG1_RO_CAVE_START+80+112+56+28,struct.pack('<h',100))
    assert read(32,2,2)[1]==checked[2]
    for ui,(_,v) in controls.items():
        after=read(ui,2,2)[1]
        assert v[:112]==after[:112] and v[112:]!=after[112:]
    return dict(combinations=9,tones=len(checked),nonzero_blue_control=True)

def verify(image):
    if not __debug__:
        raise RuntimeError("Assertions required. Do not run with -O.")
    if len(image) != 51232768:
        raise ValueError("Expected the full X-H1 2.15 image, not the fastboot loader.")
    result=dict(sha256=hashlib.sha256(image).hexdigest())
    errors=[]
    for test in (monochrome,stable,sequence,transitions,numeric,release):
        try:
            result[test.__name__]=test(image)
        except Exception as ex:
            print('[FAIL]',test.__name__,repr(ex))
            errors.append(test.__name__)
        else:
            print('[PASS]',test.__name__)
    if errors:raise AssertionError(errors)
    return result

if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('image',type=Path)
    p.add_argument('--json',type=Path)
    p.add_argument('--baseline', type=Path, help="29-film imaging control for 24, or original 29-film control for 29")
    args=p.parse_args()
    image=args.image.read_bytes()
    out=verify(image)
    if args.baseline:
        out["film_comparison"] = compare_films(args.baseline.read_bytes(), image)
    if args.json:
        args.json.write_text(json.dumps(out,indent=2)+'\n',encoding='utf-8')
