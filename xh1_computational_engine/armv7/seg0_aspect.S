/* X-H1 2.15 v1.1.8 seg0 画幅裁剪与宽高表跳板（0x00E78D04..0x00E78E64，预算 352 B）
 * - 经 check_mode (+0xF23 ∈ {2,3} 且拍照模式 0x21..0x24) 与 seg2 入口魔数 'ASP8' 双重校验后跳 seg2 (0x02D63100+)
 * - 65:24 高度表 (map_h65) 内联保留在 seg0，seg2 未载入时全部钩子 100% 透传原厂
 * - 绝不触碰 0x00D52CD0（AF 坐标系）
 */
.syntax unified
.arm
.section .text,"ax"
.global packet, crop_32, crop_169, h_hook, d4f44c_hook, w_hook

packet:
/* 返回 Z=1 表示拍照模式且 xpan ∈ {2, 3} 且 seg2 魔数校验通过；ip = xpan。 */
check_ready:
    ldr ip, =0x012f3f73
    ldrb ip, [ip]
    cmp ip, #2
    cmpne ip, #3
    bxne lr
    push {r0, r1}
    ldr r0, =0x01300ba8
    ldrb r0, [r0]
    sub r0, r0, #0x21
    cmp r0, #3
    bhi 9f
    ldr r0, =seg2_magic_addr
    ldr r0, [r0]
    ldr r1, =0x41535038
    cmp r0, r1
9:  pop {r0, r1}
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
2:  cmp ip, #3
    ldreq pc, =seg2_crop43
    ldrne pc, =seg2_crop65

h_hook:
    ldr r0, [r3, r0, lsl #2]
    cmp r2, #2
    bhi 1f
    push {r1, lr}
    bl check_ready
    bne 2f
    cmp ip, #2
    bne 2f
    ldr ip, =seg2_map_h65
    blx ip
2:  pop {r1, lr}
1:  b h_ret

d4f44c_hook:
    cmp r2, r3
    beq 1f
    push {r0, lr}
    bl check_ready
    bne 2f
    cmp ip, #2
    bne 2f
    mov r0, r3
    ldr ip, =seg2_map_h65
    blx ip
    mov r3, r0
2:  pop {r0, lr}
1:  strh r3, [r4, #4]
    b d4f44c_ret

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
    bne 2f
    cmp ip, #3
    bne 2f
    ldr ip, =seg2_map_w43
    blx ip
2:  pop {r1, lr}
1:  b w_ret
.ltorg
