"""mathtext: LaTeX math in replies as Unicode."""

from benji_code.mathtext import convert, render


def test_circuit_formulas():
    assert render(r"So $\omega_0 = \frac{1}{\sqrt{LC}}$.") == "So ω₀ = 1/√(LC)."
    assert render(r"$|Z| = \sqrt{R^2 + (\omega L)^2}$") == "|Z| = √(R² + (ωL)²)"
    assert render(r"$\angle Z = 45^\circ$") == "∠Z = 45°"
    assert render(r"$V_{CC} = I_B R_B + 0.7\,\mathrm{V}$") == "V_CC = I_B R_B + 0.7 V"
    assert render(r"$R_1 \parallel R_2$ and $\tau = RC$") == "R₁ ∥ R₂ and τ = RC"


def test_fractions():
    assert convert(r"\frac{1}{2\pi RC}") == "1/(2πRC)"
    assert convert(r"\frac{dV}{dt}") == "dV/dt"
    assert convert(r"\frac{V}{R}") == "V/R"
    assert convert(r"\frac{1}{100}") == "1/100"


def test_scripts():
    assert convert(r"10^{-3}") == "10⁻³"
    assert convert(r"e^{j\omega t}") == "e^(jωt)"  # no superscript ω
    assert convert(r"x_{n+1}") == "xₙ₊₁"
    assert convert(r"\int_0^{\infty}") == "∫₀^∞"


def test_display_math_gets_its_own_paragraph():
    assert render("Transfer function:\n$$H(s) = \\frac{K}{s+1}$$\nDone.") == "Transfer function:\n\nH(s) = K/(s+1)\n\nDone."
    assert render(r"\[ \hat{x} = \bar{y} \cdot \vec{v} \]").strip() == "x\u0302 = y\u0304 · v\u20d7"


def test_dollars_and_code_are_left_alone():
    assert render("It costs $5 and $10 for two.") == "It costs $5 and $10 for two."
    assert render("Run `echo $x^2$` then \\(x^2\\).") == "Run `echo $x^2$` then x²."
    fenced = "```matlab\ny = x.^2; % $a_b$\n```"
    assert render(fenced) == fenced


def test_no_math_is_untouched():
    text = "Plain *Markdown* with a_b and 2^3."
    assert render(text) is text
