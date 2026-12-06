/*
 * Native timing benchmark for SHRINCS stateful key generation and signing.
 *
 * Reproduces the hash workload of the SHRINCS draft (commit fdf8a5b) for the
 * stateful FXMSS component, with the draft's parameters: n = 16, SHA-256,
 * WOTS_C_CHAIN_BITS = 4 (w = 16), WOTS_C_CHAIN_COUNT = 32, and the padded
 * pk_seed absorbed once into a cached SHA-256 midstate, as the draft recommends.
 * Per leaf: 32 PRF calls + 32 chains x 15 F calls + one T_sf over 512 bytes
 * (9 compressions) = 521 compressions, plus one H per internal node; the
 * draft's own key-generation table implies ~522 per leaf.
 *
 * It is a TIMING model, not an interoperable implementation: address bytes are
 * filled with the right lengths but not the draft's exact encodings, and WOTS+C
 * counter grinding at signing time is not included (shape-independent).
 * By Lemma 1 of the paper, key generation and uncached signing cost depend only
 * on the leaf count L, so a balanced tree is timed.
 *
 *   gcc -O3 -march=native -pthread shrincs_native.c -o shrincs_native -lcrypto
 *   ./shrincs_native <log2_leaves> <threads> [frontier_leaves ...]
 */
#define OPENSSL_SUPPRESS_DEPRECATED
#include <openssl/sha.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define N 16
#define CHAINS 32
#define WSTEPS 15
#define ADRS_LEN 22

static SHA256_CTX MID;               /* midstate after pk_seed || zeros(48) */
static uint8_t SK_SEED[N];
static volatile uint64_t SINK;

static inline void adrs(uint8_t *a, uint64_t node, uint32_t chain, uint32_t step, uint8_t type) {
    memset(a, 0, ADRS_LEN);
    a[0] = type;
    memcpy(a + 1, &node, 8);
    memcpy(a + 9, &chain, 4);
    memcpy(a + 13, &step, 4);
}

static inline void thash(uint8_t out[N], const uint8_t *a, const uint8_t *in, size_t len) {
    SHA256_CTX c = MID;
    uint8_t d[32];
    SHA256_Update(&c, a, ADRS_LEN);
    SHA256_Update(&c, in, len);
    SHA256_Final(d, &c);
    memcpy(out, d, N);
}

/* one WOTS+C public key, compressed into the FXMSS leaf value */
static void leaf(uint8_t out[N], uint64_t idx) {
    uint8_t a[ADRS_LEN], pk[CHAINS * N], x[N];
    for (uint32_t i = 0; i < CHAINS; i++) {
        adrs(a, idx, i, 0, 1);
        thash(x, a, SK_SEED, N);                     /* PRF(pk_seed, sk_seed, ADRS) */
        for (uint32_t s = 0; s < WSTEPS; s++) {      /* chain to the top: w - 1 = 15 F calls */
            adrs(a, idx, i, s, 2);
            thash(x, a, x, N);
        }
        memcpy(pk + i * N, x, N);
    }
    adrs(a, idx, 0, 0, 3);
    thash(out, a, pk, sizeof pk);                    /* T_sf over 512 bytes: 9 compressions */
}

static void node(uint8_t out[N], const uint8_t l[N], const uint8_t r[N], uint64_t id) {
    uint8_t a[ADRS_LEN], in[2 * N];
    memcpy(in, l, N);
    memcpy(in + N, r, N);
    adrs(a, id, 0, 0, 4);
    thash(out, a, in, sizeof in);
}

typedef struct { uint8_t *buf; uint64_t lo, hi; } job_t;

static void *work(void *p) {
    job_t *j = p;
    for (uint64_t i = j->lo; i < j->hi; i++) leaf(j->buf + i * N, i);
    return NULL;
}

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

/* full key generation: L leaves on `threads` threads, then L - 1 internal nodes */
static double keygen(uint64_t L, int threads, uint8_t root[N]) {
    uint8_t *buf = malloc(L * N);
    pthread_t th[64];
    job_t jb[64];
    double t0 = now();
    for (int k = 0; k < threads; k++) {
        jb[k] = (job_t){buf, L * k / threads, L * (k + 1) / threads};
        pthread_create(&th[k], NULL, work, &jb[k]);
    }
    for (int k = 0; k < threads; k++) pthread_join(th[k], NULL);
    for (uint64_t w = L; w > 1; w /= 2)
        for (uint64_t i = 0; i < w / 2; i++) node(buf + i * N, buf + 2 * i * N, buf + (2 * i + 1) * N, w + i);
    double t = now() - t0;
    memcpy(root, buf, N);
    free(buf);
    return t;
}

/* worst-case signature with a cached frontier: rebuild `m` leaves (and their subtree) single-threaded */
static double rebuild(uint64_t m) {
    uint8_t *buf = malloc(m * N);
    double t0 = now();
    for (uint64_t i = 0; i < m; i++) leaf(buf + i * N, 1000000 + i);
    for (uint64_t w = m; w > 1; w /= 2)
        for (uint64_t i = 0; i < w / 2; i++) node(buf + i * N, buf + 2 * i * N, buf + (2 * i + 1) * N, w + i);
    double t = now() - t0;
    SINK += buf[0];
    free(buf);
    return t;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s <log2_leaves> <threads> [frontier_leaves ...]\n", argv[0]);
        return 1;
    }
    int lg = atoi(argv[1]), threads = atoi(argv[2]);
    uint8_t pk_seed[64] = {0}, root[N];
    for (int i = 0; i < N; i++) { pk_seed[i] = (uint8_t)(17 * i + 1); SK_SEED[i] = (uint8_t)(31 * i + 7); }
    SHA256_Init(&MID);
    SHA256_Update(&MID, pk_seed, 64);                /* pk_seed || zeros(48): cached midstate */

    /* single-thread per-leaf rate on 2^12 leaves (warm-up included) */
    rebuild(256);
    double tl = rebuild(4096);
    printf("per_leaf_us,%.3f\n", tl / 4096 * 1e6);

    double tk = keygen(1ull << lg, threads, root);
    printf("keygen,log2_leaves=%d,threads=%d,seconds,%.3f\n", lg, threads, tk);

    for (int a = 3; a < argc; a++) {
        uint64_t m = strtoull(argv[a], NULL, 10);
        double best = 1e9;
        for (int r = 0; r < 5; r++) { double t = rebuild(m); if (t < best) best = t; }
        printf("rebuild,leaves=%llu,ms,%.3f\n", (unsigned long long)m, best * 1e3);
    }
    printf("root_byte,%u\n", root[0]);
    return 0;
}
