/* X-H1 2.15 local display preference. The same binary setting is shared
 * by the 29 child rows. Never perform I/O or dispatch an event in a getter. */
.syntax unified
.arm
.section .text,"ax"
.global packet, save, filter, film_ids, row_masks
packet:
    orrs ip, r1, r2
    bne show
    bl current_bit
    cmp r2, #0
    beq show
    bl read_mask
    tst r0, r2
    movne r0, #0
    moveq r0, #1
    pop {r3,r4,fp,pc}
show:
    mov r0, #1
    pop {r3,r4,fp,pc}

/* Reject all contexts except an aligned live row in the visibility page.
 * Do not follow the descriptor while B2 has not installed the menu. */
current_bit:
    ldr r1, =0x012d2ec4
    ldr r1, [r1]
    ldr r3, =CHILD_BASE
    sub r1, r1, r3
    mov r2, #0
    cmp r1, #(29*32)
    bxhs lr
    tst r1, #31
    bxne lr
    adr r3, film_ids
    lsr r1, r1, #5
    ldrb r3, [r3,r1]
    mov r2, #1
    lsl r2, r2, r3
    bx lr

/* r0 = hidden set, r1 = nonzero only for foreign or invalid storage.
 * Empty records start with all rows enabled. r2 survives the call. */
read_mask:
    ldr ip, =RECORD_ADDR
    ldm ip, {r0,r1,r3}
    ldr ip, =RECORD_TAG
    cmp r0, ip
    bne blank
    mvn ip, r1
    cmp ip, r3
    bne invalid
    tst r1, #0x54
    bne invalid
    cmn r1, #0x55
    beq invalid
    mov r0, r1
    mov r1, #0
    bx lr
blank:
    cmp r0, r1
    cmpeq r0, r3
    bne invalid
    adds ip, r0, #1
    cmp ip, #1
    movls r0, #0
    movls r1, #0
    bxls lr
invalid:
    mov r0, #0
    mov r1, #1
    bx lr

/* Use the same short return path as the seven photo controls. One native
 * backup write per change, no extra main settings commit or UI classifier. */
save:
    cmp r5, #0
    bne finish
    cmp r7, #1
    moveq r4, #1
    cmp r4, #1
    bhi finish
    bl current_bit
    cmp r2, #0
    beq finish
    bl read_mask
    cmp r1, #0
    bne finish
    cmp r4, #0
    orreq r3, r0, r2
    bicne r3, r0, r2
    cmp r3, r0
    beq finish
    cmn r3, #0x55
    beq finish
    sub sp, sp, #24
    add r0, sp, #12
    mov r1, #12
    movw r2, #JOURNAL_OFFSET
    stm sp, {r0-r2}
    ldr r1, =RECORD_TAG
    str r1, [sp,#12]
    str r3, [sp,#16]
    mvn r3, r3
    str r3, [sp,#20]
    mov r0, sp
    bl journal
    add sp, sp, #24
finish:
    b local_return

/* The five calls are in UI row enumeration only. Match the exact still,
 * movie and bracketing film settings. Keep active shots and saved recipes
 * unchanged even when their row is removed from every selection list. */
filter:
    movw ip, #TOGGLE_ID
    cmp r0, ip
    cmpeq r1, #0
    beq off_choice
    sub ip, r0, #0x264
    cmp ip, #5
    bls film
    sub ip, ip, #8
    cmp ip, #2
    bhi native_status
film:
    cmp r1, #34
    bhi native_status
    push {r4-r6,lr}
    mov r5, r1
    bl native_status
    mov r6, r0
    adr r4, row_masks
    ldr r4, [r4,r5,lsl #2]
    cmp r4, #0
    popeq {r4-r6,pc}
    bl read_mask
    bics r0, r4, r0
    moveq r0, #3
    movne r0, r6
    pop {r4-r6,pc}

/* Suppress Off for the last enabled film. Also keep the check in save,
 * in case a queued change was made with an obsolete set of choices. */
off_choice:
    push {r4,lr}
    bl native_status
    mov r4, r0
    bl current_bit
    bl read_mask
    orr r0, r0, r2
    cmn r0, #0x55
    moveq r0, #3
    movne r0, r4
    pop {r4,pc}

.ltorg
.balign 4
film_ids:
    .space 32
row_masks:
    .space 35*4
