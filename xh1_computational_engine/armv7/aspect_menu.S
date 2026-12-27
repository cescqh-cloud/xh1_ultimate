/* X-H1 2.15 v1.1.8 统一画幅扩展（seg2 空洞 0x02D63100）
 * - d1_size: 接管 0x172C570[(0x240-9)*4]，拍照模式下 0..14 直接映射 L/M/S × (3:2/16:9/1:1/4:3/65:24)
 * - d2_size: 接管 0x1734EA8[(0x240-13)*4]，拍照模式下回读 0..14
 * - osd_aspect: 接管 0x01B21BB4，+0xF23==1/2 走原 65:24 上下黑边，+0xF23==3 绘制 4:3 左右黑边与细框
 * 录像模式 (0x2C) 与 0x00D52CD0 (AF 坐标系) 100% 透传原厂。
 */
.syntax unified
.arm
.section .text,"ax"
.global packet, magic, d1_size, d2_size, status_240, osd_aspect, crop_65, crop_43, map_h65, map_w43

packet:
magic:
    .word 0x41535038        /* 'ASP8' - seg0 跨段校验魔数 */

/* D1: 入口时 r4=0x240, r5=ui_val (0..14)。必须保留 r4, r6, r7, r8, sb, sl, fp, lr。 */
d1_size:
    push {r0-r3, ip, lr}
    movw r3, #0x0ba8
    movt r3, #0x0130
    ldrb r3, [r3]
    cmp r3, #0x2c
    beq d1_stock
    cmp r5, #14
    bhi d1_stock
    /* 计算 size = r5 / 5 (0..2), slot = r5 % 5 (0..4) */
    mov r0, #0
    mov r1, r5
1:  cmp r1, #5
    subhs r1, r1, #5
    addhs r0, r0, #1
    bhs 1b
    /* slot: 0=3:2, 1=16:9, 2=1:1, 3=4:3, 4=65:24 */
    cmp r1, #3
    bhs 1f
    /* 原厂画幅：若屏幕设置已设为「仅遮幅参考框」(xpan==1) 则保留，仅清除 2/3 直出标志 */
    movw r3, #0x3f73
    movt r3, #0x012f
    ldrb r2, [r3]
    cmp r2, #1
    movne r2, #0
    add r1, r1, #1          /* aspect = 1/2/3 */
    b 2f
1:  moveq r2, #3            /* xpan = 3: 4:3 直出 */
    movhi r2, #2            /* xpan = 2: 65:24 直出 */
    mov r1, #1              /* 底层安全承载 aspect = 3:2 */
2:  /* 保存原厂目标索引 (size*4 + aspect)，再通过 SET_SETTING(0x4b, xpan, 0) 正式写入 */
    add r5, r1, r0, lsl #2
    mov r0, #0x4b
    mov r1, r2
    mov r2, #0
    mov r3, #0
    ldr ip, =set_setting
    blx ip
d1_stock:
    pop {r0-r3, ip, lr}
    ldr ip, =stock_d1_240
    bx ip

/* status_240: 接管 0x0173d1a8 (0x0173c8c8[(0x240-8)*4])
 * 入口: r5 = r8 = val (0..14 或父行哨兵 0x10), r6 = 0x240, r7 = conv(0x240, val), r4 = 0
 * 转换至原厂 size*4 + aspect 与 size=0..2 后回跳 stock_status_240_sub (0x01743b40)
 */
status_240:
    cmp r5, #0x10
    moveq r5, #0x0c
    moveq r8, #0x0c
    ldreq ip, =stock_status_240
    bxeq ip
    cmp r5, #14
    ldrhi ip, =stock_status_240
    bxhi ip
    mov r0, #0
    mov r1, r5
4:  cmp r1, #5
    subhs r1, r1, #5
    addhs r0, r0, #1
    bhs 4b
    /* 录像模式 (0x2C) 下隐藏新增 4:3 (slot=3) 与 65:24 (slot=4) */
    cmp r1, #3
    blo 5f
    movw r3, #0x0ba8
    movt r3, #0x0130
    ldrb r3, [r3]
    cmp r3, #0x2c
    moveq r4, #3
    ldreq ip, =status_240_hide
    bxeq ip
5:  cmp r1, #3
    addlo r1, r1, #1
    movhs r1, #1
    add r5, r1, r0, lsl #2
    mov r8, r5
    mov r7, r0
    ldr ip, =stock_status_240_sub
    bx ip

/* D2: 回读当前图像尺寸 0..14。出口写 [fp, #-0x28] 并跳 0x173A71C。 */
d2_size:
    movw r3, #0x0ba8
    movt r3, #0x0130
    ldrb r0, [r3]
    cmp r0, #0x2c
    beq d2_stock
    ldrb r1, [r3, #0x61]    /* size: 0=L, 1=M, 2=S */
    cmp r1, #2
    bhi d2_stock
    movw r2, #0x3f73
    movt r2, #0x012f
    ldrb r2, [r2]           /* xpan: 0/1=原厂, 2=65:24, 3=4:3 */
    cmp r2, #3
    moveq r0, #3
    beq 2f
    cmp r2, #2
    moveq r0, #4
    beq 2f
    ldrb r0, [r3, #0x66]    /* aspect: 1=3:2, 2=16:9, 3=1:1 */
    sub r0, r0, #1
    cmp r0, #2
    bhi d2_stock
2:  add r1, r1, r1, lsl #2  /* size * 5 */
    add r0, r0, r1
    str r0, [fp, #-0x28]
    ldr ip, =d2_exit
    bx ip
d2_stock:
    ldr ip, =stock_d2_240
    bx ip

/* OSD 遮幅挂钩: 从 0x01B21BB4 跳来，r3 已是 *(u8*)0x012F3F73。 */
osd_aspect:
    cmp r3, #1
    cmpne r3, #2
    beq osd_6524
    cmp r3, #3
    bne osd_done
    /* 4:3 左右黑边与细白内框线 */
    movw r3, #0x8054
    movt r3, #0x0259
    ldrb r3, [r3, #0x62]
    cmp r3, #0
    bne osd_done
    movw r3, #0x170c
    movt r3, #0x012f
    ldr r3, [r3]
    cmp r3, #0
    beq osd_done
    ldrb ip, [r3]
    sub ip, ip, #0x21
    cmp ip, #3
    bhi osd_done
    mov r0, #5
    ldr ip, =osd_get_x
    blx ip
    mov r7, r0
    mov r0, #5
    ldr ip, =osd_get_y
    blx ip
    mov r8, r0
    mov r0, #5
    ldr ip, =osd_get_w
    blx ip
    mov sb, r0
    mov r0, #5
    ldr ip, =osd_get_h
    blx ip
    mov sl, r0
    cmp sb, #0x40
    blo osd_done
    cmp sl, #0x20
    blo osd_done
    /* target_w = ((h * 4 / 3) & ~1) */
    lsl r0, sl, #2
    mov r1, #3
    udiv r0, r0, r1
    bic r0, r0, #1
    add r1, r0, #4
    cmp sb, r1
    bls osd_done
    sub r4, sb, r0
    lsr r4, r4, #1          /* bar_w = (w - target_w) >> 1 */
    /* 复制原厂 OSD 矩形模板 (0x02B21B14, 21 words) */
    sub sp, sp, #0x58
    mov r0, sp
    movw r1, #0x1b14
    movt r1, #0x02b2
    mov r2, #0x15
3:  ldr r3, [r1], #4
    str r3, [r0], #4
    subs r2, r2, #1
    bne 3b
    strh r7, [sp, #0x10]    /* x */
    strh r8, [sp, #0x12]    /* y */
    strh r6, [sp, #0x14]
    strh r5, [sp, #0x16]
    strh r4, [sp, #0x18]    /* w = bar_w */
    strh sl, [sp, #0x1a]    /* h = view_h */
    movw r3, #0
    movt r3, #0xff00       /* 半透明/实黑 */
    str r3, [sp, #4]
    mov r0, sp
    ldr ip, =osd_draw
    blx ip
    add r3, r7, sb
    sub r3, r3, r4
    strh r3, [sp, #0x10]    /* 右黑边 x = view_x + view_w - bar_w */
    strh r4, [sp, #0x18]
    mov r0, sp
    ldr ip, =osd_draw
    blx ip
    movw r3, #0xffff
    movt r3, #0xc0ff       /* 1px 细白框线 */
    str r3, [sp, #4]
    add r3, r7, r4
    strh r3, [sp, #0x10]
    mov r3, #1
    strh r3, [sp, #0x18]
    mov r0, sp
    ldr ip, =osd_draw
    blx ip
    add r3, r7, sb
    sub r3, r3, r4
    sub r3, r3, #1
    strh r3, [sp, #0x10]
    mov r0, sp
    ldr ip, =osd_draw
    blx ip
    add sp, sp, #0x58
osd_done:
    ldr ip, =osd_exit
    bx ip
osd_6524:
    ldr ip, =osd_legacy_6524
    bx ip

/* 65:24 垂直裁剪 (r0=src_w, r1=src_h, r3=out_rect)，16px 对齐 */
crop_65:
    cmp r3, #0
    ldreq pc, =crop_ret
    orr r4, r0, r1
    lsrs r4, r4, #16
    movne r0, #0
    movne r1, #0
    ldrne pc, =crop_full
    cmp r0, #12
    cmphs r1, #4
    ldrlo pc, =crop_full
    mov r2, #24
    mov ip, #65
    mul r4, r1, ip
    mls r4, r0, r2, r4
    cmp r4, #0
    ldrle pc, =crop_stock
    str r0, [r3]
    mul r2, r0, r2
    udiv ip, r2, ip
    cmp r0, #2000
    addhs ip, ip, #8
    bichs ip, ip, #15
    biclo ip, ip, #3
    cmp ip, r1
    subhi ip, ip, #16
    str ip, [r3, #4]
    rsb r1, ip, r1
    lsr r4, r1, #1
    str r4, [r3, #8]
    rsb r1, r4, r1
    str r1, [r3, #12]
    mov r2, #0
    ldr pc, =crop_zero_x

/* 4:3 水平裁剪 (r0=src_w, r1=src_h, r3=out_rect)，16px 对齐，偶像素偏移 */
crop_43:
    cmp r3, #0
    ldreq pc, =crop_ret
    orr r4, r0, r1
    lsrs r4, r4, #16
    movne r0, #0
    movne r1, #0
    ldrne pc, =crop_full
    cmp r0, #12
    cmphs r1, #4
    ldrlo pc, =crop_full
    mov r2, #3
    mov ip, #4
    mul r4, r1, ip
    mls r4, r0, r2, r4
    cmp r4, #0
    ldrge pc, =crop_stock
    mul ip, r1, ip
    udiv r2, ip, r2
    cmp r1, #1000
    addhs r2, r2, #8
    bichs r2, r2, #15
    biclo r2, r2, #3
    cmp r2, r0
    subhi r2, r2, #16
    str r2, [r3]
    str r1, [r3, #4]
    mov r1, #0
    str r1, [r3, #8]
    str r1, [r3, #12]
    rsb r0, r2, r0
    lsr r1, r0, #1
    str r1, [r3, #16]
    rsb r0, r1, r0
    str r0, [r3, #20]
    ldr pc, =crop_ret

/* r0: 3:2/16:9 height -> 65:24 16px 对齐高度 */
map_h65:
    cmp r0, #0xfa0
    cmpne r0, #0xd30
    movweq r0, #0x8a0       /* 2208 */
    bxeq lr
    cmp r0, #0xb10
    cmpne r0, #0x950
    movweq r0, #0x620       /* 1568 */
    bxeq lr
    cmp r0, #0x7d0
    movw ip, #0x698
    cmpne r0, ip
    movweq r0, #0x450       /* 1104 */
    bx lr

/* r0: 3:2 width -> 4:3 16px 对齐宽度 */
map_w43:
    movw ip, #0x1770        /* 6000 -> 5328 */
    cmp r0, ip
    movweq r0, #0x14d0
    bxeq lr
    movw ip, #0x1090        /* 4240 -> 3776 */
    cmp r0, ip
    movweq r0, #0x0ec0
    bxeq lr
    movw ip, #0x0bc0        /* 3008 -> 2672 */
    cmp r0, ip
    movweq r0, #0x0a70
    bx lr
.ltorg
