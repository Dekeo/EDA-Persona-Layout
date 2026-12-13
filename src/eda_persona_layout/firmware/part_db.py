"""Supported subset of ST DS9773 Rev 5 (Nov 2021), pp. 27, 28–35.

https://www.st.com/resource/en/datasheet/stm32f030f4.pdf
Only alternate functions supported by this generator are included.
"""

from dataclasses import dataclass, field

PART = "STM32F030F4P6"
PACKAGE = "TSSOP-20"


@dataclass(frozen=True)
class PackagePin:
    pin_number: int
    port_pin: str
    kind: str = "gpio"
    reserved_reason: str | None = None
    af_map: dict[str, str] = field(default_factory=dict)
    package: str = PACKAGE
    doc_ref: str = "ST DS9773 Rev 5"
    table_ref: str = "Figure 9, Table 11"


# Physical numbers come from the TSSOP20 column only. Table 12 note 2 covers x4.
PINS = (
    PackagePin(1, "BOOT0", "boot", "BOOT0"),
    PackagePin(2, "PF0", "osc_in", "OSC_IN"),
    PackagePin(3, "PF1", "osc_out", "OSC_OUT"),
    PackagePin(4, "NRST", "reset", "NRST"),
    PackagePin(5, "VDDA", "power", "VDDA"),
    PackagePin(6, "PA0"),
    PackagePin(7, "PA1"),
    PackagePin(8, "PA2"),
    PackagePin(9, "PA3"),
    PackagePin(10, "PA4"),
    PackagePin(11, "PA5"),
    PackagePin(12, "PA6"),
    PackagePin(13, "PA7"),
    PackagePin(14, "PB1"),
    PackagePin(15, "VSS", "ground", "VSS"),
    PackagePin(16, "VDD", "power", "VDD"),
    PackagePin(17, "PA9", af_map={"AF4": "I2C1_SCL"}, table_ref="Figure 9, Table 11, Table 12"),
    PackagePin(18, "PA10", af_map={"AF4": "I2C1_SDA"}, table_ref="Figure 9, Table 11, Table 12"),
    PackagePin(19, "PA13", "reserved", "SWDIO"),
    PackagePin(20, "PA14", "reserved", "SWCLK"),
)
PART_DB = {(PART, PACKAGE): {str(p.pin_number): p for p in PINS}}
