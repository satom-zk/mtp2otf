"""Plan the spacing and apply it to the glyphs (design document,
section 4.5)."""

from collections import defaultdict
from dataclasses import dataclass, replace

from charstring import transformed
from outline import moved
from plan.metrics import tfm_char, units
from plan.spacing import fit as fitting
from plan.spacing.ink import Gaps


@dataclass(frozen=True)
class Report:
    """What the build's tables record about the spacing."""

    rows: tuple         # (glyph, change of advance, move of outline)
    systems: tuple      # (role, fitted slots, RMS before, RMS after)
    weights: tuple      # (role, pair, weight) of the differential rule


def plan_spacing(design, sources, glyphs, codepoint_glyph):
    """Return the glyphs with the spacing applied, and a Report.

    glyphs: the plan's glyphs in order; codepoint_glyph: code point ->
    name.
    """
    rules = design.spacing
    by_name = {glyph.name: glyph for glyph in glyphs}
    by_origin = defaultdict(list)
    for glyph in glyphs:
        if glyph.origin:
            by_origin[glyph.origin].append(glyph)
    gaps = Gaps()
    sources_used = {source for source, _ in by_origin}
    roles = [design.roles[r] for r in rules.systems
             if design.roles[r].text in sources_used]
    present = {role.name for role in roles}

    def kern_of(left, right):
        """The TFM kern between two glyphs of one source, in units."""
        if not (left.origin and right.origin) or \
                left.origin[0] != right.origin[0]:
            return 0
        source = left.origin[0]
        role = design.role_of(source)
        char = tfm_char(design, sources, source, left.origin[1])
        if right.origin[1] == sources.package.skewchar(source):
            return 0
        return units(char.kerns.get(right.origin[1], 0) * role.scale)

    def text_glyph(role, slot):
        """The glyph of a slot of the role's text font; an encoded one
        if there is one."""
        found = sorted(by_origin.get((role.text, slot), ()),
                       key=lambda glyph: not glyph.codepoints)
        return found[0] if found else None

    delimiter = {name: by_name[codepoint_glyph[getattr(rules, group)]]
                 for name, group, _ in fitting.CONTEXTS}

    def make_fit(role, slots, floor=None):
        def kern(a, b):
            return kern_of(text_glyph(role, a), text_glyph(role, b))
        context_gaps = {}
        for name, _, side in fitting.CONTEXTS if floor else ():
            d = delimiter[name]
            row = {}
            for s in slots:
                g = text_glyph(role, s)
                pair = (d, g) if side == "l" else (g, d)
                row[s] = gaps.gap(*pair, kern=kern_of(*pair))
            context_gaps[name] = row
        return fitting.Fit(slots, kern, context_gaps, floor)

    def latin_floor(role):
        """The floors of the Latin letters of a role: only for the
        letters listed, after an opening or before a closing
        delimiter."""
        opening = rules.opening_floors.get(role.name, {})
        closing = rules.closing_floors.get(role.name, {})

        def floor(context, slot):
            listed = opening if context in fitting.OPENING else closing
            return listed.get(chr(slot))
        return floor

    # 1. Latin letters of each Latin role.
    letters = [ord(ch) for ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
               "abcdefghijklmnopqrstuvwxyz"]
    values, weights = {}, []
    latin_roles = [design.roles[r] for r in rules.latin if r in present]
    for role in latin_roles:
        fit = make_fit(role, letters, latin_floor(role))
        result, chosen = fitting.latin(fit, rules)
        values[role.name] = result
        weights += [(role.name, pair, w) for pair, w in chosen.items()]
    # 2. The other glyphs of every kern system.  Upright glyphs keep
    # their side bearings; their kerns are met by the other side.
    summaries = []
    for role in roles:
        latin = values.get(role.name, {})
        slots = sorted(set(latin) | set(_system_slots(
            role, design, sources, text_glyph, kern_of,
            rules.excluded_slots)))
        upright = rules.upright.get(role.name, frozenset())
        fixed = {**latin, **{s: (0, 0) for s in slots if s in upright}}
        fit = make_fit(role, slots)
        rest = fitting.solve(fit, fixed=fixed,
                             gauge=None if latin else "balance")
        values[role.name] = {**fixed, **rest}
        before = [fit.kern(a, b) for a in slots for b in slots]
        after = fitting.errors(fit, values[role.name]).values()
        summaries.append((role.name, len(slots), _rms(before), _rms(after)))

    changes = {}        # glyph name -> (change of advance, move)
    for role in roles:
        for s, (r, l) in values[role.name].items():
            if (r, l) == (0, 0):
                continue
            for source in (role.text, role.script, role.scriptscript):
                for glyph in by_origin.get((source, s), ()):
                    old = changes.get(glyph.name, (0, 0))
                    changes[glyph.name] = (old[0] + r + l, old[1] + l)
    updated = _apply(glyphs, changes)
    rows = tuple((name,) + changes[name] for name in
                 [g.name for g in glyphs if g.name in changes])
    return updated, Report(rows, tuple(summaries), tuple(weights))


def _rms(values):
    values = list(values)
    return (sum(v * v for v in values) / len(values)) ** 0.5


def _system_slots(role, design, sources, text_glyph, kern_of, excluded):
    """Slots of the text font with a kern to or from another slot of
    the font, both with glyphs (the kerns of section 4.4)."""
    slots = set()
    for a in sources.metrics[role.text].chars:
        left = text_glyph(role, a)
        if left is None:
            continue
        for b in tfm_char(design, sources, role.text, a).kerns:
            right = text_glyph(role, b)
            if right is not None and kern_of(left, right):
                slots.update((a, b))
    return sorted(slots - set(excluded))


def _apply(glyphs, changes):
    """Glyphs with their advance and outline changed; the hints, the
    accent attachment and the MathKern follow (sections 4.3, 4.5.7)."""
    result = []
    for glyph in glyphs:
        if glyph.name not in changes:
            result.append(glyph)
            continue
        advance, dx = changes[glyph.name]
        rho, lam = advance - dx, dx
        kerns = dict(glyph.math_kern or {})
        for corner, value in (("TopRight", -rho), ("BottomRight", -rho),
                              ("TopLeft", -lam), ("BottomLeft", -lam)):
            kerns[corner] = kerns.get(corner, 0) + value
        kerns = {k: v for k, v in kerns.items() if v}
        result.append(replace(
            glyph,
            advance=glyph.advance + advance,
            outline=moved(glyph.outline, dx, 0),
            program=None if glyph.program is None
            else transformed(glyph.program, 1, dx, 0),
            top_accent=None if glyph.top_accent is None
            else glyph.top_accent + dx,
            math_kern=kerns or None))
    return tuple(result)
