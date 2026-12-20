/* Weak stand-ins for the sheng-only helpers BootLog.c still names outside compose().
 *
 * `__attribute__((weak))` on a mere declaration does not make a weak reference in a static Mach-O link, so
 * the kernel link failed with "symbol(s) not found" for these. A weak *definition* is the portable answer:
 * it links, and if a board ever provides the real helper the strong definition wins.
 *
 * Returning failure/null is what BootLog.c already treats as "this board does not have it": every caller
 * guards with `if (&helper)` and then checks the return value.
 */
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>

__attribute__((weak)) int boot_reset_probe(char *text, unsigned cap) { (void)text; (void)cap; return -1; }
__attribute__((weak)) int boot_reset_mark_bootloader(char *text, unsigned cap) { (void)text; (void)cap; return -1; }
__attribute__((weak)) int boot_reset_watchdog(uint32_t seconds, char *text, unsigned cap)
{
    (void)seconds; (void)text; (void)cap; return -1;
}
__attribute__((weak)) int boot_reset_bootloader(char *text, unsigned cap) { (void)text; (void)cap; return -1; }
__attribute__((weak)) uint64_t boot_diag_scan(uint64_t offset) { (void)offset; return 0; }
__attribute__((weak)) int boot_diag_stream(int (*emit)(const void *, uint32_t, void *), void *context)
{
    (void)emit; (void)context; return -1;
}
__attribute__((weak)) const char *boot_progress_tag(void) { return "muyu"; }

__attribute__((weak)) char boot_log_autoreset_text[200];
struct cs_ptime;
__attribute__((weak)) struct cs_ptime *boot_ptime_ring;
__attribute__((weak)) volatile uint32_t boot_ptime_count;
__attribute__((weak, visibility("hidden"))) const char *boot_ptime_name(int pid) { (void)pid; return NULL; }
struct boot_user_stack;
__attribute__((weak, visibility("hidden"))) void boot_user_stack_here(struct boot_user_stack *stack) { (void)stack; }
struct cs_rec;
struct cs_cpu;
struct cs_target { int pid; unsigned slide; uint64_t image, seen; char name[32]; };
__attribute__((weak)) struct cs_rec *boot_client_ring;
__attribute__((weak)) volatile uint32_t boot_client_count;
__attribute__((weak)) struct cs_target boot_client_targets[32];
__attribute__((weak)) volatile unsigned boot_client_target_count;
__attribute__((weak, visibility("hidden"))) void boot_client_sampler_start(void) {}
__attribute__((weak)) struct cs_cpu *boot_cpu_ring;
__attribute__((weak)) volatile uint32_t boot_cpu_count;

// This core lacks the loader-memory release extension. Keep the seed allocation.
__attribute__((weak, visibility("hidden"))) bool ml_static_mfree_prepare(uintptr_t address, uintptr_t bytes)
{
    (void)address; (void)bytes; return false;
}
