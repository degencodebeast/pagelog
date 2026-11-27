"""pagelog.design: the stylesheet and the final words from the design export (ticket 06)."""
import hashlib
import re

import pytest

from pagelog.design import CSS, text

SOURCE = CSS.read_text()
NO_COMMENTS = re.sub(r"/\*.*?\*/", "", SOURCE, flags=re.S)


def rules() -> dict[str, dict[str, str]]:
    """Selector -> declarations. Innermost blocks only, so rules inside @media count too;
    the first rule for a selector wins (the media rules change no colour)."""
    out: dict[str, dict[str, str]] = {}
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", NO_COMMENTS):
        decls = dict((k.strip(), v.strip()) for k, _, v in
                     (d.partition(":") for d in body.split(";") if ":" in d))
        for s in sel.split(","):
            out.setdefault(s.strip(), decls)
    return out


RULES = rules()
VARS = {k.strip(): v.strip() for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", NO_COMMENTS)
        if sel.strip() == ":root"
        for k, _, v in (d.partition(":") for d in body.split(";") if ":" in d)}


def resolve(value: str) -> str:
    while (m := re.search(r"var\((--[\w-]+)\)", value)):
        value = value.replace(m.group(0), VARS[m.group(1)])
    return value


def colour(selector: str, prop: str) -> str:
    value = resolve(RULES[selector][prop])
    found = re.search(r"#[0-9A-Fa-f]{6}", value)
    assert found, f"{selector} {prop}: no hex colour in {value!r}"
    return found.group(0)


def luminance(hex_: str) -> float:
    c = [int(hex_[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    c = [x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in c]
    return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]


def ratio(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


# --- no outside host -------------------------------------------------------------------

REMOTE = re.compile(r"([a-z][a-z0-9+.-]*:|//)", re.I)


def remote_targets(css: str) -> list[str]:
    """Targets of url() and @import that name a scheme or another host."""
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    targets = re.findall(r"url\(\s*['\"]?([^'\")]*)", css, flags=re.I)
    targets += re.findall(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", css, flags=re.I)
    return [t for t in targets if REMOTE.match(t.strip())]


def test_css_calls_no_other_host():
    assert remote_targets(SOURCE) == []
    assert "googleapis" not in SOURCE and "gstatic" not in SOURCE


def test_host_check_allows_own_relative_font_files():
    own = "@font-face{font-family:'Public Sans';src:url(fonts/public-sans-400.woff2) format('woff2');font-display:swap}"
    assert remote_targets(own) == []
    assert remote_targets(own.replace("fonts/", "https://cdn.example/")) != []
    assert remote_targets("@import '//fonts.example/x.css';") != []


def test_fonts_named_in_one_block_with_system_fallback():
    blocks = [sel for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", NO_COMMENTS)
              if re.search(r"--font-[\w-]+\s*:", body)]
    assert len(blocks) == 1
    for name, fallback in (("--font-display", "sans-serif"), ("--font-body", "sans-serif"),
                           ("--font-mono", "monospace")):
        assert VARS[name].endswith(fallback)
    for sel, decls in RULES.items():
        for k, v in decls.items():
            if sel != "@font-face" and not k.startswith("--font-") and re.search(r"Bricolage|Public Sans|JetBrains", v):
                pytest.fail(f"{sel} names a font outside the font block")


FONTS = CSS.parent / "static" / "fonts"
FACES = re.findall(r"@font-face\{([^{}]*)\}", NO_COMMENTS)


def test_every_font_face_is_a_relative_woff2_that_exists():
    assert len(FACES) == 7
    for face in FACES:
        assert "font-display:swap" in face and "font-style:normal" in face
        src = re.search(r"src:url\(([^)]+)\) format\(\"woff2\"\)", face)
        assert src and not REMOTE.match(src.group(1)), face
        path = CSS.parent / src.group(1)
        assert path.is_file() and path.read_bytes()[:4] == b"wOF2", src.group(1)
        family = re.search(r"font-family:'([^']+)'", face).group(1)
        assert any(VARS[v].startswith(f"'{family}',") for v in
                   ("--font-display", "--font-body", "--font-mono")), family


def test_font_files_match_sha256sums():
    sums = dict(reversed(line.split()) for line in (FONTS / "SHA256SUMS").read_text().splitlines())
    woff2 = sorted(p.name for p in FONTS.glob("*.woff2"))
    assert sorted(sums) == woff2 and len(woff2) == 7
    for name, digest in sums.items():
        assert hashlib.sha256((FONTS / name).read_bytes()).hexdigest() == digest, name


def test_no_script_and_no_dash():
    for s in (SOURCE, CSS.with_name("text.py").read_text()):
        assert "—" not in s and "–" not in s
    assert "expression(" not in SOURCE and "javascript:" not in SOURCE.lower()


# --- contrast (WCAG AA): 4.5 body text, 3 large text and UI ----------------------------

GROUND, PAPER, TINT, BLUE = VARS["--ground"], VARS["--paper"], VARS["--tint"], VARS["--blue"]
TEXT_PAIRS = [
    ("body text on ground", colour("body", "color"), colour("body", "background")),
    ("text on paper", VARS["--ink"], PAPER),
    ("text on form ground", VARS["--ink"], colour(".recheck", "background")),
    ("muted on ground", colour(".muted", "color"), GROUND),
    ("muted on paper", colour(".muted", "color"), PAPER),
    ("muted on form ground", colour(".muted", "color"), TINT),
    ("link on ground", colour("a", "color"), GROUND),
    ("link on paper", colour("a", "color"), PAPER),
    ("header", colour(".head", "color"), colour(".head", "background")),
    ("header link", colour(".head a", "color"), colour(".head", "background")),
    ("footer", colour("footer", "color"), GROUND),
    ("ALERT", colour(".v-alert", "color"), colour(".v-alert", "background")),
    ("REVIEW", colour(".v-review", "color"), colour(".v-review", "background")),
    ("IGNORED", colour(".v-ignored", "color"), GROUND),
    ("NO CHANGE", colour(".v-nochange", "color"), colour(".v-nochange", "background")),
    ("UNKNOWN", colour(".v-unknown", "color"), colour(".v-unknown", "background")),
    ("no verdict", colour(".v-none", "color"), GROUND),
    ("replay", colour(".replay", "color"), GROUND),
    ("cost items", colour(".cost-items", "color"), GROUND),
    ("button", colour(".recheck button", "color"), colour(".recheck button", "background")),
    ("button hover", colour(".recheck button", "color"),
     colour(".recheck button:hover", "background")),
    ("input", colour(".recheck input", "color"), colour(".recheck input", "background")),
    ("PASS", colour(".r-pass", "color"), colour(".r-pass", "background")),
    ("MISMATCH", colour(".r-mismatch", "color"), colour(".r-mismatch", "background")),
    ("RULES CHANGED", colour(".r-rules", "color"), colour(".r-rules", "background")),
    ("RECORD ONLY", colour(".r-record", "color"), colour(".r-record", "background")),
    ("postmark on ground", colour(".ring", "color"), GROUND),
    ("postmark on paper", colour(".ring", "color"), PAPER),
    ("no copy hash", colour(".hash.none", "color"), PAPER),
    ("removed line", VARS["--ink"], colour(".diff .rem", "background")),
    ("added line", VARS["--ink"], colour(".diff .add", "background")),
    ("command", colour(".cmd", "color"), colour(".cmd", "background")),
]
FOCUS = colour(":focus-visible", "outline")
UI_PAIRS = [
    ("focus ring on ground", FOCUS, GROUND),
    ("focus ring on paper", FOCUS, PAPER),
    ("focus ring on form ground", FOCUS, TINT),
    ("focus ring on header", colour(".on-blue :focus-visible", "outline-color"), BLUE),
    ("input border", colour(".recheck input", "border"), PAPER),
    ("button on form ground", colour(".recheck button", "background"), TINT),
    ("empty postmark ring", colour(".ring-none", "border"), GROUND),
    ("match rule", colour(".match", "border-left"), GROUND),
    ("no match rule", colour(".match.no", "border-left-color"), GROUND),
]


@pytest.mark.parametrize("name,fg,bg", TEXT_PAIRS, ids=[p[0] for p in TEXT_PAIRS])
def test_text_contrast_aa(name, fg, bg):
    assert ratio(fg, bg) >= 4.5, f"{name}: {fg} on {bg} is {ratio(fg, bg):.2f}"


@pytest.mark.parametrize("name,fg,bg", UI_PAIRS, ids=[p[0] for p in UI_PAIRS])
def test_ui_contrast_aa(name, fg, bg):
    assert ratio(fg, bg) >= 3, f"{name}: {fg} on {bg} is {ratio(fg, bg):.2f}"


# --- keyboard focus --------------------------------------------------------------------

def test_links_and_buttons_show_focus():
    outline = resolve(RULES[":focus-visible"]["outline"])
    width = re.match(r"(\d+(?:\.\d+)?)px\s+solid", outline)
    assert width and float(width.group(1)) >= 2, outline
    assert resolve(RULES[":focus-visible"]["outline-offset"]) == "2px"
    # The bare :focus-visible rule covers every link and button; nothing turns it off.
    for sel, decls in RULES.items():
        for k, v in decls.items():
            if k.startswith("outline") and re.fullmatch(r"(none|0)(\s.*)?", v):
                pytest.fail(f"{sel} removes the focus outline")


# --- the words the templates need ------------------------------------------------------

def test_text_has_every_line_the_templates_need():
    # Every line pagelog/alert/templates.py builds for an alert and a fix card.
    assert set(text.MESSAGE) >= {"head", "page", "reason", "changed", "removed", "added",
                                 "more", "rule", "hash", "no_hash", "cost", "cost_items",
                                 "cost_unknown", "recheck"}
    assert set(text.FIX_CARD) >= {"replay", "suspect", "rules_fired", "agent_found",
                                  "stopped_early", "your_repo", "fix", "refused",
                                  "refused_layers"}
    assert set(text.BUTTONS) == {"approve", "decline"}
    assert set(text.REPLY) == {"approved", "declined"}
    assert set(text.EMPTY) == {"rule", "rules_fired", "found", "exposure"}
    every = {**text.MESSAGE, **text.FIX_CARD}
    for order in (text.ALERT_ORDER, text.UNKNOWN_ORDER, text.FIX_CARD_ORDER):
        assert set(order) <= set(every)


def test_text_has_every_word_the_pages_need():
    assert set(text.PAGE) >= {
        "sentence", "video", "video_coming", "receipts", "receipts_empty", "columns",
        "form_title", "form_label", "form_button", "form_help", "claims_title", "claims",
        "footer", "sample", "PASS", "PASS_package", "MISMATCH", "RULES CHANGED", "today",
        "RECORD ONLY", "no_refusals", "key_scan", "laptop_cmd",
        "400_title", "400_body", "404_title", "404_body", "429_title", "429_body"}
    assert len(text.PAGE["claims"]) == 5


def line(table, key, **kw):
    return table[key].format(**kw)


def test_sample_messages_match_the_export():
    m, f = text.MESSAGE, text.FIX_CARD
    url = "<public URL>"
    alert = [
        line(m, "head", verdict="ALERT", watch="sample-cloud pricing"),
        line(m, "changed", removed="$0.40 per million executions",
             added="$0.50 per million executions", more=""),
        line(m, "rule", rule="number rule (price)"),
        line(m, "hash", prefix="9b17e4d0a6c25f38"),
        line(m, "cost_items", total="0.0023", items=", ".join(
            [f"{text.cost_name('apify fetch')} 0.0020", f"{text.cost_name('scorer')} 0.0003"])),
        line(m, "recheck", public_url=url, receipt_id="sample-cloud-pricing/20261127T080011Z"),
    ]
    assert alert == [
        "ALERT: sample-cloud pricing",
        "Changed: $0.40 per million executions to $0.50 per million executions",
        "Rule: number rule (price)",
        "Hash: 9b17e4d0a6c25f38 (first 16 hex of the copy's SHA-256)",
        "Cost: USD 0.0023 (Apify fetch 0.0020, OpenRouter score 0.0003)",
        "Re-check: <public URL>/verify/sample-cloud-pricing/20261127T080011Z",
    ]
    unknown = [
        line(m, "head", verdict="UNKNOWN", watch="sample-docs limits"),
        line(m, "reason", reason="the fetch returned a redirect, which Pagelog does not follow"),
        m["no_hash"],
        line(m, "cost_items", total="0.0020", items="Apify fetch 0.0020"),
    ]
    assert unknown == [
        "UNKNOWN: sample-docs limits",
        "Reason: the fetch returned a redirect, which Pagelog does not follow",
        "Hash: no copy",
        "Cost: USD 0.0020 (Apify fetch 0.0020)",
    ]
    card = [
        f["replay"],
        line(f, "suspect", name="@sample/dates", bad="2.4.1"),
        line(f, "rules_fired", rules="new dependency, new install script, no matching tag"),
        line(f, "agent_found", found="no advisory at OSV for 2.4.1"),
        f["stopped_early"],
        line(f, "your_repo", exposure="range exposed, lockfile safe"),
        line(f, "fix", name="@sample/dates", good="2.4.0"),
        line(f, "refused_layers", count=1, layers="our_allow_list"),
        line(m, "cost_items", total="0.0068", items=", ".join(
            [f"{text.cost_name('apify fetch')} 0.0040",
             f"{text.cost_name('anthropic claude-haiku-5-5 (900 in, 120 out)')} 0.0028"])),
    ]
    assert card == [
        "Replay of a saved record",
        "Suspect release: @sample/dates 2.4.1",
        "Rules fired: new dependency, new install script, no matching tag",
        "Agent found: no advisory at OSV for 2.4.1",
        "Agent stopped early at its cost cap; findings so far are above",
        "Your repo: range exposed, lockfile safe",
        "Fix: pin @sample/dates to 2.4.0 (last good version)",
        "Refused calls: 1 (our_allow_list)",
        # "Apify fetch" on every surface (controller rule), not the export card's "fetches".
        "Cost: USD 0.0068 (Apify fetch 0.0040, Anthropic agent 0.0028)",
    ]
    assert line(text.REPLY, "approved", pr_url="<PR link>") == "Pin PR opened: <PR link>"
    assert text.REPLY["declined"] == "Declined. No PR opened."


def test_cost_names_by_exact_item():
    assert text.cost_name("apify npm record") == "Apify npm record"
    assert text.cost_name("apify npm_record") == "Apify npm record"
    assert text.cost_name("apify release_page") == "Apify release page"
    assert text.cost_name("apify something new") == "apify something new"
