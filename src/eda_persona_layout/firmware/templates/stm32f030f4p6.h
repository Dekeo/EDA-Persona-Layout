/* Minimal register subset. Reference: STM32CubeF0 v1.11.5, CMSIS Device F0
 * v2.3.7 (stm32f030x6.h, shared x4/x6 registers), ST RM0360 Rev 5.
 * No vendor headers or runtime required. Offsets in bytes. */
#pragma once
#include <stdint.h>
#include <stdbool.h>

#define REG32(base, offset) (*(volatile uint32_t *)((base) + (offset)))
#define RCC_BASE              0x40021000u
#define RCC_AHBENR            REG32(RCC_BASE, 0x14u)
#define RCC_APB1ENR           REG32(RCC_BASE, 0x1cu)
#define RCC_AHBENR_GPIOAEN    (1u << 17)
#define RCC_AHBENR_GPIOBEN    (1u << 18)
#define RCC_APB1ENR_I2C1EN    (1u << 21)

#define GPIOA                 0x48000000u
#define GPIOB                 0x48000400u
#define GPIO_MODER(p)         REG32(p, 0x00u)
#define GPIO_OTYPER(p)        REG32(p, 0x04u)
#define GPIO_PUPDR(p)         REG32(p, 0x0cu)
#define GPIO_BSRR(p)          REG32(p, 0x18u)
#define GPIO_AFR(p, bank)     REG32(p, 0x20u + 4u * (bank))

#define I2C1_BASE             0x40005400u
#define I2C1_CR1              REG32(I2C1_BASE, 0x00u)
#define I2C1_CR2              REG32(I2C1_BASE, 0x04u)
#define I2C1_TIMINGR          REG32(I2C1_BASE, 0x10u)
#define I2C1_ISR              REG32(I2C1_BASE, 0x18u)
#define I2C1_ICR              REG32(I2C1_BASE, 0x1cu)
#define I2C_PE                (1u << 0)
#define I2C_START             (1u << 13)
#define I2C_AUTOEND           (1u << 25)
#define I2C_BUSY              (1u << 15)
#define I2C_NACKF             (1u << 4)
#define I2C_STOPF             (1u << 5)
#define I2C_ERRORS            ((1u << 8) | (1u << 9) | (1u << 10)) /* BERR, ARLO, OVR */
