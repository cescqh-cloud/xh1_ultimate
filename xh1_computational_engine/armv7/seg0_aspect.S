/* X-H1 2.15 v1.1.8 seg0 画幅与美颜跳板（0x00E78D04..0x00E78E64，预算 352 B）
 * - seg2 固定跳表: +0x04 crop_65, +0x08 crop_43, +0x0C map_h65, +0x10 map_w43, +0x14 beauty_get, +0x18 beauty_set
 * - 全部共用单个 pool_magic 文字池，零跨段重定位依赖
 * - 绝不触碰 0x00D52CD0（AF 坐标系）
 */
.syntax unified
.arm
.section .text,"ax"
.global packet, crop_32, crop_169, h_hook, d4f44c_hook, w_hook, beauty_get_tramp, beauty_set_tramp

packet:
/* 返回 Z=1 表示拍照模式且 xpan ∈ {2, 3} 且 seg2 魔数校验通过；ip = xpan。 */
check_ready:
    ldr ip, pool_xpan
    ldrb ip, [ip]
    cmp ip, #2
    cmpne ip, #3
    bxne lr
    push {r0, r1, lr}
    ldr r0, pool_mode
    ldrb r0, [r0]
    sub r0, r0, #0x21
    cmp r0, #3
    blls check_magic
    pop {r0, r1, pc}

/* 校验 seg2 魔数 'ASP8'；破坏 r0/r1，保留 r2-r12 (含 ip=xpan)；Z=1 时通过。 */
check_magic:
    ldr r0, pool_magic
    ldr r1, [r0]
    ldr r0, pool_asp8
    cmp r1, r0
    bx lr

crop_32:
    mov r2, #2
    b 1f
crop_169:
    mov r2, #9
1:  mov r4, lr
    bl check_ready
    mov lr, r4
    beq 2f
    cmp r2, #2
    moveq ip, #3
    movne ip, #16
    b crop_stock
2:  ldr r4, pool_magic
    cmp ip, #3
    addeq pc, r4, #0x08
    addne pc, r4, #0x04

h_hook:
    ldr r0, [r3, r0, lsl #2]
    cmp r2, #2
    bhi 1f
    push {r1, lr}
    bl call_h65
    pop {r1, lr}
1:  b h_ret

d4f44c_hook:
    cmp r2, r3
    beq 1f
    push {r0, lr}
    mov r0, r3
    bl call_h65
    mov r3, r0
    pop {r0, lr}
1:  strh r3, [r4, #4]
    b d4f44c_ret

call_h65:
    push {lr}
    bl check_ready
    cmpeq ip, #2
    popeq {lr}
    ldreq ip, pool_magic
    addeq pc, ip, #0x0c
    pop {pc}

w_hook:
    movw r3, #0xfb24
    movt r3, #0x010a
    add r0, r0, r0, lsl #2
    add r0, r0, r2
    ldr r0, [r3, r0, lsl #2]
    cmp r2, #1
    bhi 1f
    push {r1, lr}
    bl check_ready
    cmpeq ip, #3
    ldreq ip, pool_magic
    addeq ip, ip, #0x10
    blxeq ip
    pop {r1, lr}
1:  b w_ret

/* 美颜 getter 跳板 (SEG0_NVRAM_READ_TBL[0x494-1]，入口已 push {r3,r4,fp,lr}) */
beauty_get_tramp:
    bl check_magic
    ldreq ip, pool_magic
    addeq pc, ip, #0x14
    mov r0, #0
    pop {r3, r4, fp, pc}

/* 美颜 setter 跳板 (SEG0_NVRAM_WRITE_TBL[0x494-1]，保留 r0/r4/r5/r7) */
beauty_set_tramp:
    push {r0, r1, lr}
    bl check_magic
    pop {r0, r1, lr}
    ldreq ip, pool_magic
    addeq pc, ip, #0x18
    ldrne pc, pool_ret0

pool_xpan:  .word 0x012f3f73
pool_mode:  .word 0x01300ba8
pool_magic: .word seg2_magic_addr
pool_asp8:  .word 0x41535038
pool_ret0:  .word 0x00c066ac
