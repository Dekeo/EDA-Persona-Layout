@ STM32F030F4P6 / Cortex-M0. Reset clock: HSI 8 MHz. No interrupts enabled.
.syntax unified
.cpu cortex-m0
.thumb

.section .isr_vector,"a",%progbits
.word _estack
.word Reset_Handler
.rept 46
.word Default_Handler
.endr

.section .text.Reset_Handler,"ax",%progbits
.global Reset_Handler
.thumb_func
Reset_Handler:
    ldr r0, =_sidata
    ldr r1, =_sdata
    ldr r2, =_edata
1:  cmp r1, r2
    bhs 2f
    ldmia r0!, {r3}
    stmia r1!, {r3}
    b 1b
2:  ldr r1, =_sbss
    ldr r2, =_ebss
    movs r3, #0
3:  cmp r1, r2
    bhs 4f
    stmia r1!, {r3}
    b 3b
4:  bl board_init
    bl app_main
.thumb_func
Default_Handler:
    b .
