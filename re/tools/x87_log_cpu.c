// Linux x86-64 CPU check for 2.0.60 Windows log and pow. No DLL or libm log.
// cc -std=c11 -O2 -Wall -Wextra -Werror x87_log_cpu.c -lm -o x87_log_cpu
#define _GNU_SOURCE
#include <cpuid.h>
#include <fenv.h>
#include <inttypes.h>
#include <sched.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#if !defined(__x86_64__) || !defined(__linux__)
#error "This probe requires Linux x86-64"
#endif

struct result {
    unsigned char extended[10];
    uint64_t rounded;
    unsigned short control;
    unsigned int near_one;
};

// Preserve both 80-bit stores and the final binary64 store. The helper
// chooses FYL2XP1 for abs(x - 1) <= limit and FYL2X for the far branch.
static struct result run(uint64_t input, unsigned short cw) {
    const uint64_t one = UINT64_C(0x3ff0000000000000);
    const uint64_t limit = UINT64_C(0x3fd28f5c28f5c28f);
    unsigned char wide[10];
    struct result r;
    __asm__ volatile (
        "fldcw %[cw]\n\t"
        "fldl %[input]\n\t"
        "fstpt %[wide]\n\t"
        "fldln2\n\t"
        "fldt %[wide]\n\t"
        "fld %%st(0)\n\t"
        "fsubl %[one]\n\t"
        "fld %%st(0)\n\t"
        "fabs\n\t"
        "fcompl %[limit]\n\t"
        "fnstsw %%ax\n\t"
        "andb $0x45, %%ah\n\t"
        "jz 1f\n\t"
        "fstp %%st(1)\n\t"
        "fyl2xp1\n\t"
        "movl $1, %[near]\n\t"
        "jmp 2f\n\t"
        "1: fstp %%st(0)\n\t"
        "fyl2x\n\t"
        "movl $0, %[near]\n\t"
        "2: fstpt %[ext]\n\t"
        "fldt %[ext]\n\t"
        "fstpl %[out]\n\t"
        "fnstcw %[control]\n\t"
        : [wide] "=&m"(wide), [ext] "=m"(r.extended), [out] "=m"(r.rounded),
          [near] "=m"(r.near_one), [control] "=m"(r.control)
        : [input] "m"(input), [one] "m"(one), [limit] "m"(limit), [cw] "m"(cw)
        : "ax", "cc", "st", "st(1)", "st(2)", "st(3)");
    return r;
}

static bool equal(const struct result *a, const struct result *b) {
    return a->control == b->control && a->near_one == b->near_one &&
           a->rounded == b->rounded && !memcmp(a->extended, b->extended, 10);
}

struct power {
    unsigned char log2[10], product[10], fraction[10], expm1[10], scaled[10];
    uint64_t rounded;
};

// Finite positive bases far from one, with nonintegral exponents. The
// original takes its FYL2X branch. Observe each x87 value before narrowing.
static struct power stages(uint64_t x, uint64_t y, unsigned short cw) {
    const unsigned short truncate = cw | 0x0c00;
    struct power r;
    __asm__ volatile (
        "fldcw %[cw]\n\t"
        "fld1\n\t"
        "fldl %[x]\n\t"
        "fyl2x\n\t"
        "fstpt %[log2]\n\t"
        "fldt %[log2]\n\t"
        "fmull %[y]\n\t"
        "fstpt %[product]\n\t"
        "fldt %[product]\n\t"
        "fld %%st(0)\n\t"
        "fldcw %[truncate]\n\t"
        "frndint\n\t"
        "fldcw %[cw]\n\t"
        "fxch %%st(1)\n\t"
        "fsub %%st(1), %%st(0)\n\t"
        "fstpt %[fraction]\n\t"
        "fldt %[fraction]\n\t"
        "f2xm1\n\t"
        "fstpt %[expm1]\n\t"
        "fldt %[expm1]\n\t"
        "fld1\n\t"
        "faddp\n\t"
        "fscale\n\t"
        "fstp %%st(1)\n\t"
        "fstpt %[scaled]\n\t"
        "fldt %[scaled]\n\t"
        "fstpl %[out]\n\t"
        : [log2] "=&m"(r.log2), [product] "=&m"(r.product),
          [fraction] "=&m"(r.fraction), [expm1] "=&m"(r.expm1),
          [scaled] "=m"(r.scaled), [out] "=m"(r.rounded)
        : [x] "m"(x), [y] "m"(y), [cw] "m"(cw), [truncate] "m"(truncate)
        : "st", "st(1)", "st(2)");
    return r;
}

static void print80(const unsigned char *p) {
    for (int i = 9; i >= 0; --i) printf("%02x", p[i]);
}

static void print_stages(struct power r) {
    printf(" log2=");
    print80(r.log2);
    printf(" product=");
    print80(r.product);
    printf(" fraction=");
    print80(r.fraction);
    printf(" expm1=");
    print80(r.expm1);
    printf(" scaled=");
    print80(r.scaled);
    printf(" f64=%016" PRIx64 "\n", r.rounded);
}

// Test the two rounding boundaries near one. For the other three
// bases, start with the same inputs as powers() but move the exponent.
static void rounding_probes(int cpu, unsigned int core, unsigned short cw) {
    static const struct { const char *name; uint64_t x, y; } cases[] = {
        {"sqrt", UINT64_C(0x3ff0000000000003), UINT64_C(0x3fe0000000000000)},
        {"exp2", UINT64_C(0x4000000000000000), UINT64_C(0x3cc14ff58bd00000)},
        {"p1", UINT64_C(0x4022891be917bb68), UINT64_C(0x40300000000008c2)},
        {"p2", UINT64_C(0x40198f3bb1b19540), UINT64_C(0x4030000000000551)},
        {"p3", UINT64_C(0x4020f64cd834f37d), UINT64_C(0x40300000000004e6)},
    };
    for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
        for (int step = -1; step <= 1; ++step) {
            uint64_t x = cases[i].x, y = cases[i].y;
            if (i == 0) x += step;
            else y += step;
            printf("cpu=%d type=%02x cw=%04x case=%s step=%d x=%016" PRIx64 " y=%016" PRIx64,
                   cpu, core, cw, cases[i].name, step, x, y);
            if (i == 0) {
                uint64_t out;
                unsigned char ext[10];
                __asm__ volatile (
                    "fldcw %[cw]\n\t"
                    "fldl %[x]\n\t"
                    "fsqrt\n\t"
                    "fstpt %[wide]\n\t"
                    "fldt %[wide]\n\t"
                    "fstpl %[out]\n\t"
                    : [wide] "=&m"(ext), [out] "=m"(out)
                    : [x] "m"(x), [cw] "m"(cw)
                    : "st");
                printf(" root=");
                print80(ext);
                printf(" f64=%016" PRIx64 "\n", out);
            } else {
                print_stages(stages(x, y, cw));
            }
        }
    }
}

static void powers(int cpu, unsigned int core, unsigned short cw) {
    static const struct { unsigned int line; uint64_t x, y; } inputs[] = {
        {27992, UINT64_C(0x4022891be917bb68), UINT64_C(0x4044c9eff4dc1278)},
        {28523, UINT64_C(0x40198f3bb1b19540), UINT64_C(0x4057aa07721eb2f6)},
        {28677, UINT64_C(0x4020f64cd834f37d), UINT64_C(0xc04a364da3771779)},
    };
    for (size_t i = 0; i < sizeof inputs / sizeof inputs[0]; ++i) {
        struct power r = stages(inputs[i].x, inputs[i].y, cw);
        printf("cpu=%d type=%02x cw=%04x line=%u", cpu, core, cw, inputs[i].line);
        print_stages(r);
    }
}

static bool probe(int cpu, unsigned short cw, bool extra) {
    const uint64_t x = UINT64_C(0x3ff1cb0395302059);
    unsigned int a, b, c, d;
    unsigned int core = __get_cpuid_count(0x1a, 0, &a, &b, &c, &d) ? a >> 24 : 0;
    if (sched_getcpu() != cpu) return false;
    fenv_t saved;
    if (feholdexcept(&saved)) return false;
    struct result unit = run(UINT64_C(0x3ff0000000000000), cw);
    struct result two = run(UINT64_C(0x4000000000000000), cw);
    struct result first = run(x, cw);
    bool good = unit.near_one && unit.rounded == 0 && !two.near_one &&
                two.rounded == UINT64_C(0x3fe62e42fefa39ef) &&
                first.control == cw && first.near_one;
    for (int i = 1; i < 256; ++i) {
        struct result again = run(x, cw);
        if (!equal(&first, &again)) good = false;
    }
    powers(cpu, core, cw);
    if (extra) rounding_probes(cpu, core, cw);
    if (fesetenv(&saved) || !good || sched_getcpu() != cpu) return false;
    printf("cpu=%d type=%02x cw=%04x x=%016" PRIx64 " FYL2XP1 ext=", cpu, core, cw, x);
    print80(first.extended);
    printf(" f64=%016" PRIx64 " repeats=256\n", first.rounded);
    return true;
}

int main(int argc, char **argv) {
    bool extra = argc == 2 && !strcmp(argv[1], "--rounding");
    if (argc != 1 && !extra) {
        fprintf(stderr, "usage: %s [--rounding]\n", argv[0]);
        return 2;
    }
    cpu_set_t initial, single;
    if (sched_getaffinity(0, sizeof initial, &initial)) {
        perror("sched_getaffinity");
        return 1;
    }
    int count = 0;
    for (int cpu = 0; cpu < CPU_SETSIZE; ++cpu) {
        if (!CPU_ISSET(cpu, &initial)) continue;
        CPU_ZERO(&single);
        CPU_SET(cpu, &single);
        if (sched_setaffinity(0, sizeof single, &single)) {
            perror("sched_setaffinity");
            return 1;
        }
        if (!probe(cpu, 0x027f, extra) || !probe(cpu, 0x037f, extra)) {
            fprintf(stderr, "CPU %d control, affinity or repeat check failed\n", cpu);
            return 1;
        }
        ++count;
    }
    if (sched_setaffinity(0, sizeof initial, &initial)) {
        perror("restore affinity");
        return 1;
    }
    return count == 0;
}
