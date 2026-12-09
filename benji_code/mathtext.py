"""LaTeX math in Benji's replies, as Unicode a terminal can show: $\\omega_0 = \\frac{1}{\\sqrt{LC}}$
reads ω₀ = 1/√(LC). Inline math ($...$, \\(...\\)) stays in its sentence; display math ($$...$$,
\\[...\\]) gets a line of its own. Code (fenced blocks and `inline code`) is left as it is, and so
is a $ that's money ("$5 and $10").
"""

import re

SYMBOLS = {
    # Greek
    "alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε",
    "zeta": "ζ", "eta": "η", "theta": "θ", "vartheta": "ϑ", "iota": "ι", "kappa": "κ",
    "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ", "sigma": "σ",
    "tau": "τ", "upsilon": "υ", "phi": "φ", "varphi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω",
    "Gamma": "Γ", "Delta": "Δ", "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ",
    "Upsilon": "Υ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
    # operators and relations
    "times": "×", "cdot": "·", "div": "÷", "pm": "±", "mp": "∓", "ast": "∗", "star": "⋆",
    "circ": "∘", "le": "≤", "leq": "≤", "ge": "≥", "geq": "≥", "neq": "≠", "ne": "≠",
    "approx": "≈", "sim": "∼", "simeq": "≃", "cong": "≅", "equiv": "≡", "propto": "∝",
    "ll": "≪", "gg": "≫", "in": "∈", "notin": "∉", "subset": "⊂", "subseteq": "⊆", "cup": "∪",
    "cap": "∩", "forall": "∀", "exists": "∃", "neg": "¬", "land": "∧", "lor": "∨",
    "oplus": "⊕", "otimes": "⊗", "parallel": "∥", "perp": "⊥", "angle": "∠",
    # arrows
    "to": "→", "rightarrow": "→", "leftarrow": "←", "leftrightarrow": "↔", "Rightarrow": "⇒",
    "Leftarrow": "⇐", "Leftrightarrow": "⇔", "implies": "⇒", "iff": "⇔", "mapsto": "↦",
    "uparrow": "↑", "downarrow": "↓",
    # big operators and calculus
    "sum": "Σ", "prod": "∏", "int": "∫", "iint": "∬", "oint": "∮", "partial": "∂", "nabla": "∇",
    "infty": "∞", "lim": "lim", "max": "max", "min": "min", "log": "log", "ln": "ln",
    "exp": "exp", "sin": "sin", "cos": "cos", "tan": "tan", "arctan": "arctan", "sinh": "sinh",
    "cosh": "cosh", "tanh": "tanh", "det": "det", "arg": "arg", "Re": "Re", "Im": "Im",
    # other
    "degree": "°", "hbar": "ℏ", "ell": "ℓ", "dots": "…", "ldots": "…", "cdots": "⋯",
    "vdots": "⋮", "prime": "′", "emptyset": "∅", "therefore": "∴", "because": "∵",
    "lvert": "|", "rvert": "|", "vert": "|", "lVert": "‖", "rVert": "‖", "langle": "⟨",
    "rangle": "⟩", "lfloor": "⌊", "rfloor": "⌋", "lceil": "⌈", "rceil": "⌉",
    "quad": "  ", "qquad": "    ",
}
SUPER = dict(zip("0123456789+-=()abcdefghijklmnoprstuvwxyzABDEGHIJKLMNOPRTUVWnT",
                 "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ᵃᵇᶜᵈᵉᶠᵍʰⁱʲᵏˡᵐⁿᵒᵖʳˢᵗᵘᵛʷˣʸᶻᴬᴮᴰᴱᴳᴴᴵᴶᴷᴸᴹᴺᴼᴾᴿᵀᵁⱽᵂⁿᵀ"))
SUPER.update({"∘": "°", "′": "′", "*": "*", " ": ""})
SUB = dict(zip("0123456789+-=()aehijklmnoprstuvx", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑₕᵢⱼₖₗₘₙₒₚᵣₛₜᵤᵥₓ"))
SUB[" "] = ""
ACCENTS = {"hat": "̂", "bar": "̄", "overline": "̅", "vec": "⃗", "dot": "̇",
           "ddot": "̈", "tilde": "̃"}
STYLES = ("text", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "operatorname", "textbf",
          "textit", "boldsymbol", "mathcal", "mathbb", "rm", "bf")


def _group(s, i):
    """(the argument at s[i], the index after it): {…} with its braces off, or one character
    (or one \\command)."""
    while i < len(s) and s[i] == " ":
        i += 1
    if i >= len(s):
        return "", i
    if s[i] == "{":
        depth, j = 1, i + 1
        while j < len(s) and depth:
            depth += {"{": 1, "}": -1}.get(s[j], 0)
            j += 1
        return s[i + 1:j - 1], j
    if s[i] == "\\":
        m = re.match(r"\\([A-Za-z]+|.)", s[i:])
        return m.group(0), i + len(m.group(0))
    return s[i], i + 1


def _wrap(text, single=False):
    """text, in brackets if it's more than one term (for a/b), or (single, for √) more than one
    character."""
    if single:
        return text if len(text) == 1 or re.fullmatch(r"\(.*\)", text) else f"({text})"
    return text if re.fullmatch(r"[\w.′°]+|\(.*\)|√\S+", text) else f"({text})"


# Spaced out as binary operators: a · b, not a·b (spaces after commands are dropped, as in LaTeX)
BINARY = set("×·÷±∓≤≥≠≈∼≃≅≡∝≪≫∈∉⊂⊆∪∩→←↔⇒⇐⇔↦⊕⊗∧∨∥")


def _script(text, table, mark):
    if text and all(c in table for c in text):
        return "".join(table[c] for c in text)
    if len(text) == 1 or (mark == "_" and re.fullmatch(r"\w+", text)):
        return mark + text  # V_CC: no capital subscripts in Unicode
    return f"{mark}({text})"


def convert(s):
    """One math expression's LaTeX, as Unicode."""
    out, i = [], 0
    while i < len(s):
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([A-Za-z]+|.)", s[i:])
            name, i = m.group(1), i + len(m.group(0))
            if name in ("frac", "dfrac", "tfrac"):
                top, i = _group(s, i)
                bottom, i = _group(s, i)
                below = convert(bottom)
                # 1/(2πRC), not 1/2πRC; but dV/dt and V/R stay bare
                below = f"({below})" if len(below) > 2 and not re.fullmatch(r"[\d.]+|\(.*\)|√\(.*\)", below) else _wrap(below)
                out.append(f"{_wrap(convert(top))}/{below}")
            elif name == "sqrt":
                root = ""
                if i < len(s) and s[i] == "[":
                    end = s.index("]", i) if "]" in s[i:] else len(s)
                    root, i = _script(convert(s[i + 1:end]), SUPER, "^"), end + 1
                arg, i = _group(s, i)
                out.append(f"{root}√{_wrap(convert(arg), single=True)}")
            elif name in STYLES:
                arg, i = _group(s, i)
                out.append(convert(arg))
            elif name in ACCENTS:
                arg, i = _group(s, i)
                inner = convert(arg)
                out.append(inner + ACCENTS[name] if len(inner) == 1 else f"{inner}{ACCENTS[name]}")
            elif name in ("left", "right", "big", "Big", "bigg", "Bigg", "displaystyle", "limits"):
                pass
            elif name in (",", ";", ":", " ", "!"):
                out.append("" if name == "!" else " ")
            elif name in ("{", "}", "%", "$", "&", "#", "_"):
                out.append(name)
            elif name == "\\":
                out.append("; ")
            else:
                symbol = SYMBOLS.get(name, name)
                out.append(f" {symbol} " if symbol in BINARY else symbol)
                if name.isalpha() and re.match(r" +[A-Za-z]", s[i:]):
                    i = len(s) - len(s[i:].lstrip(" "))  # \omega L: ωL, as LaTeX sets it
        elif c in "^_":
            arg, i = _group(s, i + 1)
            inner = convert(arg)
            if c == "^" and inner in ("∘", "\\circ", "o") and arg in ("\\circ", "o", "{\\circ}"):
                out.append("°")
            else:
                out.append(_script(inner, SUPER if c == "^" else SUB, c))
        elif c in "{}":
            i += 1
        elif c == "&":
            i += 1
        elif c == "~":
            out.append(" ")
            i += 1
        else:
            out.append(c)
            i += 1
    return re.sub(r"[ ]{2,}", " ", "".join(out)).strip()


_CODE = re.compile(r"(```.*?(?:```|$)|~~~.*?(?:~~~|$)|`[^`\n]*`)", re.S)
_DISPLAY = re.compile(r"\$\$(.+?)\$\$|\\\[(.+?)\\\]", re.S)
_INLINE = re.compile(r"\\\((.+?)\\\)|(?<![\\$\w])\$(?=[^\s$])([^$\n]+?)(?<=[^\s\\$])\$(?![\w$])")
_MATHY = re.compile(r"[\\^_{}=]|^[A-Za-z]$")


def _display(m):
    return "\n\n" + convert(m.group(1) or m.group(2)) + "\n\n"


def _inline(m):
    body = m.group(1) if m.group(1) is not None else m.group(2)
    if m.group(1) is None and not _MATHY.search(body):
        return m.group(0)  # $5 and $10, or other dollars
    return convert(body)


def render(text):
    """text (Markdown) with its math as Unicode; code untouched. Quick when there's no math."""
    if "$" not in text and "\\(" not in text and "\\[" not in text:
        return text
    parts = _CODE.split(text)
    for n in range(0, len(parts), 2):  # the even parts are outside code
        part = _DISPLAY.sub(_display, parts[n])
        parts[n] = _INLINE.sub(_inline, part)
    return re.sub(r"\n{3,}", "\n\n", "".join(parts))
