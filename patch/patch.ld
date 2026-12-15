/* Place the replacement debounce in the unused flash after the stock image.
   Stock code + .data initialisers end at 0x0800F22C; everything to 0x08010000 is zero. */
MEMORY {
    patch (rx) : ORIGIN = 0x0800F300, LENGTH = 0x0D00
}
ENTRY(eager_debounce)
SECTIONS {
    .text : {
        KEEP(*(.text.entry))      /* eager_debounce must sit at 0x0800F300 */
        *(.text*)
        *(.rodata*)
    } > patch
    /* No RAM sections allowed: the firmware's startup code won't initialise them. */
    .data (NOLOAD) : { *(.data*) } > patch
    .bss  (NOLOAD) : { *(.bss*) *(COMMON) } > patch
    /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) }
}
ASSERT(SIZEOF(.data) == 0, "patch must not have .data")
ASSERT(SIZEOF(.bss) == 0, "patch must not have .bss")
