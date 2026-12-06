/*
 * Low-memory signer for block-shaped SHRINCS trees (paper, Section "Compact and data-free shapes").
 *
 * A block shape has blocks b = 0..K-1 of 2^b leaves, each a balanced subtree whose root sits at depth
 * l_b (canonical prefix code), plus block K = the single leaf q = 2^K at depth l_K + K. Leaf q (1-based)
 * lies in block floor(log2 q). Unused Kraft mass is filled with dummy nodes. Default l_b: Elias delta.
 *
 * Signer: inside the current block, Szydlo's log-space Merkle traversal ("Merkle tree traversal in log
 * space and time", EUROCRYPT 2004) with one treehash instance per height, lowest-first scheduling and a
 * fixed budget of U leaf computations per signature. The spine (the nodes outside the blocks) is fixed at
 * key generation: per block we store its spine authentication path and the two initial nodes per height
 * (node 0 and node 1), so entering a block needs no computation.
 *
 * Every signature's authentication path is checked against the public root by recomputing the root from
 * the leaf, as a verifier does.
 *
 * Hash modes: "sha"  = the SHRINCS stateful hash workload of shrincs_native.c (timing model: n = 16,
 *                      SHA-256 with cached pk_seed midstate, ~522 compressions per leaf);
 *             "toy"  = a fast 128-bit mixing function, to check the algorithm over all 2^K signatures.
 *
 *   gcc -O3 -march=native -pthread shrincs_block_signer.c -o shrincs_block_signer -lcrypto
 *   ./shrincs_block_signer <toy|sha> <K> <U_extra> <threads> <sign_from_q> <sign_count> [l_0 ... l_K]
 *     U = h + U_extra leaf computations per signature in a block of height h.
 *     sign_from_q/sign_count: which signatures to run (count 0 = all from sign_from_q to 2^K).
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
#define MAXK 30
#define MAXH 31

typedef struct { uint8_t v[N]; } nd;

static int TOY;
static SHA256_CTX MID;
static uint8_t SK_SEED[N];

/* ------------------------------------------------------------------------------------- hashing */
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

static inline uint64_t mix(uint64_t x) {
    x += 0x9e3779b97f4a7c15ull;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ull;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebull;
    return x ^ (x >> 31);
}

static uint64_t LEAF_CALLS;

static void leaf(nd *out, uint64_t q) {
    __atomic_fetch_add(&LEAF_CALLS, 1, __ATOMIC_RELAXED);
    if (TOY) {
        uint64_t a = mix(q * 3 + 1), b = mix(a ^ q);
        memcpy(out->v, &a, 8);
        memcpy(out->v + 8, &b, 8);
        return;
    }
    uint8_t a[ADRS_LEN], pk[CHAINS * N], x[N];
    for (uint32_t i = 0; i < CHAINS; i++) {
        adrs(a, q, i, 0, 1);
        thash(x, a, SK_SEED, N);
        for (uint32_t s = 0; s < WSTEPS; s++) {
            adrs(a, q, i, s, 2);
            thash(x, a, x, N);
        }
        memcpy(pk + i * N, x, N);
    }
    adrs(a, q, 0, 0, 3);
    thash(out->v, a, pk, sizeof pk);
}

static inline uint64_t nid(int depth, uint64_t prefix) { return ((uint64_t)depth << 56) | prefix; }

static void node(nd *out, const nd *l, const nd *r, uint64_t id) {
    if (TOY) {
        uint64_t a, b, c, d;
        memcpy(&a, l->v, 8); memcpy(&b, l->v + 8, 8); memcpy(&c, r->v, 8); memcpy(&d, r->v + 8, 8);
        uint64_t x = mix(a ^ mix(b ^ mix(c ^ mix(d ^ id)))), y = mix(x ^ 0x5555 ^ id);
        memcpy(out->v, &x, 8);
        memcpy(out->v + 8, &y, 8);
        return;
    }
    uint8_t a[ADRS_LEN], in[2 * N];
    memcpy(in, l->v, N);
    memcpy(in + N, r->v, N);
    adrs(a, id, 0, 0, 4);
    thash(out->v, a, in, sizeof in);
}

static void dummy(nd *out, int depth, uint64_t prefix) {
    nd z;
    memset(&z, 0, sizeof z);
    node(out, &z, &z, nid(depth, prefix) ^ 0xD0D0ull);
}

/* ------------------------------------------------------------------------------------- shape */
static int K;
static int LB[MAXK + 1];
static uint64_t CODE[MAXK + 1];
static int RDEPTH[MAXK + 1], HGT[MAXK + 1];  /* root depth and height of each block */
static uint64_t RPREFIX[MAXK + 1];
static nd ROOTV[MAXK + 1];

static void canonical_codes(void) {
    int order[MAXK + 1];
    for (int b = 0; b <= K; b++) order[b] = b;
    for (int i = 0; i <= K; i++)
        for (int j = i + 1; j <= K; j++)
            if (LB[order[j]] < LB[order[i]] || (LB[order[j]] == LB[order[i]] && order[j] < order[i])) {
                int t = order[i]; order[i] = order[j]; order[j] = t;
            }
    uint64_t code = 0;
    for (int i = 0; i <= K; i++) {
        int b = order[i];
        if (i) code = (code + 1) << (LB[b] - LB[order[i - 1]]);
        CODE[b] = code;
    }
    for (int b = 0; b <= K; b++) {
        if (b < K) { RDEPTH[b] = LB[b]; RPREFIX[b] = CODE[b]; HGT[b] = b; }
        else { RDEPTH[b] = LB[b] + K; RPREFIX[b] = CODE[b] << K; HGT[b] = 0; }
    }
}

/* value of the spine node at (depth, prefix): a block root, an internal ancestor, or a dummy */
static void spine(nd *out, int d, uint64_t p) {
    for (int b = 0; b <= K; b++)
        if (RDEPTH[b] == d && RPREFIX[b] == p) { *out = ROOTV[b]; return; }
    for (int b = 0; b <= K; b++)
        if (RDEPTH[b] > d && (RPREFIX[b] >> (RDEPTH[b] - d)) == p) {
            nd l, r;
            spine(&l, d + 1, 2 * p);
            spine(&r, d + 1, 2 * p + 1);
            node(out, &l, &r, nid(d, p));
            return;
        }
    dummy(out, d, p);
}

/* ------------------------------------------------------------------- key generation (per block) */
typedef struct {
    nd *spath;      /* spine authentication path, bottom-up, RDEPTH entries */
    nd *init0, *init1; /* node(i, 0) and node(i, 1) of the block, i < HGT */
} blockstate;

static blockstate BS[MAXK + 1];
static nd ROOT;

typedef struct { nd *buf; uint64_t base, lo, hi; } job_t;

static void *work(void *p) {
    job_t *j = p;
    for (uint64_t i = j->lo; i < j->hi; i++) leaf(&j->buf[i], j->base + i);
    return NULL;
}

static double now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec * 1e-9;
}

/* computes every leaf once (multi-threaded), every block root, the spine and the stored initial states */
static double keygen(int threads) {
    double t0 = now();
    for (int b = 0; b <= K; b++) {
        int h = HGT[b];
        uint64_t n = 1ull << h, base = (b < K) ? (1ull << b) : (1ull << K);
        nd *buf = malloc(n * sizeof(nd));
        pthread_t th[64];
        job_t jb[64];
        int t = (n >= 4096) ? threads : 1;
        for (int k = 0; k < t; k++) {
            jb[k] = (job_t){buf, base, n * k / t, n * (k + 1) / t};
            pthread_create(&th[k], NULL, work, &jb[k]);
        }
        for (int k = 0; k < t; k++) pthread_join(th[k], NULL);
        BS[b].init0 = malloc((h + 1) * sizeof(nd));
        BS[b].init1 = malloc((h + 1) * sizeof(nd));
        for (int i = 0; i < h; i++) {         /* level i holds n >> i nodes in buf[0 .. (n >> i) - 1] */
            BS[b].init0[i] = buf[0];
            BS[b].init1[i] = buf[1];
            uint64_t w = n >> i;
            for (uint64_t j = 0; j < w / 2; j++) {
                nd par;
                int pd = RDEPTH[b] + h - i - 1;
                node(&par, &buf[2 * j], &buf[2 * j + 1], nid(pd, (RPREFIX[b] << (h - i - 1)) | j));
                buf[j] = par;
            }
        }
        ROOTV[b] = buf[0];
        free(buf);
    }
    spine(&ROOT, 0, 0);
    for (int b = 0; b <= K; b++) {
        BS[b].spath = malloc((RDEPTH[b] + 1) * sizeof(nd));
        for (int d = RDEPTH[b], k = 0; d >= 1; d--, k++) {
            uint64_t anc = RPREFIX[b] >> (RDEPTH[b] - d);
            spine(&BS[b].spath[k], d, anc ^ 1);
        }
    }
    return now() - t0;
}

/* ----------------------------------------------------------------- Szydlo traversal in a block */
typedef struct {
    int active, height;          /* target height */
    uint64_t start, next;        /* block offsets */
    int top;
    int hs[MAXH + 1];
    nd v[MAXH + 1];
} treehash;

typedef struct {
    int b, h;
    uint64_t s;                  /* current offset in the block */
    nd auth[MAXH];
    treehash th[MAXH];
} signer;

static int blk_of(uint64_t q) { int b = 63 - __builtin_clzll(q); return b > K ? K : b; }

static void enter_block(signer *S, int b) {
    S->b = b;
    S->h = HGT[b];
    S->s = 0;
    for (int i = 0; i < S->h; i++) {
        S->auth[i] = BS[b].init1[i];
        treehash *T = &S->th[i];
        T->active = 1; T->height = i; T->top = 1; T->hs[0] = i; T->v[0] = BS[b].init0[i];
        T->start = 0; T->next = 1ull << i;
    }
}

static int th_complete(const treehash *T) { return T->top == 1 && T->hs[0] == T->height; }

static int th_low(const treehash *T) {
    if (!T->active || th_complete(T)) return 1 << 30;
    if (T->top == 0) return T->height;
    int lo = T->hs[0];
    for (int k = 1; k < T->top; k++) if (T->hs[k] < lo) lo = T->hs[k];
    return lo;
}

static void th_update(signer *S, treehash *T) {
    int b = S->b, h = S->h;
    uint64_t base = (b < K) ? (1ull << b) : (1ull << K);
    leaf(&T->v[T->top], base + T->next);
    T->hs[T->top++] = 0;
    uint64_t last = T->next++;
    while (T->top >= 2 && T->hs[T->top - 1] == T->hs[T->top - 2]) {
        int ch = T->hs[T->top - 1];
        uint64_t idx = last >> (ch + 1);
        nd par;
        node(&par, &T->v[T->top - 2], &T->v[T->top - 1],
             nid(RDEPTH[b] + h - ch - 1, (RPREFIX[b] << (h - ch - 1)) | idx));
        T->top--;
        T->v[T->top - 1] = par;
        T->hs[T->top - 1] = ch + 1;
    }
}

static int MAX_STACK_NODES;

/* after signing offset s: refresh auth nodes and spend the budget; returns -1 on a schedule failure */
static int advance(signer *S, int budget) {
    uint64_t s = S->s, n = 1ull << S->h;
    if (s + 1 >= n) return 0;
    for (int i = 0; i < S->h; i++) {
        if ((s + 1) % (1ull << i)) continue;
        treehash *T = &S->th[i];
        if (!T->active || !th_complete(T)) return -1;
        S->auth[i] = T->v[0];
        uint64_t st = (s + 1 + (1ull << i)) ^ (1ull << i);
        if (st < n) { T->active = 1; T->start = st; T->next = st; T->top = 0; }
        else T->active = 0;
    }
    for (int u = 0; u < budget; u++) {
        int best = -1, lo = 1 << 30;
        for (int i = 0; i < S->h; i++) {
            int l = th_low(&S->th[i]);
            if (l < lo) { lo = l; best = i; }
        }
        if (best < 0) break;
        th_update(S, &S->th[best]);
    }
    int nodes = 0;
    for (int i = 0; i < S->h; i++) if (S->th[i].active) nodes += S->th[i].top;
    if (nodes > MAX_STACK_NODES) MAX_STACK_NODES = nodes;
    S->s++;
    return 0;
}

/* verifier: recompute the root from leaf q and its authentication path */
static int verify(uint64_t q, const signer *S) {
    int b = S->b, h = S->h;
    nd cur;
    leaf(&cur, q);
    LEAF_CALLS--;                 /* verification is not signer work */
    int D = RDEPTH[b] + h;
    uint64_t P = (RPREFIX[b] << h) | S->s;
    for (int k = 0; k < h + RDEPTH[b]; k++) {
        const nd *sib = (k < h) ? &S->auth[k] : &BS[b].spath[k - h];
        nd par;
        if (P & 1) node(&par, sib, &cur, nid(D - 1, P >> 1));
        else node(&par, &cur, sib, nid(D - 1, P >> 1));
        cur = par;
        P >>= 1;
        D--;
    }
    return memcmp(cur.v, ROOT.v, N) == 0;
}

static int cmpd(const void *a, const void *b) {
    double x = *(const double *)a, y = *(const double *)b;
    return (x > y) - (x < y);
}

int main(int argc, char **argv) {
    if (argc < 7) {
        fprintf(stderr, "usage: %s <toy|sha> <K> <U_extra> <threads> <sign_from_q> <sign_count> [l_0 ... l_K]\n",
                argv[0]);
        return 1;
    }
    TOY = !strcmp(argv[1], "toy");
    K = atoi(argv[2]);
    int uextra = atoi(argv[3]), threads = atoi(argv[4]);
    uint64_t from = strtoull(argv[5], NULL, 10), count = strtoull(argv[6], NULL, 10);
    for (int b = 0; b <= K; b++) {
        int bl = 0;
        while ((1 << (bl + 1)) <= b + 1) bl++;           /* floor(log2(b + 1)) */
        LB[b] = (argc > 7 + b) ? atoi(argv[7 + b]) : 2 * bl + 1;  /* Elias delta by default */
    }
    double kraft = 0;
    for (int b = 0; b <= K; b++) kraft += 1.0 / (double)(1ull << LB[b]);
    if (kraft > 1 + 1e-12) { fprintf(stderr, "Kraft sum %.6f > 1\n", kraft); return 1; }

    uint8_t pk_seed[64] = {0};
    for (int i = 0; i < N; i++) { pk_seed[i] = (uint8_t)(17 * i + 1); SK_SEED[i] = (uint8_t)(31 * i + 7); }
    SHA256_Init(&MID);
    SHA256_Update(&MID, pk_seed, 64);
    canonical_codes();

    double tk = keygen(threads);
    long static_nodes = 0;
    for (int b = 0; b <= K; b++) static_nodes += RDEPTH[b] + 2 * HGT[b];
    printf("mode,%s\nK,%d\nkraft,%.6f\nkeygen_s,%.3f\n", argv[1], K, kraft, tk);
    printf("static_state_nodes,%ld\nstatic_state_bytes,%ld\n", static_nodes, static_nodes * N);

    uint64_t L = 1ull << K, last = count ? from + count - 1 : L;
    if (last > L) last = L;
    signer *S = calloc(1, sizeof(signer));
    int cb = blk_of(from);
    enter_block(S, cb);
    /* fast-forward inside the first block if from is not its first leaf (schedule run without timing) */
    uint64_t first_q = (cb < K) ? (1ull << cb) : (1ull << K);
    for (uint64_t q = first_q; q < from; q++)
        if (advance(S, S->h + uextra)) { printf("SCHEDULE_FAIL,q=%llu\n", (unsigned long long)q); return 2; }

    uint64_t bad = 0, signed_n = 0, max_leaf = 0;
    double *times = malloc((last - from + 1) * sizeof(double));
    double max_t = 0, sum_t = 0;
    int max_h = 0;
    for (uint64_t q = from; q <= last; q++) {
        int b = blk_of(q);
        if (b != S->b) enter_block(S, b);
        if (!verify(q, S)) bad++;
        signed_n++;
        uint64_t c0 = LEAF_CALLS;
        double t0 = now();
        if (advance(S, S->h + uextra)) { printf("SCHEDULE_FAIL,q=%llu\n", (unsigned long long)q); return 2; }
        double dt = now() - t0;
        uint64_t used = LEAF_CALLS - c0;
        if (used > max_leaf) max_leaf = used;
        if (dt > max_t) max_t = dt;
        sum_t += dt;
        times[signed_n - 1] = dt;
        if (S->h > max_h) max_h = S->h;
    }
    long dyn = (long)max_h + MAX_STACK_NODES;            /* auth nodes + peak treehash stack nodes */
    printf("signatures,%llu\nauth_path_failures,%llu\n", (unsigned long long)signed_n, (unsigned long long)bad);
    printf("max_block_height,%d\nbudget_per_sig_leaves,h+%d\nmax_leaf_computations_per_sig,%llu\n", max_h, uextra,
           (unsigned long long)max_leaf);
    printf("peak_dynamic_state_nodes,%ld\npeak_dynamic_state_bytes,%ld\n", dyn, dyn * N);
    printf("total_state_bytes,%ld\n", (static_nodes + dyn) * N);
    printf("max_update_ms,%.4f\nmean_update_ms,%.4f\n", max_t * 1e3, sum_t / signed_n * 1e3);
    qsort(times, signed_n, sizeof(double), cmpd);
    printf("p99_update_ms,%.4f\np999_update_ms,%.4f\n", times[(uint64_t)(0.99 * (signed_n - 1))] * 1e3,
           times[(uint64_t)(0.999 * (signed_n - 1))] * 1e3);
    free(times);
    return bad ? 3 : 0;
}
