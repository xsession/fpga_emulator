.syntax unified
.cpu cortex-m3
.thumb

.section .vectors,"a",%progbits
.balign 128
.word _stack_top
.word Reset_Handler
.rept 14
    .word Default_Handler
.endr
.rept 6
    .word Default_Handler
.endr
.word FPGA_IRQHandler

.section .text.Reset_Handler,"ax",%progbits
.global Reset_Handler
.thumb_func
Reset_Handler:
    ldr r0, =_data_load
    ldr r1, =_data_start
    ldr r2, =_data_end
1:
    cmp r1, r2
    bhs 2f
    ldr r3, [r0], #4
    str r3, [r1], #4
    b 1b
2:
    ldr r1, =_bss_start
    ldr r2, =_bss_end
    movs r3, #0
3:
    cmp r1, r2
    bhs 4f
    str r3, [r1], #4
    b 3b
4:
    bl main

.thumb_func
Default_Handler:
    b Default_Handler
