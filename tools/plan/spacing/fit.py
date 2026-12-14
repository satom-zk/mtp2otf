"""The fits of section 4.5: Latin letters, then the other glyphs of
each kern system.  Values are in font units and rounded at the end
(ties to even, as in section 4.1)."""

import numpy as np

from plan.spacing.solve import least_squares

# The six contexts of a delimiter and a letter: which delimiter, and
# whether the letter's left (l) or right (r) side faces it.
CONTEXTS = (("(x", "paren_open", "l"), ("[x", "bracket_open", "l"),
            ("|x", "bar", "l"), ("x)", "paren_close", "r"),
            ("x]", "bracket_close", "r"), ("x|", "bar", "r"))
OPENING = ("(x", "[x", "|x")


class Fit:
    """Inputs of one kern system.

    slots: the fitted slots, in order; kern(a, b): the kern in font
    units; gaps[context][slot]: the ink gap next to the delimiter in
    the original (None where the glyphs share no line of ink);
    floor(context, slot): the floor of that gap, or None for none;
    floor itself is None where no slot has a floor."""

    def __init__(self, slots, kern, gaps, floor):
        self.slots = tuple(slots)
        self.kern = kern
        self.gaps = gaps
        self.floor = floor


def _rows(fit, fixed, weights):
    """Least-squares rows over the unknowns [r, l of the free slots];
    returns A, b, w and the free slots."""
    free = [s for s in fit.slots if s not in fixed]
    k = {s: i for i, s in enumerate(free)}
    n = len(free)
    rows, b, w = [], [], []
    for a in fit.slots:
        for t in fit.slots:
            if a in fixed and t in fixed:
                continue
            row = np.zeros(2 * n)
            target = fit.kern(a, t)
            if a in fixed:
                target -= fixed[a][0]
            else:
                row[k[a]] = 1
            if t in fixed:
                target -= fixed[t][1]
            else:
                row[n + k[t]] += 1
            rows.append(row)
            b.append(target)
            w.append(weights.get((a, t), 1))
    return np.array(rows), np.array(b, float), np.array(w, float), free


def _floors(fit, free):
    """Rows of G x >= h: the ink gap next to a delimiter stays at least
    min(floor, original), where the slot has a floor there."""
    G, h = [], []
    n = len(free)
    for name, _, side in CONTEXTS if fit.floor else ():
        for i, s in enumerate(free):
            original = fit.gaps[name].get(s)
            floor = fit.floor(name, s)
            if original is None or floor is None:
                continue
            row = np.zeros(2 * n)
            row[i if side == "r" else n + i] = 1
            G.append(row)
            h.append(min(floor, original) - original)
    return np.array(G).reshape(-1, 2 * n), np.array(h, float)


def solve(fit, fixed=None, weights=None, gauge=None):
    """r and l of every free slot, rounded.

    gauge: None; "balance" for sum(r) = sum(l) over the free slots; or
    a slot, whose r and l are made equal."""
    fixed = fixed or {}
    weights = weights or {}
    A, b, w, free = _rows(fit, fixed, weights)
    n = len(free)
    G, h = _floors(fit, free)
    E = np.zeros((0, 2 * n))
    if gauge == "balance":
        E = np.concatenate([np.ones(n), -np.ones(n)]).reshape(1, -1)
    elif gauge is not None:
        E = np.zeros((1, 2 * n))
        i = free.index(gauge)
        E[0, i], E[0, n + i] = 1, -1
    x = least_squares(A, b, w, E, np.zeros(len(E)), G, h)
    x = np.rint(x)
    return {s: (int(x[i]), int(x[n + i])) for i, s in enumerate(free)}


def errors(fit, values):
    """slot pair -> r(a) + l(b) - kern(a, b), over the fitted slots."""
    return {(a, t): values[a][0] + values[t][1] - fit.kern(a, t)
            for a in fit.slots for t in fit.slots}


def latin(fit, rules):
    """The Latin letters of a system (sections 4.5.2 and 4.5.3), with
    the gauge letter's r and l equal.  The weighted pairs (the
    differential with each variable, and the extra pairs) get the least
    common weight that brings them within the threshold."""
    gauge = ord(rules.gauge_letter)
    d = ord(rules.differential)
    wanted = [(d, ord(v)) for v in rules.variables] + \
        [(ord(a), ord(b)) for a, b in rules.pairs]
    first = solve(fit, gauge=gauge)
    e0 = errors(fit, first)
    chosen = {}
    while True:
        selected = [p for p in wanted if abs(e0[p]) > rules.threshold]
        if not selected:
            break
        for weight in rules.weights:
            trial = {p: weight for p in selected}
            values = solve(fit, weights=trial, gauge=gauge)
            e = errors(fit, values)
            if all(abs(e[p]) <= rules.threshold for p in wanted):
                chosen = trial
                break
        if chosen:
            break
        wanted.remove(max(wanted, key=lambda p: abs(e0[p])))
    values = solve(fit, weights=chosen, gauge=gauge)
    return values, chosen
