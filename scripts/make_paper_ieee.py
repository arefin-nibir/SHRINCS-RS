"""Build the IEEE TDSC version of the paper from paper/main.tex, following the IEEE templates that the IEEE
Template Selector gives for TDSC (bare_jrnl_new_sample4.tex and the IEEE Transactions Word template).

    python scripts/make_paper_ieee.py

Outputs
  paper/main_ieee.tex          IEEEtran [letterpaper,journal] LaTeX source, same body as main.tex
  paper/paper_ieee.docx        Word version in the IEEE Transactions template layout (two 3.5-in columns, Roman
                               section and table numbers, unnumbered first-page footnote), native Word (OMML)
                               equations, numbered IEEE references (pandoc + citeproc + ieee.csl)
  paper/paper_ieee_submission.docx  same content in TDSC's review format (single column, double-spaced, 12 pt)
  paper_ieee_overleaf.zip      LaTeX bundle for Overleaf (needs IEEEtran.cls / IEEEtran.bst, included)

main.tex stays the single source: every change to the body there flows into both outputs.
"""

from __future__ import annotations

import copy
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAPER = ROOT / "paper"
IEEE = PAPER / "ieee"
TEMPLATE = ROOT / "journal" / "tdsc" / "IEEEtran"
NUMBER_FILES = ("numbers.tex", "numbers_ext.tex", "numbers_rev.tex", "numbers_type.tex", "numbers_univ.tex", "numbers_bt.tex",
                "numbers_hbs.tex")

TITLE = "Reuse-Shaped Merkle Trees for Stateful Hash-Based Signatures on Blockchains"

# IEEE: one paragraph, at most 250 words, no equations, references or footnotes.
ABSTRACT = r"""Post-quantum signatures are an order of magnitude larger than the
elliptic-curve signatures blockchains use today, and every node stores every
byte indefinitely. For stateful hash-based schemes such as SHRINCS (Shrunken
SPHINCS), proposed for Bitcoin, a signature's size depends on the shape of the key's Merkle tree
and on how often the key is reused. We measure key reuse over four years of
Bitcoin and Ethereum data: most keys sign once, yet up to two-fifths of
signatures come from keys used more than a thousand times. We show that the
optimal shape is a Huffman tree over the reuse survival function, whose mean
depth is the entropy of that function plus a Kullback--Leibler divergence.
Trained on the month before each of four disjoint test years, these trees save
\btcBtFalconLo--\btcBtFalconHi\% against Falcon-512 and
\btcBtBXLo--\btcBtBXHi\% against the best prescribed shape, and a tree that is
never refitted loses at most \btcBtAgingMax\% years later. Because the survival
function is always non-increasing, a universal Elias-delta tree needs no data
at all, has a provable bound for every reuse distribution and stays within
3\% of trained trees. All shapes run on the unmodified reference verifier of the
draft SHRINCS standard."""

# IEEE template: keywords in alphabetical order.
KEYWORDS = ("Bitcoin, blockchains, digital signatures, Ethereum, hash-based signatures, Huffman coding, key reuse, "
            "Merkle trees, post-quantum cryptography")

# IEEE template: the unnumbered first-page footnote carries funding, corresponding author and affiliations
# (the submission date in it is filled in by IEEE).
# Author details (names, e-mail addresses, affiliation, funding, biographies, photograph) are personal data and live
# in paper/ieee/authors.json, which is git-ignored; without it the build uses placeholders.
def _load_authors() -> dict:
    import json
    p = IEEE / "authors.json"
    if p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    return {"authors": [{"name": r"\todo{Author name}", "email": r"\todo{email}"}],
            "affiliation": r"\todo{Department, Institution, City, Postal code, Country}",
            "corresponding": r"\todo{Author name}", "running_head_surname": r"\todo{Author surname}",
            "funding": r"\todo{Funding statement}", "photo": None, "bios": {}}


_A = _load_authors()
AUTHORS = tuple(a["name"] for a in _A["authors"])
AUTHOR_LINE = (", ".join(AUTHORS[:-1]) + ", and " + AUTHORS[-1]) if len(AUTHORS) > 1 else AUTHORS[0]
SURNAME = _A["running_head_surname"]
FUNDING_NOTE = f"{_A['funding']} (Corresponding author: {_A['corresponding']}.)"
AUTHOR_NOTE = (f"{AUTHOR_LINE} {'are' if len(AUTHORS) > 1 else 'is'} with {_A['affiliation']} (e-mail: "
               + "; ".join(a["email"] for a in _A["authors"]) + ").")

# IEEE template: acknowledgments of people and the AI-use disclosure; funding goes in the first footnote.
ACK = ("The authors used Claude (Anthropic), a generative AI assistant, through Claude Code with Claude Opus "
       "models, and the level of use was substantial. In Sections III to V and the supplementary material it "
       "wrote and debugged the analysis, benchmark and verification code and the BigQuery queries, and ran the "
       "experiments under the authors' direction; in Section IV it drafted the proofs; and it drafted and "
       "revised the text of all sections, the tables, the figures and the reference list. The authors defined "
       "the research questions, collected the blockchain data, reviewed the code, checked the proofs and every "
       "reported result, and take full responsibility for the content of this article.")

# Biographies (IEEE template: the name is printed in bold before the text; 1 x 1.25 in photograph)
_PHOTOS = _A.get("photos") or ({AUTHORS[0]: _A["photo"]} if _A.get("photo") else {})
# (name, biography text or None, 1 x 1.25 in portrait path or None); photographs stay local
BIOS = tuple((name, _A["bios"].get(name), IEEE / _PHOTOS[name] if name in _PHOTOS else None) for name in AUTHORS)
BIO_PHOTOS = [ph for _, _, ph in BIOS if ph]
NO_BIO = "photograph and biography not available at the time of publication."


def roman(n: int) -> str:
    out = ""
    for v, s in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out += s
            n -= v
    return out


# British -> American spelling (IEEE uses American English).
SPELLING = [
    (r"authoris", "authoriz"), (r"generalis", "generaliz"), (r"minimis", "minimiz"), (r"normalis", "normaliz"),
    (r"optimis", "optimiz"), (r"standardis", "standardiz"), (r"randomiser", "randomizer"),
    (r"regulariser", "regularizer"), (r"summaris", "summariz"), (r"behaviour", "behavior"), (r"favour", "favor"),
    (r"modelling", "modeling"), (r"modelled", "modeled"), (r"licence", "license"),
]


# ----------------------------------------------------------------------------------------------- helpers
def matching_brace(s: str, i: int) -> int:
    """Index of the '}' matching the '{' at s[i]."""
    assert s[i] == "{", s[i:i + 30]
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "\\":
            continue
        if s[j] == "{" and (j == 0 or s[j - 1] != "\\"):
            depth += 1
        elif s[j] == "}" and s[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return j
    raise ValueError("unbalanced braces")


def american(s: str) -> str:
    for a, b in SPELLING:
        s = re.sub(a, b, s)
        s = re.sub(a.capitalize(), b.capitalize(), s)
    s = s.replace(r"e.g.\ ", "e.g., ").replace(r"i.e.\ ", "i.e., ")
    return s


def ncols(spec: str) -> int:
    return len(re.findall(r"[lrc]", spec))


# ------------------------------------------------------------------------------------------ common body
def ieee_body() -> str:
    src = (PAPER / "main.tex").read_text(encoding="utf-8")
    body = src.split(r"\end{frontmatter}", 1)[1].split(r"\bibliographystyle", 1)[0]
    body = american(body)
    body = body.replace(r"\citep{", r"\cite{")
    body = body.replace(r"\citet{moffat1995}", r"Moffat and Katajainen~\cite{moffat1995}")
    body = body.replace(r"\begin{proof}", r"\begin{IEEEproof}").replace(r"\end{proof}", r"\end{IEEEproof}")

    # every display equation is numbered (IEEE)
    n = iter(("eq:survival", "eq:meandepth", "eq:universal"))
    body = re.sub(r"\\\[(.*?)\\\]", lambda m: "\\begin{equation}" + m.group(1).rstrip() + "\n\\label{" + next(n)
                  + "}\n\\end{equation}", body, flags=re.S)

    # floats: wide figures and tables with more than five columns span both columns
    def fig(m):
        block = m.group(0)
        if r"width=\textwidth" in block:
            return block.replace(r"\begin{figure}", r"\begin{figure*}").replace(r"\end{figure}", r"\end{figure*}")
        return re.sub(r"width=[0-9.]*\\textwidth", r"width=\\columnwidth", block)

    body = re.sub(r"\\begin\{figure\}.*?\\end\{figure\}", fig, body, flags=re.S)

    def tab(m):
        # every table spans both columns: the narrow ones have long row labels that overflow a 3.5-in column;
        # table text in \footnotesize, the IEEEtran default for tables
        block = m.group(0).replace(r"\centering\small", r"\centering\footnotesize")
        return block.replace(r"\begin{table}", r"\begin{table*}").replace(r"\end{table}", r"\end{table*}")

    body = re.sub(r"\\begin\{table\}.*?\\end\{table\}", tab, body, flags=re.S)

    body = body.replace("% =====================================================================\n", "")
    eq_old = re.search(r"s\(d\) \\;=\\; \\underbrace.*?\\label\{eq:size\}", body, flags=re.S).group(0)
    eq_new = ("s(d) = 1 + 16 + \\lceil \\min(64,d)/8 \\rceil + (2 + 512) + 16d\n"
              "\\label{eq:size}")
    body = body.replace(eq_old, eq_new)
    body = body.replace("\\end{equation}\nwhich reproduces the draft's",
                        "\\end{equation}\nbytes: one height byte, a 16-byte randomizer, the leaf index, the "
                        "WOTS+C signature ($2 + 512$ bytes) and $d$ authentication-path hashes of 16 bytes. This "
                        "reproduces the draft's")
    body = body.replace("\\section{Introduction}\n\\label{sec:intro}\n\nBitcoin and",
                        "\\section{Introduction}\n\\label{sec:intro}\n\n\\IEEEPARstart{B}{itcoin} and")
    # Data availability becomes an unnumbered section before the acknowledgments
    body = body.replace(r"\section*{Data and code availability}", r"\section*{Data Availability}")
    return body.strip() + "\n"


# --------------------------------------------------------------------------------- supplementary material
# TDSC includes 12 double-column pages (references and biographies included); secondary analyses go to a
# separate, peer-reviewed supplement. main.tex marks them: %SUPP-BEGIN ... %SUPP-END blocks move to the
# supplement, "%MAIN: " lines appear only in the main paper and "%SUPP: " lines only in the supplement.
SUPP_KIND = {"section": "Section", "subsection": "Section", "table": "Table", "figure": "Fig."}


def _uncomment(text: str, keep: str, drop: str) -> str:
    text = re.sub(rf"^{drop} ?.*\n", "", text, flags=re.M)
    return re.sub(rf"^{keep} ?", "", text, flags=re.M)


def supp_labels(supp: str) -> dict[str, tuple[str, str]]:
    labels, cnt, last = {}, {"section": 0, "table": 0, "figure": 0}, None
    tok = re.compile(r"\\section\{|\\begin\{(table|figure)\*?\}|\\label\{([^}]*)\}")
    for m in tok.finditer(supp):
        if m.group(0) == r"\section{":
            cnt["section"] += 1
            last = ("section", f"S{cnt['section']}")
        elif m.group(1):
            cnt[m.group(1)] += 1
            last = (m.group(1), f"S{cnt[m.group(1)]}")
        else:
            labels[m.group(2)] = last
    return labels


def _join(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else ", ".join(parts[:-1]) + " and " + parts[-1]


def split_supplement(body: str) -> tuple[str, str]:
    blocks = re.findall(r"^%SUPP-BEGIN\n(.*?)^%SUPP-END\n", body, flags=re.S | re.M)
    main = re.sub(r"^%SUPP-BEGIN\n.*?^%SUPP-END\n", "", body, flags=re.S | re.M)
    main = _uncomment(main, "%MAIN:", "%SUPP:")
    supp = _uncomment("\n".join(blocks), "%SUPP:", "%MAIN:")
    supp = supp.replace(r"\subsection{", r"\section{")
    s_lab = supp_labels(supp)
    m_lab = number_labels(main)

    def in_main(m):  # references from the main paper into the supplement
        keys = [k.strip() for k in m.group(2).split(",")]
        if not any(k in s_lab for k in keys):
            return m.group(0)
        assert all(k in s_lab for k in keys), keys
        return "Supplementary " + _join([f"{SUPP_KIND[s_lab[k][0]]}~{s_lab[k][1]}" for k in keys])

    def in_supp(m):  # references from the supplement into the main paper
        keys = [k.strip() for k in m.group(2).split(",")]
        if all(k in s_lab for k in keys):
            return m.group(0)
        assert not any(k in s_lab for k in keys), keys
        return _join([ref_text(m_lab[k]) for k in keys])

    main = re.sub(r"\\(cref|Cref)\{([^}]*)\}", in_main, main)
    supp = re.sub(r"\\(cref|Cref)\{([^}]*)\}", in_supp, supp)
    missing = [k for k in re.findall(r"\\[cC]ref\{([^}]*)\}", main) for k in k.split(",") if k.strip() not in m_lab]
    assert not missing, f"unresolved references in the main paper: {missing}"
    return main, supp.strip() + "\n"


def write_supplement(main_tex: Path, supp: str) -> Path:
    src = main_tex.read_text(encoding="utf-8")
    preamble = src.split(r"\begin{document}", 1)[0].replace(
        "% Generated from main.tex", "% Supplementary material. Generated from main.tex")
    preamble += ("\\renewcommand{\\thesection}{S\\arabic{section}}\n"
                 "\\renewcommand{\\thetable}{S\\arabic{table}}\n"
                 "\\renewcommand{\\thefigure}{S\\arabic{figure}}\n")
    supp = re.sub(r"\\texttt\{(scripts/[^}]*)\}", lambda m: r"\path{" + m.group(1).replace(r"\_", "_") + "}", supp)
    authors = AUTHOR_LINE.replace(" ", "~").replace(",~", ", ").replace("~and~", " and ")
    tex = (preamble + "\\begin{document}\n\n"
           f"\\title{{Supplementary Material for\\\\ ``{TITLE}''}}\n\n\\author{{{authors}}}\n\n"
           "\\markboth{IEEE Transactions on Dependable and Secure Computing}%\n"
           f"{{{SURNAME} \\MakeLowercase{{\\textit{{et al.}}}}: Supplementary Material}}\n\n\\maketitle\n\n"
           "This supplement reports the secondary analyses of the paper, which the paper summarizes in its "
           "section ``Further analyses''. Sections, tables and figures numbered with the prefix~S belong to this "
           "supplement; all other numbers refer to the main paper.\n\n"
           + supp + "\n\\bibliographystyle{IEEEtran}\n\\bibliography{refs}\n\n\\end{document}\n")
    out = PAPER / "supplement_ieee.tex"
    out.write_text(tex, encoding="utf-8")
    return out


# --------------------------------------------------------------------------------------------- LaTeX out
def write_latex(body: str) -> Path:
    # file paths may break at "/" (url package \path takes the raw characters)
    body = re.sub(r"\\texttt\{(scripts/[^}]*)\}", lambda m: r"\path{" + m.group(1).replace(r"\_", "_") + "}", body)
    # IEEEtran letters \paragraph headings a), b), ...; a section with a single one gets no letter
    parts = re.split(r"(\\(?:sub)?section\*?\{[^}]*\})", body)
    for i in range(0, len(parts), 2):
        if len(re.findall(r"\\paragraph\{", parts[i])) == 1:
            parts[i] = parts[i].replace(r"\paragraph{", r"\paragraph*{")
    body = "".join(parts)
    numbers = "\n".join(rf"\input{{{f}}}" for f in NUMBER_FILES)
    bio_blocks = []
    def tex_escape(t: str) -> str:
        for a, b in (("\\", r"\textbackslash{}"), ("%", r"\%"), ("&", r"\&"), ("#", r"\#"), ("_", r"\_"),
                     ("$", r"\$"), ("–", "--")):
            t = t.replace(a, b)
        return t

    for name, text, photo in BIOS:
        text = tex_escape(text) if text else text
        if text and photo:
            bio_blocks.append(
                "\\begin{IEEEbiography}[{\\includegraphics[width=1in,height=1.25in,clip,keepaspectratio]"
                f"{{{photo.stem}}}}}]{{{name}}}\n{text}\n\\end{{IEEEbiography}}\n")
        elif text:
            bio_blocks.append(f"\\begin{{IEEEbiographynophoto}}{{{name}}}\n{text}\n\\end{{IEEEbiographynophoto}}\n")
        else:
            bio_blocks.append(f"\\begin{{IEEEbiographynophoto}}{{{name}}}\n{NO_BIO[0].upper() + NO_BIO[1:]}\n"
                              "\\end{IEEEbiographynophoto}\n")
    bios = "\n".join(bio_blocks) + "\n\\vfill\n"   # as in the IEEE sample: biographies packed at the top
    tex = rf"""\documentclass[letterpaper,journal]{{IEEEtran}}
% IEEE Transactions on Dependable and Secure Computing: IEEE journal template (bare_jrnl_new_sample4.tex,
% IEEEtran.cls v1.8b) as distributed by the IEEE Template Selector for this journal.
% Generated from main.tex by scripts/make_paper_ieee.py -- edit main.tex, not this file.
\usepackage{{amsmath,amsfonts,amssymb}}
\usepackage{{array}}
\usepackage{{textcomp}}
\usepackage{{stfloats}}
\usepackage{{url}}
\usepackage{{graphicx}}
\usepackage{{cite}}
\usepackage{{booktabs}}
\usepackage{{xcolor}}
\usepackage[capitalise,noabbrev]{{cleveref}}
\hyphenation{{SHRINCS Ethe-re-um Bit-coin}}
\crefname{{section}}{{Section}}{{Sections}}
\crefname{{subsection}}{{Section}}{{Sections}}
\crefname{{figure}}{{Fig.}}{{Figs.}}
\Crefname{{figure}}{{Fig.}}{{Figs.}}
\crefname{{table}}{{Table}}{{Tables}}
\crefformat{{equation}}{{(#2#1#3)}}
\Crefformat{{equation}}{{(#2#1#3)}}

\newtheorem{{theorem}}{{Theorem}}
\newtheorem{{proposition}}{{Proposition}}
\newtheorem{{lemma}}{{Lemma}}
\newtheorem{{definition}}{{Definition}}
\crefname{{theorem}}{{Theorem}}{{Theorems}}
\crefname{{proposition}}{{Proposition}}{{Propositions}}
\crefname{{lemma}}{{Lemma}}{{Lemmas}}
{numbers}

\newcommand{{\RS}}{{SHRINCS-RS}}
\newcommand{{\todo}}[1]{{\textcolor{{red}}{{[TODO: #1]}}}}
\makeatletter\newcommand{{\tabinput}}[1]{{\@@input #1 }}\makeatother  % expandable \input for table bodies

\begin{{document}}

\title{{{TITLE.replace(": ", ":\\\\ ")}}}

\author{{{AUTHOR_LINE.replace(" ", "~").replace(",~", ", ").replace("~and~", " and ")}%
\thanks{{{FUNDING_NOTE}}}%
\thanks{{{AUTHOR_NOTE}}}}}

\markboth{{IEEE Transactions on Dependable and Secure Computing}}%
{{{SURNAME} \MakeLowercase{{\textit{{et al.}}}}: Reuse-Shaped Merkle Trees for Hash-Based Signatures}}

\maketitle

\begin{{abstract}}
{ABSTRACT}
\end{{abstract}}

\begin{{IEEEkeywords}}
{KEYWORDS}.
\end{{IEEEkeywords}}

{body}
\section*{{Acknowledgment}}
{ACK}

\bibliographystyle{{IEEEtran}}
\bibliography{{refs}}

{bios}
\end{{document}}
"""
    out = PAPER / "main_ieee.tex"
    out.write_text(tex, encoding="utf-8")
    return out


# ------------------------------------------------------------------------------- pandoc preprocessing
KIND_TEXT = {"section": "Section", "subsection": "Section", "table": "Table", "figure": "Fig.",
             "equation": "eq", "theorem": "Theorem", "proposition": "Proposition", "lemma": "Lemma",
             "definition": "Definition"}


def number_labels(body: str) -> dict[str, tuple[str, str]]:
    """Walk the body in order and give every \\label the number LaTeX would give it."""
    labels: dict[str, tuple[str, str]] = {}
    cnt = {k: 0 for k in ("section", "table", "figure", "equation", "theorem", "proposition", "lemma",
                          "definition")}
    sub = 0
    last = None
    tok = re.compile(r"\\(section|subsection)\{|\\begin\{(table\*?|figure\*?|equation|theorem|proposition|lemma|"
                     r"definition)\}|\\label\{([^}]*)\}")
    for m in tok.finditer(body):
        if m.group(1) == "section":       # IEEE: sections I, II, ...; subsections III-A, III-B, ...
            cnt["section"] += 1
            sub = 0
            last = ("section", roman(cnt["section"]))
        elif m.group(1) == "subsection":
            sub += 1
            last = ("subsection", f"{roman(cnt['section'])}-{chr(64 + sub)}")
        elif m.group(2):
            k = m.group(2).rstrip("*")
            cnt[k] += 1
            last = (k, roman(cnt[k]) if k == "table" else str(cnt[k]))   # IEEE: tables in Roman numerals
        else:
            labels[m.group(3)] = last
    return labels


def ref_text(lbl: tuple[str, str]) -> str:
    kind, num = lbl
    return f"({num})" if kind == "equation" else f"{KIND_TEXT[kind]}~{num}"


REVIEW = False  # set by main(): TDSC submission format (single column, double-spaced)


def pandoc_body(body: str) -> str:
    labels = number_labels(body)
    # cross-references
    def refs(m):
        items = [labels[k.strip()] for k in m.group(1).split(",")]
        if len(items) == 1:
            return ref_text(items[0])
        kinds = {KIND_TEXT[k] for k, _ in items}
        if len(kinds) == 1 and items[0][0] != "equation":
            word = kinds.pop()
            plural = {"Section": "Sections", "Table": "Tables", "Fig.": "Figs.", "Theorem": "Theorems"}.get(word, word)
            nums = [n for _, n in items]
            return f"{plural}~" + (", ".join(nums[:-1]) + " and " + nums[-1])
        return " and ".join(ref_text(i) for i in items)

    body = re.sub(r"\\[cC]ref\{([^}]*)\}", refs, body)

    # tables inline
    body = re.sub(r"\\(?:tab)?input\{(tables/[^}]*)\}", lambda m: (PAPER / (m.group(1) if m.group(1).endswith(".tex")
                                                                    else m.group(1) + ".tex")).read_text(
        encoding="utf-8"), body)
    body = body.replace(r"\IEEEPARstart{B}{itcoin}", "Bitcoin")
    body = re.sub(r"\\cmidrule(\([a-z]*\))?\{[^}]*\}", "", body)
    body = body.replace("$-$", "\u2212").replace("$+$", "+")

    # section numbers in the heading text (IEEE: "I. Introduction" in small caps, "A. Subsection" in italics)
    sec, sub = 0, 0
    out, pos = [], 0
    for m in re.finditer(r"\\(section|subsection)\{", body):
        out.append(body[pos:m.end()])
        if m.group(1) == "section":
            sec, sub = sec + 1, 0
            out.append(f"{roman(sec)}. ")
        else:
            sub += 1
            out.append(f"{chr(64 + sub)}. ")
        pos = m.end()
    out.append(body[pos:])
    body = "".join(out)

    # captions with IEEE numbering; floats become wide-section markers where needed
    tnum, fnum = 0, 0

    def float_block(m):
        nonlocal tnum, fnum
        env, block = m.group(1), m.group(0)
        wide = env.endswith("*")
        i = block.index(r"\caption{") + len(r"\caption")
        j = matching_brace(block, i)
        cap = block[i + 1:j]
        if env.startswith("table"):
            tnum += 1
            cap = f"TABLE~{roman(tnum)}@@BR@@{cap}"
        else:
            fnum += 1
            cap = f"Fig.~{fnum}.~{cap}"
        block = block[:i + 1] + cap + block[j:]
        block = re.sub(r"\\begin\{(table|figure)\*\}", r"\\begin{\1}", block)
        block = re.sub(r"\\end\{(table|figure)\*\}", r"\\end{\1}", block)
        w = ("6.5in" if REVIEW else "7.1in") if wide else "3.45in"
        block = re.sub(r"\\includegraphics\[[^]]*\]\{figures/([^}.]*)\.pdf\}",
                       rf"\\includegraphics[width={w}]{{ieee/figures/\1.png}}", block)
        if wide or env.startswith("table"):
            block = "\n\n@@WIDESTART@@\n\n" + block + "\n\n@@WIDEEND@@\n\n"
        return block

    body = re.sub(r"\\begin\{(table\*?|figure\*?)\}.*?\\end\{\1\}", float_block, body, flags=re.S)

    # numbered display equations: marker paragraph + display paragraph; continuation not indented
    enum = 0

    def eq(m):
        nonlocal enum
        enum += 1
        math = re.sub(r"\\label\{[^}]*\}", "", m.group(1)).strip()
        return f"\n\n@@EQ{enum}@@\n\n$${math}$$\n\n@@NOINDENT@@"

    body = re.sub(r"\\begin\{equation\}(.*?)\\end\{equation\}\s*", eq, body, flags=re.S)

    # theorem-like environments in IEEEtran style: "Theorem 1 (Name):" in italics, upright body
    counters: dict[str, int] = {}

    def thm(m):
        kind, name, inner = m.group(1), m.group(2), m.group(3)
        counters[kind] = counters.get(kind, 0) + 1
        inner = re.sub(r"\\label\{[^}]*\}", "", inner).strip()
        head = f"{KIND_TEXT[kind]} {counters[kind]}" + (f" ({name})" if name else "") + ":"
        return f"\n\n\\emph{{{head}}} {inner}\n\n"

    body = re.sub(r"\\begin\{(theorem|proposition|lemma|definition)\}(?:\[([^]]*)\])?(.*?)\\end\{\1\}", thm, body,
                  flags=re.S)
    body = re.sub(r"\\begin\{IEEEproof\}(.*?)\\end\{IEEEproof\}",
                  lambda m: "\n\n\\emph{Proof:} " + m.group(1).strip() + "~$\\square$\n\n", body, flags=re.S)
    # "\paragraph{X}" -> run-in italic heading, as in IEEE CS style
    body = re.sub(r"\\paragraph\{([^}]*)\}\s*", lambda m: f"\\emph{{{m.group(1)}.}} ", body)
    body = body.replace(r"\section*{Data Availability}", r"\section*{Data Availability}")
    return body


def write_pandoc_source(body: str) -> Path:
    macros = "\n".join((PAPER / f).read_text(encoding="utf-8") for f in NUMBER_FILES).replace("$-$", "\u2212").replace("$+$", "+")
    tex = rf"""\documentclass{{article}}
{macros}
\newcommand{{\RS}}{{SHRINCS-RS}}
\newcommand{{\todo}}[1]{{[TODO: #1]}}
\title{{{TITLE}}}
\author{{{AUTHOR_LINE}}}
\begin{{document}}
\begin{{abstract}}
{ABSTRACT}
\end{{abstract}}

@@KEYWORDS@@

@@FNANCHOR@@\footnote{{{FUNDING_NOTE}

{AUTHOR_NOTE}}}

{pandoc_body(body)}

\section*{{Acknowledgment}}
{ACK}

\end{{document}}
"""
    out = IEEE / "pandoc_source.tex"
    out.write_text(tex, encoding="utf-8")
    return out


def render_figures() -> None:
    import fitz  # PyMuPDF
    (IEEE / "figures").mkdir(parents=True, exist_ok=True)
    for pdf in sorted((PAPER / "figures").glob("*.pdf")):
        doc = fitz.open(pdf)
        doc[0].get_pixmap(dpi=600).save(IEEE / "figures" / (pdf.stem + ".png"))


def run_pandoc(src: Path, out: Path) -> None:
    import pypandoc
    exe = pypandoc.get_pandoc_path()
    cmd = [exe, str(src), "-f", "latex", "-t", "docx", "--citeproc", "--bibliography", str(PAPER / "refs.bib"),
           "--csl", str(IEEE / "ieee.csl"), "-M", "reference-section-title=References", "--resource-path",
           str(PAPER), "-o", str(out)]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=PAPER)
    if r.returncode:
        sys.exit(r.stderr)
    for line in r.stderr.splitlines():
        if "WARNING" in line or "Could not" in line:
            print("pandoc:", line)


# --------------------------------------------------------------------------------------- docx styling
def style_docx(raw: Path, out: Path) -> None:
    from docx import Document
    from docx.enum.section import WD_SECTION
    from docx.enum.table import WD_TABLE_ALIGNMENT
    from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import Inches, Pt, RGBColor

    doc = Document(str(raw))
    body = doc.element.body
    M = "http://schemas.openxmlformats.org/officeDocument/2006/math"
    # IEEE Transactions Word template: two 3.5-in columns, 0.2-in gap, margins 0.7 in (top/bottom), 0.65 in (sides)
    COL, GAP, WIDE = (6.5, 0.25, 6.5) if REVIEW else (3.5, 0.2, 7.2)

    def font(style_or_run, size=None, bold=None, italic=None, name="Times New Roman"):
        if REVIEW and size in (9, 10, 11):
            size = 12
        if REVIEW and size in (22, 24):
            size = 18
        f = style_or_run.font
        f.name = name
        rpr = style_or_run.element.get_or_add_rPr()
        rfonts = rpr.find(qn("w:rFonts"))
        if rfonts is None:
            rfonts = OxmlElement("w:rFonts")
            rpr.insert(0, rfonts)
        for a in ("w:ascii", "w:hAnsi", "w:cs", "w:eastAsia"):
            rfonts.set(qn(a), name)
        for a in ("w:asciiTheme", "w:hAnsiTheme", "w:cstheme", "w:eastAsiaTheme"):
            if rfonts.get(qn(a)) is not None:
                del rfonts.attrib[qn(a)]
        if size:
            f.size = Pt(size)
        if bold is not None:
            f.bold = bold
        if italic is not None:
            f.italic = italic
        f.color.rgb = RGBColor(0, 0, 0)

    # ---- styles
    st = doc.styles
    for name in ("Normal", "Body Text", "First Paragraph", "Compact"):
        if name in [s.name for s in st]:
            s = st[name]
            font(s, 10)
            pf = s.paragraph_format
            pf.space_before = pf.space_after = Pt(0)
            pf.line_spacing = Pt(24) if REVIEW else 1.0
            pf.alignment = WD_ALIGN_PARAGRAPH.LEFT if REVIEW else WD_ALIGN_PARAGRAPH.JUSTIFY
            pf.first_line_indent = Inches(0.5 if REVIEW else 0.14)   # template "Text": 202 twips
    st["Compact"].paragraph_format.first_line_indent = Inches(0)
    # template: Heading 1 small caps centered (12 pt before, 4 pt after); Heading 2 italic (6 pt / 3 pt)
    for name, size, bold, italic in (("Heading 1", 10, False, False), ("Heading 2", 10, False, True),
                                     ("Heading 3", 10, False, True), ("Heading 4", 10, False, True)):
        s = st[name]
        font(s, size, bold, italic)
        pf = s.paragraph_format
        pf.space_before, pf.space_after = (Pt(12), Pt(4)) if name == "Heading 1" else (Pt(6), Pt(3))
        pf.alignment = WD_ALIGN_PARAGRAPH.CENTER if name == "Heading 1" else WD_ALIGN_PARAGRAPH.LEFT
        pf.first_line_indent = Inches(0)
        pf.keep_with_next = True
        if name == "Heading 1":
            s.font.small_caps = True
            s.font.all_caps = False
    font(st["Title"], 24)
    st["Title"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    st["Title"].paragraph_format.space_after = Pt(8)
    if "Footnote Text" in [s.name for s in st]:
        fn = st["Footnote Text"]
        font(fn, 8)
        fn.paragraph_format.first_line_indent = Inches(0.14)
        fn.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT   # long e-mail addresses justify badly
        fn.paragraph_format.line_spacing = 1.0
    for s in st:
        if s.name in ("Title",):
            pPr = s.element.get_or_add_pPr()
            for b in pPr.findall(qn("w:pBdr")):
                pPr.remove(b)
    if "Author" in [s.name for s in st]:
        font(st["Author"], 11)
        st["Author"].paragraph_format.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for name in ("Abstract", "Abstract Title"):
        if name in [s.name for s in st]:
            font(st[name], 9, bold=True)
    if "Verbatim Char" in [s.name for s in st]:
        font(st["Verbatim Char"], 9, name="Courier New")
    if "Hyperlink" in [s.name for s in st]:
        st["Hyperlink"].font.color.rgb = RGBColor(0, 0, 0)
        st["Hyperlink"].font.underline = False
    if "Bibliography" in [s.name for s in st]:
        b = st["Bibliography"]
        font(b, 12 if REVIEW else 8)
        b.paragraph_format.line_spacing = Pt(24) if REVIEW else 1.0
        b.paragraph_format.left_indent = Inches(0.3)
        b.paragraph_format.first_line_indent = Inches(-0.3)
        b.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.LEFT
    for name in ("Caption", "Table Caption", "Image Caption"):
        if name in [s.name for s in st]:
            font(st[name], 8, italic=False)
            st[name].paragraph_format.space_after = Pt(6)
            st[name].paragraph_format.first_line_indent = Inches(0)
            st[name].paragraph_format.line_spacing = 1.0
    for s in st:
        if s.type == 1 and s.name not in ("Normal",):
            rpr = s.element.find(qn("w:rPr"))
            if rpr is not None:
                c = rpr.find(qn("w:color"))
                if c is not None:
                    c.set(qn("w:val"), "000000")
                    for a in list(c.attrib):
                        if "theme" in a.lower():
                            del c.attrib[a]

    def ptext(p):
        return "".join(t.text or "" for t in getattr(p, "_p", p).iter(qn("w:t")))

    def set_text_marker(p, old, new=""):
        for t in getattr(p, "_p", p).iter(qn("w:t")):
            if t.text and old in t.text:
                t.text = t.text.replace(old, new)

    def sect_pr(cols: int, ref):
        sp = copy.deepcopy(ref)
        for c in sp.findall(qn("w:cols")):
            sp.remove(c)
        for t in sp.findall(qn("w:type")):
            sp.remove(t)
        typ = OxmlElement("w:type")
        typ.set(qn("w:val"), "continuous")
        sp.insert(0, typ)
        c = OxmlElement("w:cols")
        c.set(qn("w:num"), str(cols))
        c.set(qn("w:space"), str(int(GAP * 1440)))
        sp.append(c)
        return sp

    # ---- page: US Letter, IEEE Transactions margins; final section two columns
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Inches(8.5), Inches(11)
    if REVIEW:
        sec.top_margin = sec.bottom_margin = sec.left_margin = sec.right_margin = Inches(1.0)
        sec.header_distance = sec.footer_distance = Inches(0.5)
    else:
        sec.top_margin = sec.bottom_margin = Inches(0.7)
        sec.left_margin = sec.right_margin = Inches(0.65)
        sec.header_distance, sec.footer_distance = Inches(0.3), Inches(0.3)
    final_sp = body.find(qn("w:sectPr"))

    # header as in the IEEE template: page number at the right (the template's "manuscript ID" line is left
    # out: TDSC assigns the ID in ScholarOne after upload)
    hdr = sec.header.paragraphs[0]
    hdr.text = ""
    hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = hdr.add_run()
    for tag, txt in (("begin", None), (None, "PAGE"), ("end", None)):
        if tag:
            e = OxmlElement("w:fldChar")
            e.set(qn("w:fldCharType"), tag)
        else:
            e = OxmlElement("w:instrText")
            e.set(qn("xml:space"), "preserve")
            e.text = txt
        run._r.append(e)
    font(run, 8)

    paras = list(doc.paragraphs)

    # ---- front matter: "Abstract—" and "Index Terms—" run-in, author note
    abstract_title = [p for p in paras if p.style.name == "Abstract Title"]
    for p in abstract_title:
        p._p.getparent().remove(p._p)
    for p in paras:
        if p.style.name == "Abstract":
            r0 = p.runs[0]
            lead = p.add_run("Abstract\u2014")
            r0._r.addprevious(lead._r)
            font(lead, 9, True, True)
            for rr in p.runs[1:]:
                font(rr, 9, True)
            p.paragraph_format.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.first_line_indent = Inches(0.14)
            p.paragraph_format.space_before = Pt(1)
            break
    for p in list(doc.paragraphs):
        t = ptext(p)
        if t.strip() == "@@KEYWORDS@@":
            set_text_marker(p, "@@KEYWORDS@@")
            lead = p.add_run("Index Terms\u2014")
            font(lead, 9, True, True)
            r = p.add_run(KEYWORDS + ".")
            font(r, 9, True)
            p.paragraph_format.first_line_indent = Inches(0.14)
            p.paragraph_format.space_before, p.paragraph_format.space_after = Pt(6), Pt(12)
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            # end of the one-column front matter, in its own empty paragraph
            brk = OxmlElement("w:p")
            p._p.addnext(brk)
            ppr = OxmlElement("w:pPr")
            brk.append(ppr)
            ppr.append(sect_pr(1, final_sp))
        elif t.strip() == "@@FNANCHOR@@":
            # IEEE template: the first footnote is unnumbered (custom empty mark); the anchor paragraph is
            # invisible and the footnote's own number is removed
            set_text_marker(p, "@@FNANCHOR@@")
            for ref in p._p.iter(qn("w:footnoteReference")):
                ref.set(qn("w:customMarkFollows"), "1")
                fn_id = ref.get(qn("w:id"))
            p.paragraph_format.first_line_indent = Inches(0)
            p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
            ppr = p._p.get_or_add_pPr()
            rp = OxmlElement("w:rPr")
            sz = OxmlElement("w:sz")
            sz.set(qn("w:val"), "2")
            rp.append(sz)
            ppr.append(rp)
            from lxml import etree
            fpart = next(pt for pt in doc.part.package.parts if str(pt.partname) == "/word/footnotes.xml")
            xml_part = hasattr(fpart, "_element")
            froot = fpart._element if xml_part else etree.fromstring(fpart.blob)
            W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            for fnote in froot.findall(f"{{{W}}}footnote"):
                if fnote.get(f"{{{W}}}id") != fn_id:
                    continue
                for r in list(fnote.iter(f"{{{W}}}r")):
                    if r.find(f"{{{W}}}footnoteRef") is not None:
                        nxt = r.getnext()
                        r.getparent().remove(r)
                        if nxt is not None and nxt.tag == f"{{{W}}}r" and \
                                "".join(x.text or "" for x in nxt.iter(f"{{{W}}}t")).strip() == "":
                            nxt.getparent().remove(nxt)
            if not xml_part:
                fpart._blob = etree.tostring(froot, xml_declaration=True, encoding="UTF-8", standalone=True)

    # ---- headings: drop pandoc's bookmarks' effect, numbering already in text
    for p in doc.paragraphs:
        if p.style.name == "Heading 1" and ptext(p).strip() in ("References", "Acknowledgments", "Data Availability"):
            p.style = st["Heading 1"]

    # ---- equations: marker + display paragraph -> borderless 3-cell table "(n)" at the right
    for p in list(doc.paragraphs):
        t = ptext(p).strip()
        m = re.fullmatch(r"@@EQ(\d+)@@", t)
        if not m:
            continue
        eqp = p._p.getnext()
        omp = eqp.find(f"{{{M}}}oMathPara") if eqp is not None else None
        if omp is None:
            omp = next(eqp.iter(f"{{{M}}}oMathPara"), None)
        tbl = doc.add_table(rows=1, cols=3)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        tbl.autofit = False
        widths = (0.05, COL - 0.45, 0.4)
        for c, w in zip(tbl.rows[0].cells, widths):
            c.width = Inches(w)
        tblPr = tbl._tbl.tblPr
        lay = OxmlElement("w:tblLayout")
        lay.set(qn("w:type"), "fixed")
        tblPr.append(lay)
        mid = tbl.rows[0].cells[1].paragraphs[0]
        mid.paragraph_format.first_line_indent = Inches(0)
        mid.alignment = WD_ALIGN_PARAGRAPH.CENTER
        mid.paragraph_format.line_spacing = 1.0
        tbl.rows[0].cells[2].paragraphs[0].paragraph_format.line_spacing = 1.0
        mid._p.append(omp)
        right = tbl.rows[0].cells[2].paragraphs[0]
        right.paragraph_format.first_line_indent = Inches(0)
        right.alignment = WD_ALIGN_PARAGRAPH.RIGHT
        rr = right.add_run(f"({m.group(1)})")
        font(rr, 10)
        for mr in omp.iter(f"{{{M}}}r"):
            rpr = mr.find(qn("w:rPr"))
            if rpr is None:
                rpr = OxmlElement("w:rPr")
                mr.insert(0, rpr)
            sz = OxmlElement("w:sz")
            sz.set(qn("w:val"), "24" if REVIEW else "20")
            rpr.append(sz)
        for c in tbl.rows[0].cells:
            tcPr = c._tc.get_or_add_tcPr()
            mar = OxmlElement("w:tcMar")
            for side in ("left", "right"):
                e = OxmlElement(f"w:{side}")
                e.set(qn("w:w"), "0"), e.set(qn("w:type"), "dxa")
                mar.append(e)
            tcPr.append(mar)
            va = OxmlElement("w:vAlign")
            va.set(qn("w:val"), "center")
            tcPr.append(va)
        p._p.addprevious(tbl._tbl)
        p._p.getparent().remove(p._p)
        eqp.getparent().remove(eqp)

    for p in list(doc.paragraphs):
        if "@@NOINDENT@@" in ptext(p):
            set_text_marker(p, "@@NOINDENT@@")
            # strip a leading space left behind
            for tnode in p._p.iter(qn("w:t")):
                if tnode.text:
                    tnode.text = tnode.text.lstrip()
                    break
            if not ptext(p).strip():
                p._p.getparent().remove(p._p)
            else:
                p.paragraph_format.first_line_indent = Inches(0)

    # ---- captions: "TABLE n" on its own line, centered; figures "Fig. n." left
    for p in doc.paragraphs:
        t = ptext(p)
        if "@@BR@@" in t:
            for tnode in p._p.iter(qn("w:t")):
                if tnode.text and "@@BR@@" in tnode.text:
                    a, b = tnode.text.split("@@BR@@", 1)
                    tnode.text = a
                    run_el = tnode.getparent()
                    br = OxmlElement("w:br")
                    run_el.append(br)
                    t2 = OxmlElement("w:t")
                    t2.set(qn("xml:space"), "preserve")
                    t2.text = b
                    run_el.append(t2)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.keep_with_next = True
            p.paragraph_format.keep_together = True
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.space_after = Pt(3)
            for r in p.runs:                     # template "Table Title": 8 pt small caps, centered
                r.font.small_caps = True
        elif t.startswith("Fig.\u00a0") or t.startswith("Fig. "):
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            p.paragraph_format.space_after = Pt(8)
        if p.style.name in ("Caption", "Table Caption", "Image Caption"):
            for r in p.runs:
                font(r, 8)

    # ---- tables (data): 8 pt, booktabs-like rules, no vertical lines, compact
    for tbl in doc.tables:
        if len(tbl.columns) == 3 and tbl._tbl.find(f".//{{{M}}}oMathPara") is not None:
            continue
        tblPr = tbl._tbl.tblPr
        for b in tblPr.findall(qn("w:tblBorders")):
            tblPr.remove(b)
        borders = OxmlElement("w:tblBorders")
        for side, sz in (("top", 8), ("bottom", 8)):
            e = OxmlElement(f"w:{side}")
            e.set(qn("w:val"), "single"), e.set(qn("w:sz"), str(sz)), e.set(qn("w:space"), "0"), e.set(qn("w:color"), "000000")
            borders.append(e)
        for side in ("left", "right", "insideH", "insideV"):
            e = OxmlElement(f"w:{side}")
            e.set(qn("w:val"), "nil")
            borders.append(e)
        tblPr.append(borders)
        for s in tblPr.findall(qn("w:tblStyle")):
            tblPr.remove(s)
        tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
        hdr_rows = [i for i, row in enumerate(tbl.rows)
                    if row._tr.trPr is not None and row._tr.trPr.find(qn("w:tblHeader")) is not None]
        hdr_last = max(hdr_rows) if hdr_rows else 0
        nrows = len(tbl.rows)
        for ri, row in enumerate(tbl.rows):
            trPr = row._tr.get_or_add_trPr()
            cs = OxmlElement("w:cantSplit")
            trPr.append(cs)
            for c in row.cells:
                for p in c.paragraphs:
                    p.paragraph_format.first_line_indent = Inches(0)
                    p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
                    p.paragraph_format.keep_with_next = ri < nrows - 1
                    p.paragraph_format.line_spacing = 1.0
                    ppr = p._p.get_or_add_pPr()
                    mrk = ppr.find(qn("w:rPr"))
                    if mrk is None:
                        mrk = OxmlElement("w:rPr")
                        ppr.append(mrk)
                    msz = OxmlElement("w:sz")
                    msz.set(qn("w:val"), "16")
                    mrk.append(msz)
                    for r in p.runs:
                        font(r, 8)
                    for om in p._p.iter(f"{{{M}}}r"):
                        pass
                tcPr = c._tc.get_or_add_tcPr()
                mar = OxmlElement("w:tcMar")
                for side, v in (("left", 50), ("right", 50), ("top", 10), ("bottom", 10)):
                    e = OxmlElement(f"w:{side}")
                    e.set(qn("w:w"), str(v)), e.set(qn("w:type"), "dxa")
                    mar.append(e)
                tcPr.append(mar)
                if ri == hdr_last:
                    bd = OxmlElement("w:tcBorders")
                    e = OxmlElement("w:bottom")
                    e.set(qn("w:val"), "single"), e.set(qn("w:sz"), "4"), e.set(qn("w:space"), "0"), e.set(qn("w:color"), "000000")
                    bd.append(e)
                    tcPr.append(bd)
        # header row repeats; math in tables at 8 pt
        if not hdr_rows:
            tbl.rows[0]._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
        for mr in tbl._tbl.iter(f"{{{M}}}r"):
            rpr = mr.find(qn("w:rPr"))
            if rpr is None:
                rpr = OxmlElement("w:rPr")
                mr.insert(0, rpr)
            sz = OxmlElement("w:sz")
            sz.set(qn("w:val"), "16")
            rpr.append(sz)

    # ---- figure paragraphs centered, no indent
    for p in doc.paragraphs:
        if p._p.find(".//" + qn("w:drawing")) is not None:
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            p.paragraph_format.first_line_indent = Inches(0)
            p.paragraph_format.space_before = Pt(6)
            p.paragraph_format.keep_with_next = True

    # ---- wide floats: one-column continuous sections around them
    for p in list(doc.paragraphs):
        t = ptext(p).strip()
        if t in ("@@WIDESTART@@", "@@WIDEEND@@") and REVIEW:
            p._p.getparent().remove(p._p)
            continue
        if t in ("@@WIDESTART@@", "@@WIDEEND@@"):
            set_text_marker(p, t)
            p._p.get_or_add_pPr().append(sect_pr(2 if t == "@@WIDESTART@@" else 1, final_sp))
            p.paragraph_format.first_line_indent = Inches(0)
            p.paragraph_format.space_before = p.paragraph_format.space_after = Pt(0)
            rpr_holder = p.add_run("")
            font(rpr_holder, 1)
            mark_pPr = p._p.get_or_add_pPr()
            rp = OxmlElement("w:rPr")
            sz = OxmlElement("w:sz")
            sz.set(qn("w:val"), "2")
            rp.append(sz)
            mark_pPr.append(rp)

    # final (body) section: two columns
    for c in final_sp.findall(qn("w:cols")):
        final_sp.remove(c)
    c = OxmlElement("w:cols")
    c.set(qn("w:num"), "1" if REVIEW else "2")
    c.set(qn("w:space"), str(int(GAP * 1440)))
    final_sp.append(c)
    for t in final_sp.findall(qn("w:type")):
        final_sp.remove(t)
    typ = OxmlElement("w:type")
    typ.set(qn("w:val"), "continuous")
    final_sp.insert(0, typ)

    # ---- biographies after the references, as in the IEEE template (no heading): a 1 x 1.25 in photograph at
    # the left of the text (borderless two-cell table), the name in bold; authors without a biography get the
    # template's "photograph and biography not available" line
    spacer = doc.add_paragraph()
    spacer.paragraph_format.space_before = Pt(12)
    bio_size = 12 if REVIEW else 8
    for name, text, photo in BIOS:
        if text and not photo:
            p = doc.add_paragraph()
            p.paragraph_format.first_line_indent = Inches(0)
            p.paragraph_format.space_after = Pt(8)
            p.paragraph_format.line_spacing = Pt(24) if REVIEW else 1.0
            p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
            r = p.add_run(name + " ")
            font(r, bio_size, bold=True)
            r = p.add_run(text)
            font(r, bio_size)
        elif text:
            tbl = doc.add_table(rows=1, cols=2)
            tbl.autofit = False
            tblPr = tbl._tbl.tblPr
            lay = OxmlElement("w:tblLayout")
            lay.set(qn("w:type"), "fixed")
            tblPr.append(lay)
            for s_el in tblPr.findall(qn("w:tblStyle")):
                tblPr.remove(s_el)
            nb = OxmlElement("w:tblBorders")
            for side in ("top", "left", "bottom", "right", "insideH", "insideV"):
                e = OxmlElement(f"w:{side}")
                e.set(qn("w:val"), "nil")
                nb.append(e)
            tblPr.append(nb)
            pic_cell, txt_cell = tbl.rows[0].cells
            pic_cell.width, txt_cell.width = Inches(1.1), Inches(COL - 1.1)
            pp = pic_cell.paragraphs[0]
            pp.paragraph_format.first_line_indent = Inches(0)
            pp.paragraph_format.line_spacing = 1.0
            pp.add_run().add_picture(str(photo), width=Inches(1.0), height=Inches(1.25))
            tp = txt_cell.paragraphs[0]
            tp.paragraph_format.first_line_indent = Inches(0)
            tp.paragraph_format.line_spacing = Pt(24) if REVIEW else 1.0
            tp.alignment = WD_ALIGN_PARAGRAPH.LEFT   # narrow cell beside the photo: justification leaves gaps
            r = tp.add_run(name + " ")
            font(r, bio_size, bold=True)
            r = tp.add_run(text)
            font(r, bio_size)
            for c in (pic_cell, txt_cell):
                tcPr = c._tc.get_or_add_tcPr()
                va = OxmlElement("w:vAlign")
                va.set(qn("w:val"), "top")
                tcPr.append(va)
            doc.add_paragraph().paragraph_format.space_after = Pt(6)
        else:
            p = doc.add_paragraph()
            p.paragraph_format.first_line_indent = Inches(0)
            p.paragraph_format.space_after = Pt(6)
            r = p.add_run(name)
            font(r, bio_size, bold=True)
            r = p.add_run(", " + NO_BIO)
            font(r, bio_size)

    for cap in body.iter(qn("w:tblCaption")):
        cap.set(qn("w:val"), cap.get(qn("w:val")).replace("@@BR@@", ". "))
    doc.save(str(out))


# --------------------------------------------------------------------------------------------------- main
def main() -> int:
    IEEE.mkdir(exist_ok=True)
    body, supp = split_supplement(ieee_body())
    tex = write_latex(body)
    print("wrote", tex.relative_to(ROOT))
    supp_tex = write_supplement(tex, supp)
    print("wrote", supp_tex.relative_to(ROOT))

    render_figures()
    import tempfile
    global REVIEW
    for review, name in ((False, "paper_ieee.docx"),):
        REVIEW = review
        src = write_pandoc_source(body)
        raw = Path(tempfile.gettempdir()) / "paper_ieee_raw.docx"
        run_pandoc(src, raw)
        out = PAPER / name
        try:
            style_docx(raw, out)
        except PermissionError:
            out = out.with_name(out.stem + "_new.docx")
            style_docx(raw, out)
        raw.unlink(missing_ok=True)
        src.unlink(missing_ok=True)
        print("wrote", out.relative_to(ROOT))

    # TDSC counts double-column pages (12 included, at most 18): the two-column layout is the submission format
    for zname, main_tex in (("paper_ieee_overleaf.zip", tex),):
        z = ROOT / zname
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as f:
            f.write(main_tex, main_tex.name)
            f.write(supp_tex, supp_tex.name)
            f.write(PAPER / "refs.bib", "refs.bib")
            for n in NUMBER_FILES:
                f.write(PAPER / n, n)
            for p in sorted((PAPER / "tables").glob("*.tex")):
                f.write(p, f"tables/{p.name}")
            for p in sorted((PAPER / "figures").glob("*.pdf")):
                f.write(p, f"figures/{p.name}")
            for ph in BIO_PHOTOS:
                f.write(ph, ph.name)
            f.write(TEMPLATE / "IEEEtran.cls", "IEEEtran.cls")
            f.write(TEMPLATE / "bibtex" / "IEEEtran.bst", "IEEEtran.bst")
        print("wrote", z.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
