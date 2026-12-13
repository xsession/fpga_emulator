/* 8 KB of block RAM for everything; the stack grows down from its end. */
MEMORY { ram (rwx) : ORIGIN = 0, LENGTH = 8K }
SECTIONS
{
    .text : { *(.start) *(.text .text.* .rodata .rodata.* .srodata .srodata.*) } > ram
    .data : ALIGN(4) { *(.data .data.* .sdata .sdata.*) . = ALIGN(4); } > ram
    .bss : ALIGN(4) { __bss_start = .; *(.bss .bss.* .sbss .sbss.* COMMON) . = ALIGN(4); __bss_end = .; } > ram
    __stack = ORIGIN(ram) + LENGTH(ram);
}
