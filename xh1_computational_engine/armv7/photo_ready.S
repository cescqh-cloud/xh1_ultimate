/* Run after the application's last native segment setup call. The loader
 * leaves the original settings pointers intact until this point. */
.syntax unified
.arm
.section .text,"ax"
.global packet
packet:
    push {r1, ip}
    ldr ip, =SCRATCH
    mov r0, #0
    str r0, [ip]
    str r0, [ip, #4]
    dmb ish
    ldr ip, =TABLE
    ldr r0, =READ_HANDLER
    ldr r1, =WRITE_HANDLER
    str r0, [ip]
    str r1, [ip, #4]
    dmb ish
    pop {r1, ip}
    mov r0, #0x100
    b resume
    .ltorg
