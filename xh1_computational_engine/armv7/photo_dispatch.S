/* X-H1 Ver. 2.15. The external kernel requires the matching trusted loader.
 * Code and its literal pool together must fit the 416-byte text tail. */
.syntax unified
.section .text,"ax"
.global get_item, set_item, jpeg_gate
#ifndef BUNDLED_FX
.global sd_open
#endif
.thumb
.thumb_func
get_item:
    /* Publish only in Stage B1, once the full seg1 text is present. */
    mov r1, r0
    movs r0, #0
#ifdef FILM_FX
/* The low three bits select a packed nibble pair: maximum value, shift.
 * Share the four-byte journal and retain the old tag for legacy settings. */
    cbnz r2, 1f
    mov r4, r1
    bl read_settings
    mov r1, r4
    bl field
    lsrs r0, r1
    ands r0, r2
1:  pop {r3,r4,fp,pc}
bad:
    movs r0, #0
    movs r3, #1
    pop {pc}
.thumb_func
field:
    and r1, r1, #7
    adr r2, fields
    ldrb r3, [r2,r1]
    and r1, r3, #15
    lsrs r3, #4
    movs r2, #3
    cmp r3, #4
    it eq
    moveq r2, #7
    bx lr
.balign 4
fields:
    .byte 0x30,0x28,0x34,0x4d,0,0x26,0x22,0x4a
.thumb_func
tag:
    movw r2, #0xfccc
    tst r2, r0
    movw r2, #0x5846
    it ne
    addne r2, #1
    bx lr
.thumb_func
read_settings:
    push {lr}
    ldr r1, =PERSIST_ADDR
    ldr r1, [r1]
    uxth r0, r1
    bl tag
    eor r3, r0, r1, lsr #16
    subs r3, r2
    bne bad
    and r2, r0, r0, lsr #1
    movw r3, #0x144
    ands r3, r2
    bne bad
    ubfx r2, r0, #10, #3
    cmp r2, #4
    bhi bad
    cmp r0, #0xa000
    bhs bad
    pop {pc}
.thumb_func
set_item:
    cbnz r5, done
    cmp r7, #1
    it eq
    moveq r4, #0
    mov r5, r0
    bl read_settings
    cbz r3, merge
    /* Allow menu writes to recover from stale/corrupt bytes in the dedicated
     * journal slot. Readback still fails closed to zero on invalid tags. */
    movs r0, #0
merge:
    mov r1, r5
    bl field
    cmp r4, r3
    bhi done
    lsls r2, r1
    lsls r4, r1
    ands r2, r0
    eors r4, r2
    beq done
    eors r0, r4
    mov r3, r0
    bl tag
#else
    cbnz r2, 1f
    mov r4, r1
    bl read_settings
    lsls r1, r4, #31
    it mi
    lsrmi r0, r0, #8
    lsls r1, r4, #30
    it mi
    lsrmi r0, r0, #4
    and r0, r0, #3
1:  pop {r3,r4,fp,pc}

/* r0 = validated packed value, r1 = original journal word, r3 = invalid.
 * Bits 1:0 mist, 5:4 halation, 9:8 stamp. Legacy records have bits 5:4 clear. */
.thumb_func
read_settings:
    ldr r1, =PERSIST_ADDR
    ldr r1, [r1]
    uxth r0, r1
    eor r2, r0, r1, lsr #16
    movw r3, #0x5846
    subs r3, r2, r3
    uxtb r2, r0
    and r2, r2, #0xcc
    orrs r3, r2
    cmp r0, #0x300
    it hs
    movhs r3, #1
    cbz r3, 1f
    movs r0, #0
1:  bx lr

/* Native journal function owns both the persistent record and its mirror. */
.thumb_func
set_item:
    cbnz r5, done
    cmp r7, #1
    it eq
    moveq r4, #0
    mov r5, r0
    movs r1, #3
    lsls r2, r0, #31
    it mi
    movmi r1, #2
    cmp r4, r1
    bhi done
    bl read_settings
    cbz r3, merge
    /* Allow menu writes to recover from stale/corrupt bytes in the dedicated
     * journal slot. Readback still fails closed to zero on invalid tags. */
    movs r0, #0
merge:
    mov r3, r0
    lsls r1, r5, #31
    bmi set_stamp
    lsls r1, r5, #30
    ite mi
    bfimi r3, r4, #4, #2
    bfipl r3, r4, #0, #2
    b write
set_stamp:
    bfi r3, r4, #8, #2
write:
    cmp r3, r0
    beq done
    movw r2, #0x5846
#endif
    eors r2, r3
    orr r3, r3, r2, lsl #16
    str r3, [sp, #12]
    add r0, sp, #12
    str r0, [sp]
    movs r1, #4
    str r1, [sp, #4]
    movw r2, #RECORD_OFFSET
    str r2, [sp, #8]
    mov r0, sp
    blx journal
    /* 0xc066ac + 0xe4 = 0xc06790 (notify change / return 1). */
    cbz r0, 1f
done:
    movs r0, #1
1:  ldr r3, =0xc066ac
    cbnz r0, 2f
    adds r3, #0xe4
2:  bx r3

.balign 4
.arm
jpeg_gate:
    push {r0-r12,lr}
    blx apply
    pop {r0-r12,lr}
    push {fp,lr}
    b jpeg_resume
.thumb
.thumb_func
apply:
#ifdef BUNDLED_FX
    push {r4-r6,lr}
#else
    push {r4,lr}
#endif
    mov r4, r0
    bl read_settings
#ifdef BUNDLED_FX
    cmp r0, #0
    beq skip
#else
    cbz r0, skip
#endif
    mov r1, r0
    mov r0, r4
#if defined(SD_KERNEL) || defined(BUNDLED_FX)
    ldr r2, =STATUS_ADDR
    ldr r3, [r2, #4]
    cmp r3, #CORE_READY
    bne skip
    dmb ish
    isb
#endif
#ifdef BUNDLED_FX
    /* The two-file build has no SD callback. Do not enter the photo
     * engine for previews or inspect its pages on settings reads. */
    /* Match the full 24-byte Frame span checked by photo_effects.c. */
    lsrs r2, r0, #24
    beq skip
    cmp r2, #0xef
    bhi skip
    lsls r2, r0, #30
    bne skip
    ldr r2, [r0, #12]
    cmp r2, #2000
    blo skip
    cmp r2, #6400
    bhi skip
    ldr r2, [r0, #16]
    cmp r2, #1000
    blo skip
    cmp r2, #4480
    bhi skip
    ldr r2, =0x10c000
    ldr r2, [r2]
    ldr r3, =0x8c001
    cmp r2, r3
    bne skip
    ldr r3, =0x34435
    ldr r4, [r2, #CORE_PAGE_OFF]
    cmp r4, r3
    bne skip
    ldr r4, [r2, #(CORE_PAGE_OFF+4)]
    cmp r4, r3
    bne skip
    /* Check the entire fixed payload before every real still in case the
     * preloaded tail wasn't retained. No file I/O or cache flush. */
    ldr r2, =PHOTO_CODE
    movw r3, #PHOTO_LEN
    ldr r4, =0x811c9dc5
    ldr r5, =0x01000193
1:  ldrb r6, [r2], #1
    eors r4, r6
    muls r4, r5, r4
    subs r3, #1
    bne 1b
    ldr r2, =PHOTO_SUM
    cmp r4, r2
    bne skip
    ldr r2, =PHOTO_CODE
#else
    ldr r2, =PHOTO_CODE
    ldr r3, [r2]
    ldr r4, =FIRST_WORD
    cmp r3, r4
    bne skip
#if LAST_OFFSET > 4095
    movw r3, #LAST_OFFSET
    ldr r3, [r2, r3]
#else
    ldr r3, [r2, #LAST_OFFSET]
#endif
    ldr r4, =LAST_WORD
    cmp r3, r4
    bne skip
#endif
    adds r2, #1
    blx r2
skip:
#ifdef BUNDLED_FX
    pop {r4-r6,pc}
#else
    pop {r4,pc}

/* First A: FFDB open after media discovery. Tail-call the original function
 * with its unmodified arguments, even on a missing, oversized or damaged file.
 * The initialized status word also confirms that the entry2 stage ran. */
.balign 4
.thumb_func
sd_open:
    push {r0,r1,r4-r6,lr}
    ldrb r2, [r0]
    cmp r2, #'A'
    bne stock_open
    ldr r4, =STATUS_ADDR
    ldr r2, [r4]
    cmp r2, #PENDING_WORD
    bne stock_open
    /* The checked instruction immediately before this call sets r1=0 (read). */
    str r1, [r4]
#ifdef SD_KERNEL
    str r1, [r4, #4]
    /* Fail closed if the stock first-level table or the existing large
     * page differs. No page permission or translation changes. */
    ldr r2, =0x10c000
    ldr r2, [r2]
    ldr r3, =0x8c001
    cmp r2, r3
    bne stock_open
#ifdef FILM_FX
    /* Check the bootstrap page here. The bootstrap checks each remaining
     * page before accessing it, including the kernel's end marker. */
    ldr r2, [r2, #BOOT_DESC_OFF]
    ldr r3, =0x34435
    cmp r2, r3
    bne stock_open
#else
    subs r2, #1
    adds r2, #0xc8
    ldr r3, =0x34435
    movs r5, #5
1:  ldmia r2!, {r6}
    cmp r6, r3
    bne stock_open
    subs r5, #1
    bne 1b
#endif
    ldr r2, =BOOT_LOADER
    ldr r3, [r2]
    ldr r6, =BOOT_FIRST
    cmp r3, r6
    bne stock_open
    ldr r3, [r2, #BOOT_LAST_OFF]
    ldr r6, =BOOT_END
    cmp r3, r6
    bne stock_open
    adds r2, #1
    blx r2
#else
    adr r0, filename
    blx open_file
    cbz r0, stock_open
    mov r5, r0
    /* Reuse the still unpublished table for the native file metadata. */
    ldr r6, =MODULE_ADDR
    mov r1, r6
    blx stat_file
    cbnz r0, close
    ldr r1, [r6, #0x40]
    cmp r1, #MODULE_LEN
    bne close
    mov r2, r6
    mov r0, r5
    blx read_file
    mov r6, r0
close:
    mov r0, r5
    movs r1, #0
    movs r2, #0
    blx close_file
    cbnz r0, stock_open
    cmp r6, #MODULE_LEN
    bne stock_open
    ldr r2, =MODULE_ADDR
    ldr r0, =0x811c9dc5
    ldr r1, =0x01000193
1:  ldrb r3, [r2], #1
    eors r0, r3
    muls r0, r1, r0
    subs r6, #1
    bne 1b
    ldr r3, =MODULE_SUM
    cmp r0, r3
    bne stock_open
    /* Only a verified pack hides the "not loaded" suffix. r6 reached zero. */
    ldr r1, =HALO_SUFFIX
    strh r6, [r1]
    dmb ish
    movs r0, #1
    str r0, [r4]
#endif
stock_open:
    pop {r0,r1,r4-r6,lr}
    ldr r3, =0xd36008
    bx r3
#ifndef SD_KERNEL
.balign 4
filename:
    .asciz "A:\\XH1FX.BIN"
#endif
#endif
.balign 4
.ltorg
