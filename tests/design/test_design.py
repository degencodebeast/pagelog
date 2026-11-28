"""pagelog.design: the stylesheet and the final words from the design export (ticket 06)."""
import hashlib
import re

import pytest

from pagelog.design import CSS, text

SOURCE = CSS.read_text()


def strip_comments(css: str) -> str:
    return re.sub(r"/\*.*?\*/", "", css, flags=re.S)


NO_COMMENTS = strip_comments(SOURCE)


def blocks(css: str) -> list[tuple[str, dict[str, str]]]:
    """Every innermost block, also those inside @media: (selector list, declarations)."""
    out = []
    for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", strip_comments(css)):
        decls = {k.strip(): v.strip() for k, _, v in
                 (d.partition(":") for d in body.split(";") if ":" in d)}
        out.append((sel.strip(), decls))
    return out


def parse(css: str) -> dict[str, dict[str, str]]:
    """Selector -> declarations, merged over all blocks in source order, so a later value
    wins as in the cascade (a narrow screen sees the @media values)."""
    out: dict[str, dict[str, str]] = {}
    for sel, decls in blocks(css):
        for s in sel.split(","):
            out.setdefault(s.strip(), {}).update(decls)
    return out


RULES = parse(SOURCE)
VARS = RULES[":root"]


def resolve(value: str, vars_: dict[str, str] = VARS) -> str:
    while (m := re.search(r"var\((--[\w-]+)\)", value)):
        value = value.replace(m.group(0), vars_[m.group(1)])
    return value


def hex_in(value: str) -> str:
    found = re.search(r"#[0-9A-Fa-f]{6}", value)
    assert found, f"no hex colour in {value!r}"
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
    """Targets that could reach another host: url() and @import with a scheme or //, any
    quoted string with a scheme or // (image-set), and any backslash escape (url(h\\74tps:)."""
    css = strip_comments(css)
    targets = re.findall(r"url\(\s*['\"]?([^'\")]*)", css, flags=re.I)
    targets += re.findall(r"@import\s+(?:url\()?\s*['\"]?([^'\")\s;]+)", css, flags=re.I)
    targets += re.findall(r"['\"]\s*([^'\"]*)", css)
    found = [t for t in targets if REMOTE.match(t.strip())]
    return found + re.findall(r"\\\S{0,8}", css)


def test_css_calls_no_other_host():
    assert remote_targets(SOURCE) == []
    assert "googleapis" not in SOURCE and "gstatic" not in SOURCE


def test_host_check_allows_own_relative_font_files():
    own = "@font-face{font-family:'Public Sans';src:url(fonts/public-sans-400.woff2) format('woff2');font-display:swap}"
    assert remote_targets(own) == []
    assert remote_targets(own.replace("fonts/", "https://cdn.example/")) != []
    assert remote_targets("@import '//fonts.example/x.css';") != []


@pytest.mark.parametrize("css", [
    ".a{background:url(h\\74tps://cdn.example/x.png)}",
    ".a{background:image-set('https://cdn.example/x.png' 1x)}",
    ".a{background:image-set(\"//cdn.example/x.png\" 1x)}",
    "@\\69mport 'x.css';",
])
def test_host_check_catches_escapes_and_quoted_hosts(css):
    assert remote_targets(css) != []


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

def pairs(rules: dict[str, dict[str, str]]):
    """(text pairs at 4.5:1, UI pairs at 3:1) as (name, fg, bg), read from merged rules."""
    v = rules[":root"]

    def c(selector: str, prop: str) -> str:
        return hex_in(resolve(rules[selector][prop], v))

    ground, paper, tint, blue, ink = (hex_in(resolve(v[k], v)) for k in
                                      ("--ground", "--paper", "--tint", "--blue", "--ink"))
    focus = c(":focus-visible", "outline")
    text_pairs = [
        ("body text on ground", c("body", "color"), c("body", "background")),
        ("text on paper", ink, paper),
        ("text on form ground", ink, c(".recheck", "background")),
        ("muted on ground", c(".muted", "color"), ground),
        ("muted on paper", c(".muted", "color"), paper),
        ("muted on form ground", c(".muted", "color"), tint),
        ("link on ground", c("a", "color"), ground),
        ("link on paper", c("a", "color"), paper),
        ("header", c(".head", "color"), c(".head", "background")),
        ("header link", c(".head a", "color"), c(".head", "background")),
        ("footer", c("footer", "color"), ground),
        ("ALERT", c(".v-alert", "color"), c(".v-alert", "background")),
        ("REVIEW", c(".v-review", "color"), c(".v-review", "background")),
        ("IGNORED", c(".v-ignored", "color"), ground),
        ("NO CHANGE", c(".v-nochange", "color"), c(".v-nochange", "background")),
        ("UNKNOWN", c(".v-unknown", "color"), c(".v-unknown", "background")),
        ("no verdict", c(".v-none", "color"), ground),
        ("replay", c(".replay", "color"), ground),
        ("cost items", c(".cost-items", "color"), ground),
        ("button", c(".recheck button", "color"), c(".recheck button", "background")),
        ("button hover", c(".recheck button", "color"), c(".recheck button:hover", "background")),
        ("input", c(".recheck input", "color"), c(".recheck input", "background")),
        ("PASS", c(".r-pass", "color"), c(".r-pass", "background")),
        ("MISMATCH", c(".r-mismatch", "color"), c(".r-mismatch", "background")),
        ("RULES CHANGED", c(".r-rules", "color"), c(".r-rules", "background")),
        ("RECORD ONLY", c(".r-record", "color"), c(".r-record", "background")),
        ("postmark on ground", c(".ring", "color"), ground),
        ("postmark on paper", c(".ring", "color"), paper),
        ("no copy hash", c(".hash.none", "color"), paper),
        ("removed line", ink, c(".diff .rem", "background")),
        ("added line", ink, c(".diff .add", "background")),
        ("command", c(".cmd", "color"), c(".cmd", "background")),
    ]
    ui_pairs = [
        ("focus ring on ground", focus, ground),
        ("focus ring on paper", focus, paper),
        ("focus ring on form ground", focus, tint),
        ("focus ring on header", c(".on-blue :focus-visible", "outline-color"), blue),
        ("input border", c(".recheck input", "border"), paper),
        ("button on form ground", c(".recheck button", "background"), tint),
        ("empty postmark ring", c(".ring-none", "border"), ground),
        ("match rule", c(".match", "border-left"), ground),
        ("no match rule", c(".match.no", "border-left-color"), ground),
    ]
    return text_pairs, ui_pairs


def contrast_failures(css: str) -> list[str]:
    text_pairs, ui_pairs = pairs(parse(css))
    return ([n for n, fg, bg in text_pairs if ratio(fg, bg) < 4.5]
            + [n for n, fg, bg in ui_pairs if ratio(fg, bg) < 3])


TEXT_PAIRS, UI_PAIRS = pairs(RULES)


@pytest.mark.parametrize("name,fg,bg", TEXT_PAIRS, ids=[p[0] for p in TEXT_PAIRS])
def test_text_contrast_aa(name, fg, bg):
    assert ratio(fg, bg) >= 4.5, f"{name}: {fg} on {bg} is {ratio(fg, bg):.2f}"


@pytest.mark.parametrize("name,fg,bg", UI_PAIRS, ids=[p[0] for p in UI_PAIRS])
def test_ui_contrast_aa(name, fg, bg):
    assert ratio(fg, bg) >= 3, f"{name}: {fg} on {bg} is {ratio(fg, bg):.2f}"


def test_a_later_override_counts_for_contrast():
    assert contrast_failures(SOURCE) == []
    assert "muted on ground" in contrast_failures(SOURCE + "\n.muted{color:#BBBBBB}\n")
    assert "button" in contrast_failures(
        SOURCE + "\n@media (max-width:400px){.recheck button{background:#9DB1E0}}\n")


# --- keyboard focus --------------------------------------------------------------------

def outline_removals(css: str) -> list[str]:
    """Selectors of any block (also inside @media) that hide an outline."""
    hidden = re.compile(r"(none|0[a-z%]*|transparent|hidden)\b.*|.*\b(transparent|none)\b.*")
    bad = []
    for sel, decls in blocks(css):
        for k, v in decls.items():
            v = v.replace("!important", "").strip()
            if k in ("outline", "outline-style", "outline-color") and hidden.fullmatch(v):
                bad.append(sel)
            if k == "outline-width" and re.fullmatch(r"0[a-z%]*", v):
                bad.append(sel)
            if k == "outline" and re.match(r"0[a-z%]*\b", v):
                bad.append(sel)
    return bad


def test_links_and_buttons_show_focus():
    focus = RULES[":focus-visible"]
    outline = resolve(focus["outline"])
    width = re.match(r"(\d+(?:\.\d+)?)px\s+solid", outline)
    assert width and float(width.group(1)) >= 2, outline
    assert resolve(focus["outline-offset"]) == "2px"
    # The bare :focus-visible rule covers every link and button; nothing turns it off.
    assert outline_removals(SOURCE) == []


@pytest.mark.parametrize("extra", [
    "a{outline:none}", "a{outline:0}", "a{outline:0px}", "a{outline:0 solid red}",
    "a{outline-width:0}", "a{outline-color:transparent}", "a{outline:3px solid transparent}",
    "a{outline-style:none}", "@media (max-width:860px){a:focus-visible{outline:none}}",
])
def test_focus_removal_is_caught(extra):
    assert outline_removals(SOURCE + "\n" + extra + "\n") != []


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


def test_verify_page_words_match_the_export():
    p = text.PAGE
    # verify-pass-package.html: the injection-flag row; every /verify page: the key scan line.
    assert p["injection_row"]["one"].format(count=1, text="ignore previous") == \
        '1 line flagged: "ignore previous"'
    assert p["injection_row"]["many"].format(count=3, text="x") == '3 lines flagged: "x"'
    assert p["key_scan"].format(result=p["key_scan_clean"], patterns=0, logins=0) == \
        "Key scan: no known key pattern found (0 key patterns, 0 login files)"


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
        line(m, "cost_items", total="0.0023",
             items="Apify 0.0020 for 1 read, OpenRouter score 0.0003"),
        line(m, "recheck", public_url=url, receipt_id="sample-cloud-pricing/20261127T080011Z"),
    ]
    assert alert == [
        "Pagelog ALERT: sample-cloud pricing changed.",
        'Changed: "$0.40 per million executions" is now "$0.50 per million executions".',
        "Why: number rule (price)",
        "Hash: 9b17e4d0a6c25f38. The receipt holds the same hash.",
        "Cost: USD 0.0023. Apify 0.0020 for 1 read, OpenRouter score 0.0003.",
        "Re-check: <public URL>/verify/sample-cloud-pricing/20261127T080011Z",
    ]
    unknown = [
        line(m, "head_unknown", watch="sample-docs limits"),
        line(m, "reason", reason="the fetch returned a redirect, which Pagelog does not follow"),
        m["no_hash"],
        line(m, "cost_items", total="0.0020", items="Apify 0.0020 for 1 read"),
    ]
    assert unknown == [
        "Pagelog UNKNOWN: sample-docs limits. Pagelog could not read it, so this is not a change.",
        "Why: the fetch returned a redirect, which Pagelog does not follow",
        "Hash: none, no copy saved.",
        "Cost: USD 0.0020. Apify 0.0020 for 1 read.",
    ]
    card = [
        f["replay"],
        line(f, "suspect", name="@sample/dates", bad="2.4.1"),
        line(f, "rules_fired", rules="adds a dependency, b 1.0, and an install script that runs "
             "when the package installs"),
        line(f, "agent_found", found="no advisory at OSV for 2.4.1"),
        f["stopped_early"],
        line(f, "your_repo", exposure=text.EXPOSURE["range allows"].format(v="2.4.1") + " "
             + text.EXPOSURE["lockfile pins good"].format(v="2.4.0")),
        line(f, "fix", good="2.4.0"),
        line(f, "refused_layers", count=1, layers="our_allow_list"),
        # Item names the release path writes (release/flow.py, release/agent.py).
        line(m, "cost_items", total="0.0068",
             items="Apify 0.0040 for 2 reads, the Anthropic agent 0.0028"),
    ]
    assert card == [
        "REPLAY of a saved record, not a live check.",
        "Pagelog ALERT: @sample/dates 2.4.1 looks wrong.",
        "It adds a dependency, b 1.0, and an install script that runs when the package installs.",
        "The agent found: no advisory at OSV for 2.4.1",
        "The agent stopped at its cost cap.",
        "Your package.json accepts 2.4.1. Your lockfile still holds 2.4.0, so nothing has "
        "changed yet.",
        "Fix: pin it to 2.4.0, the last good version. Approve opens the PR.",
        "Blocked calls: 1, our_allow_list",
        "Cost: USD 0.0068. Apify 0.0040 for 2 reads, the Anthropic agent 0.0028.",
    ]
    assert line(text.REPLY, "approved", pr_url="<PR link>") == \
        "Pin PR opened: <PR link>. Review and merge it on GitHub."
    assert text.REPLY["declined"] == "Declined. Pagelog opened no PR."


def test_cost_names_by_exact_item():
    assert text.cost_name("apify npm record") == "Apify npm record"
    assert text.cost_name("apify npm_record") == "Apify npm record"
    assert text.cost_name("apify release_page") == "Apify release page"
    assert text.cost_name("apify something new") == "apify something new"


@pytest.mark.parametrize("what,name", [
    ("", "item"), (None, "item"), ("   ", "item"), (42, "42"),
    ("anthropic refund", "anthropic refund"),
    ("anthropic claude-haiku-5-5 (900 in, 120 out)", "Anthropic agent"),
])
def test_cost_name_never_empty_never_raises(what, name):
    assert text.cost_name(what) == name
