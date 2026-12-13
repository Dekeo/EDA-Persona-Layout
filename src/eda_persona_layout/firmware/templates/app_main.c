/* User-owned entry point. Called after board_init(). */
#include "board_pins.h"

void app_main(void)
{
    for (;;) {
        __asm volatile ("wfi");
    }
}
