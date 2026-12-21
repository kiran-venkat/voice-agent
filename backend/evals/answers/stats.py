"""Small statistics for the answer evals: rates with bootstrap CIs, agreement and Cohen's kappa."""
import random

BOOT_SEED = 20261219
BOOT_N = 2000
MIN_N_FOR_CI = 10


def rate(flags: list[bool], seed: int = BOOT_SEED) -> dict:
    """{k, n, rate, ci} for a list of booleans; percentile bootstrap 95% CI when n >= MIN_N_FOR_CI."""
    n = len(flags)
    k = sum(bool(f) for f in flags)
    out = {"k": k, "n": n, "rate": round(k / n, 3) if n else None, "ci": None}
    if n >= MIN_N_FOR_CI:
        rng = random.Random(seed)
        vals = sorted(sum(flags[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_N))
        out["ci"] = [round(vals[int(0.025 * BOOT_N)], 3), round(vals[int(0.975 * BOOT_N) - 1], 3)]
    return out


def cohen_kappa(a: list[bool], b: list[bool]) -> float | None:
    """Cohen's kappa for two binary raters on the same items (None if undefined)."""
    n = len(a)
    if n == 0 or n != len(b):
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    pa, pb = sum(a) / n, sum(b) / n
    pe = pa * pb + (1 - pa) * (1 - pb)
    if pe == 1:
        return None
    return round((po - pe) / (1 - pe), 3)


def agreement(a: list[bool], b: list[bool]) -> dict:
    """{n, agree, rate, kappa} for two binary raters."""
    n = len(a)
    agree = sum(x == y for x, y in zip(a, b))
    return {"n": n, "agree": agree, "rate": round(agree / n, 3) if n else None, "kappa": cohen_kappa(a, b)}


def fmt(r: dict) -> str:
    """'0.123 [0.05–0.20] (k/n)' or '0.5 (k/n)' without a CI."""
    if r["rate"] is None:
        return "– (0/0)"
    ci = f" [{r['ci'][0]:.2f}–{r['ci'][1]:.2f}]" if r.get("ci") else ""
    return f"{r['rate']:.3f}{ci} ({r['k']}/{r['n']})"


def paired_diff(a: list[bool], b: list[bool], seed: int = BOOT_SEED) -> dict:
    """Paired bootstrap of mean(a) - mean(b) over the same items (resample items, keep pairs).

    {n, a, b, diff, ci, discordant: [a-only, b-only]}; ci is None below MIN_N_FOR_CI."""
    n = len(a)
    if n != len(b):
        raise ValueError("paired_diff needs the same items in both arms")
    if n == 0:
        return {"n": 0, "a": None, "b": None, "diff": None, "ci": None, "discordant": [0, 0]}
    d = [int(bool(x)) - int(bool(y)) for x, y in zip(a, b)]
    out = {"n": n, "a": round(sum(map(bool, a)) / n, 3), "b": round(sum(map(bool, b)) / n, 3),
           "diff": round(sum(d) / n, 3), "ci": None, "discordant": [d.count(1), d.count(-1)]}
    if n >= MIN_N_FOR_CI:
        rng = random.Random(seed)
        vals = sorted(sum(d[rng.randrange(n)] for _ in range(n)) / n for _ in range(BOOT_N))
        out["ci"] = [round(vals[int(0.025 * BOOT_N)], 3), round(vals[int(0.975 * BOOT_N) - 1], 3)]
    return out
