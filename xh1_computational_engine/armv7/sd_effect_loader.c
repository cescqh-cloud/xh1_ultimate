/* X-H1 2.15 startup only. Both lengths, hashes, destinations and the sole
 * entry point are fixed in the trusted boot image, never obtained from SD. */
#include <stdint.h>
#include "pack.h"

static void *memcpy(void *dst, const void *src, unsigned long n) {
    for (unsigned long i = 0; i < n; ++i)
        ((uint8_t *)dst)[i] = ((const uint8_t *)src)[i];
    return dst;
}
static void *memset(void *dst, int byte, unsigned long n) {
    for (unsigned long i = 0; i < n; ++i) ((uint8_t *)dst)[i] = byte;
    return dst;
}
#include "musl_sha256.h"

typedef uint32_t word;
#define fs_open  ((word (*)(const char *, word))0x00d36008u)
#define fs_stat  ((word (*)(word, word *))0x00d35f8cu)
#define fs_read  ((word (*)(word, word, void *))0x00d36164u)
#define fs_close ((word (*)(word, word, word))0x00d360f8u)
#define sync_data ((word (*)(void *, word))0x00d3a858u)
#define sync_code ((void (*)(void))0x00058f9cu)

static int load_checked(const char *path, void *dst, word n, const uint8_t expected[32]) {
    word handle = fs_open(path, 0);
    if (!handle) return 0;
    word *info = (word *)TABLE_ADDR;  /* unpublished until the final read */
    word count = 0;
    if (fs_stat(handle, info) == 0 && info[16] == n && info[17] == 0) {
#ifdef FILM_FX
        /* Extra menu labels occupy the old source LUT. Preserve the on-card
         * format and verify both ranges as one continuous file. */
        if (dst == (void *)TABLE_ADDR) {
            if (fs_read(handle, 1024, (void *)LIGHT_ADDR) == 1024 &&
                fs_read(handle, n-1024, dst) == n-1024) count = n;
        } else
#endif
        count = fs_read(handle, n, dst);
    }
    if (fs_close(handle, 0, 0) != 0 || count != n) return 0;

    struct sha256 context;
    uint8_t hash[32];
    sha256_init(&context);
#ifdef FILM_FX
    if (dst == (void *)TABLE_ADDR) {
        sha256_update(&context, (const void *)LIGHT_ADDR, 1024);
        n -= 1024;
    }
#endif
    sha256_update(&context, dst, n);
    sha256_sum(&context, hash);
    for (word i = 0; i < 32; ++i)
        if (hash[i] != expected[i]) return 0;
    return 1;
}

__attribute__((section(".text.entry")))
void start_module(void) {
    volatile word *state = (volatile word *)STATE_ADDR;
    for (word page = CODE_ADDR; page < CODE_END; page += 4096) {
#ifdef FILM_FX
        if (*(volatile word *)(0x8c000u + (page >> 12)*4) != 0x34435u) return;
#endif
        if (*(volatile word *)page != PAGE_MARKER) return;
    }
    if (*(volatile word *)(CODE_END-4) != PAGE_MARKER) return;
    void *dst = (void *)CODE_ADDR;
    if (!load_checked("A:\\XH1CORE.BIN", dst, CODE_LEN, code_sha)) return;
    if (sync_data(dst, CODE_LEN) != 0) return;
    __asm__ volatile("dsb ish" ::: "memory");
    sync_code();
    __asm__ volatile("dsb ish\nisb" ::: "memory");

    if (load_checked("A:\\XH1FX.BIN", (void *)TABLE_ADDR, TABLE_LEN, table_sha)) {
        *(volatile uint16_t *)HALO_END = 0;
        state[0] = 1;
    }
    *(volatile uint16_t *)MIST_END = 0;
    *(volatile uint16_t *)STAMP_END = 0;
#ifdef FILM_FX
    *(volatile uint16_t *)GRAIN_END = 0;
    *(volatile uint16_t *)LEAK_END = 0;
#endif
    __atomic_store_n(&state[1], CORE_READY, __ATOMIC_RELEASE);
}
