/* X-H1 2.15. Fits over Stage B's original copy and LZ loops only.
 * The existing header checks and cache synchronization stay in place.
 * r0 = stream, r1 = destination, r2 = output length with compression flag. */
.syntax unified
.section .text,"ax"
.arm
.global packet
packet:
    blx unpack
    add r0, r0, #3
    bic r0, r0, #3
    b next_packet
.thumb
.thumb_func
unpack:
    adds r3, r2, #0
    bmi compressed
    mov r5, r0
    adds r0, r2
    b copy
compressed:
    adds r0, #2
token:
    ldrb r3, [r0]
    adds r0, #1
    cbz r3, done
    cmp r3, #128
    bhs short_match
    cmp r3, #64
    bhs long_match
    cmp r3, #32
    bhs zero
    mov r5, r0
    adds r0, r3
    b copy
zero:
    subs r3, #31
    movs r4, #0
1:  strb r4, [r1]
    adds r1, #1
    subs r3, #1
    bne 1b
    b token
long_match:
    subs r3, #60
    cmp r3, #67
    bne 2f
    ldrb r3, [r0]
    adds r0, #1
    adds r3, #67
2:
    ldrb r5, [r0]
    ldrb r4, [r0, #1]
    adds r0, #2
    orr r5, r5, r4, lsl #8
    b match
short_match:
    subs r3, #128
    ldrb r5, [r0]
    adds r0, #1
    orr r3, r5, r3, lsl #8
    lsrs r5, r3, #4
    and r3, #15
    adds r3, #3
match:
    subs r5, r1, r5
copy:
    ldrb r4, [r5]
    adds r5, #1
    strb r4, [r1]
    adds r1, #1
    subs r3, #1
    bne copy
    cmp r2, #0
    bmi token
done:
    bx lr
