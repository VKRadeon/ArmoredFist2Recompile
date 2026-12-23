#pragma once
/* Shared prelude for the host runtime.
 *
 * <stdarg.h> has to come first: it defines va_list (through vadefs.h on
 * MinGW, through vadefs.h in the MSVC CRT too), and both <windows.h> and the
 * UCRT <stdio.h> end up naming va_list -- <stdio.h> includes the system header
 * sec_api/stdio_s.h, which declares the _s/v* functions in terms of it. The
 * project never defines va_list itself; it comes from the standard header.
 */
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#endif