/* A single 7-bit address phase, no payload. Only called explicitly by user code. */
bool board_i2c1_probe(uint8_t addr)
{
    if (addr < 0x08u || addr > 0x77u || (I2C1_ISR & I2C_BUSY))
        return false;

    I2C1_ICR = I2C_STOPF | I2C_NACKF | I2C_ERRORS;
    I2C1_CR2 = ((uint32_t)addr << 1) | I2C_START | I2C_AUTOEND;
    for (unsigned i = 0; i < 80000u; ++i) {
        uint32_t status = I2C1_ISR;
        if (status & (I2C_STOPF | I2C_ERRORS)) {
            I2C1_ICR = I2C_STOPF | I2C_NACKF | I2C_ERRORS;
            return (status & (I2C_ERRORS | I2C_NACKF)) == 0u;
        }
    }
    I2C1_CR1 &= ~I2C_PE;
    (void)I2C1_CR1;
    I2C1_CR1 |= I2C_PE;
    return false;
}
