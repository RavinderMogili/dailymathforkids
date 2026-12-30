import os, pathlib, datetime, sys, re, json
from daily_challenges import inject_daily_challenges, render_challenge_diagrams

try:
    import markdown2
except Exception:
    markdown2 = None  # only needed for HTML generation, not for parsing/tests

try:
    from openai import OpenAI
except Exception:
    OpenAI = None

try:
    from google import genai
except Exception:
    genai = None

ROOT = pathlib.Path(__file__).resolve().parents[1]
DAILY_DIR = ROOT / "daily"
DAILY_DIR.mkdir(parents=True, exist_ok=True)

TITLE       = os.getenv("SITE_TITLE", "Daily Math for Kids")
PUBLIC_API  = os.getenv("PUBLIC_API_BASE", "https://dailymathforkids-api.vercel.app").rstrip("/")

# Local llama.cpp server (free generation — see D:\LocalAI\llama\Start-Qwen.bat).
# Preferred over paid providers whenever it is reachable; set LOCAL_LLM=0 to disable.
LOCAL_LLM_URL   = os.getenv("LOCAL_LLM_URL", "http://127.0.0.1:8080/v1").rstrip("/")
LOCAL_LLM_MODEL = os.getenv("LOCAL_LLM_MODEL", "Qwen3-8B-Q4_K_M").strip()
GRADE_CODES = ["G1","G2","G3","G4","G5","G6","G7","G8","G9","G10","G11","G12"]

# Phase 3 — mix curated GSM8K pool questions into the daily quiz.
# The pool only covers grades 4-7; other grades are unaffected.
# Set GSM8K_DAILY_ENABLED=0 to disable; GSM8K_DAILY_PER_GRADE controls count.
EXTENDED_POOL_PATH    = ROOT / "data" / "practice-pool-extended.json"
GSM8K_DAILY_ENABLED   = os.getenv("GSM8K_DAILY_ENABLED", "1").strip().lower() not in ("0", "false", "off")
GSM8K_DAILY_PER_GRADE = max(0, int(os.getenv("GSM8K_DAILY_PER_GRADE", "1") or "1"))
GSM8K_DAILY_GRADES    = (4, 5, 6, 7)
GSM8K_DAILY_SOURCE    = "gsm8k"

# EDUMATH daily library — teacher-rated questions reserved for the daily quiz
# (grades 3-5 only; the source dataset has no MaC=1 questions outside that
# range). Kept in a separate file from the practice pool so a question used
# in the daily rotation never also appears on the practice pages.
# Set EDUMATH_DAILY_ENABLED=0 to disable.
EDUMATH_LIBRARY_PATH  = ROOT / "data" / "edumath-daily-library.json"
EDUMATH_DAILY_ENABLED   = os.getenv("EDUMATH_DAILY_ENABLED", "1").strip().lower() not in ("0", "false", "off")
EDUMATH_DAILY_PER_GRADE = max(0, int(os.getenv("EDUMATH_DAILY_PER_GRADE", "1") or "1"))
EDUMATH_DAILY_GRADES    = (3, 4, 5)
EDUMATH_DAILY_SOURCE    = "edumath"

HELPERS_JS = r"""
<script>
(function enhanceProblems() {
  document.querySelectorAll('.problems-list > li').forEach(li => {
    const diagram = li.querySelector('svg.challenge-diagram');
    if (diagram) diagram.remove();
    const text = li.innerText;
    const en      = (text.match(/EN:\s*([\s\S]*?)(?=\n\s*FR:)/i)       || [])[1]?.trim() || '';
    const fr      = (text.match(/FR:\s*([\s\S]*?)(?=\n\s*Choices:)/i)  || [])[1]?.trim() || '';
    const choiceStr = (text.match(/Choices:\s*([^\n]+)/i)              || [])[1]?.trim() || '';
    const hint    = (text.match(/Hint:\s*([\s\S]*?)(?=\n\s*Steps:)/i)  || [])[1]?.trim() || '';
    const steps   = (text.match(/Steps:\s*([\s\S]*)(?=\n\s*Answer:)/i) || [])[1]?.trim() || '';
    const ansM    = text.match(/Answer:\s*(.+)/gi) || [];
    const ans     = ansM.length ? ansM[ansM.length - 1].replace(/^Answer:\s*/i, '').trim() : '';

    const choiceParts = choiceStr.split(/\s{2,}(?=[A-D]\))/i);
    const choicePairs = choiceParts.map(p => {
      const m = p.match(/^([A-D])\)\s*(.+)/i);
      return m ? { label: m[1].toUpperCase(), value: m[2].trim() } : null;
    }).filter(Boolean);

    li.dataset.answer   = ans;
    li.dataset.question  = en;

    const titleMatch = li.innerHTML.match(/<strong>(.*?)<\/strong>/);
    let titleText = titleMatch ? titleMatch[1] : '';
    let difficulty = 'easy';
    if (titleText.match(/\[Hard\]/i)) { difficulty = 'hard'; titleText = titleText.replace(/\[Hard\]\s*/i, ''); }
    else if (titleText.match(/\[Medium\]/i)) { difficulty = 'medium'; titleText = titleText.replace(/\[Medium\]\s*/i, ''); }
    else if (titleText.match(/\[Easy\]/i)) { difficulty = 'easy'; titleText = titleText.replace(/\[Easy\]\s*/i, ''); }
    li.dataset.difficulty = difficulty;
    const diffBadge = difficulty === 'hard' ? '<span style="display:inline-block;padding:2px 8px;border-radius:12px;font-size:.75rem;font-weight:700;background:#fee2e2;color:#dc2626;margin-right:6px">\uD83D\uDD25 Hard</span>'
      : difficulty === 'medium' ? '<span style="display:inline-block;padding:2px 8px;border-radius:12px;font-size:.75rem;font-weight:700;background:#fef3c7;color:#d97706;margin-right:6px">\u26A1 Medium</span>'
      : '<span style="display:inline-block;padding:2px 8px;border-radius:12px;font-size:.75rem;font-weight:700;background:#d1fae5;color:#059669;margin-right:6px">\uD83D\uDFE2 Easy</span>';
    const titleHtml  = '<strong>' + diffBadge + titleText + '</strong>';

    function speak(t, lang) {
      const u = new SpeechSynthesisUtterance(t);
      u.lang = lang; u.rate = 0.95; u.pitch = 1.05;
      speechSynthesis.cancel(); speechSynthesis.speak(u);
    }

    const stepsHtml = steps
      ? '<ul style="margin:4px 0;padding-left:20px"><li>' + steps.replace(/\n\s*-\s*/g, '</li><li>') + '</li></ul>'
      : '';

    const tag = li.closest('.grade-section')?.dataset.grade || '';
    const bar = document.createElement('div');
    bar.style.cssText = 'margin:8px 0;display:flex;flex-wrap:wrap;gap:6px;align-items:flex-start';
    const qIdx = Array.from(li.parentElement.children).indexOf(li) + 1;
    bar.innerHTML =
      '<button type="button" class="tts-en" style="min-height:32px;padding:4px 10px;font-size:.82rem">&#127911; Listen EN</button>' +
      '<button type="button" class="tts-fr" style="min-height:32px;padding:4px 10px;font-size:.82rem">&#127911; Listen FR</button>' +
      '<button type="button" class="report-q-btn" data-qnum="' + qIdx + '" style="min-height:32px;padding:4px 10px;font-size:.82rem;background:#fff3f3;color:#dc2626;border:1px solid #fca5a5;border-radius:6px;cursor:pointer" title="Report wrong answer or issue">&#9873; Report</button>' +
      '<button type="button" class="help-btn" data-question="' + (en || '').replace(/"/g, '&quot;') + '" data-hint="' + (hint || '').replace(/"/g, '&quot;') + '" style="min-height:32px;padding:4px 10px;font-size:.82rem;background:#ede9fe;color:#6366f1;border:1px solid #c4b5fd;border-radius:6px;cursor:pointer;font-weight:600" title="Ask Math Helper for guidance">&#129489;&#8205;&#127979; Need Help?</button>' +
      (hint ? '<details style="width:100%;margin-top:4px"><summary style="cursor:pointer;font-weight:700;color:var(--warn)">&#128161; Show hint</summary><p style="margin:6px 0 0;padding:8px;background:var(--warn-light);border-radius:8px">' + hint + '</p></details>' : '') +
      (stepsHtml ? '<details class="steps-wrap" style="width:100%;margin-top:4px;display:none"><summary style="cursor:pointer;font-weight:700;color:var(--primary)">&#128218; Show steps (available after submit)</summary>' + stepsHtml + '</details>' : '');

    const choicesHtml = choicePairs.length
      ? '<div class="mc-options" style="display:flex;flex-wrap:wrap;gap:8px;margin:10px 0">' +
        choicePairs.map(c =>
          '<button type="button" class="mc-btn" data-value="' + c.value + '"' +
          ' style="min-height:40px;padding:8px 18px;background:var(--surface);color:var(--ink);' +
          'border:2px solid var(--border);border-radius:var(--radius-pill);cursor:pointer;font-family:inherit;font-size:.95rem;font-weight:600">' +
          '<span style="color:var(--primary);font-weight:800">' + c.label + ')</span> ' + c.value +
          '</button>'
        ).join('') + '</div>'
      : '';

    const ptsLabel = difficulty === 'hard' ? '3 pts' : difficulty === 'medium' ? '2 pts' : '1 pt';
    li.innerHTML = titleHtml + ' <span style="font-size:.75rem;color:var(--muted)">' + ptsLabel + '</span>' + '<p style="margin:6px 0 4px">' + (en || '') + '</p>' + choicesHtml;

    if (diagram) li.insertBefore(diagram, li.querySelector('.mc-options'));

    li.querySelectorAll('.mc-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        li.querySelectorAll('.mc-btn').forEach(b => {
          b.style.background = 'var(--surface)';
          b.style.borderColor = 'var(--border)';
          b.style.color = 'var(--ink)';
        });
        btn.style.background  = 'var(--primary)';
        btn.style.borderColor = 'var(--primary)';
        btn.style.color       = '#fff';
        li.dataset.selected   = btn.dataset.value;
        // Update progress bar
        var sec = li.closest('.grade-section');
        if (sec) {
          var total = sec.querySelectorAll('.problems-list > li').length;
          var done = sec.querySelectorAll('.problems-list > li[data-selected]').length;
          var pb = document.getElementById('quiz-progress');
          if (pb) {
            pb.style.display = 'block';
            pb.innerHTML = '<div style="background:var(--border);border-radius:6px;height:8px;overflow:hidden;margin-bottom:4px"><div style="background:var(--primary);height:100%;width:' + (done/total*100) + '%;transition:width .3s ease;border-radius:6px"></div></div><span style="font-size:.82rem;color:var(--muted)">' + done + '/' + total + ' answered</span>';
          }
        }
      });
    });

    li.appendChild(bar);

    bar.querySelector('.tts-en').onclick = () => speak(en, 'en-CA');
    bar.querySelector('.tts-fr').onclick = () => speak(fr, 'fr-CA');
    const reportBtn = bar.querySelector('.report-q-btn');
    if (reportBtn) {
      reportBtn.onclick = () => {
        const qNum = reportBtn.dataset.qnum;
        const quizId = document.querySelector('[data-quiz-id]')?.dataset.quizId || window.location.pathname.split('/').pop().replace('.html','');
        const reason = prompt('What\'s wrong with this question?\n(e.g., "wrong answer", "confusing wording", "too hard for this grade")');
        if (!reason) return;
        const api = (window.DMK_API || '').replace(/\/$/, '');
        if (!api) return;
        const u = (typeof getUser === 'function') ? getUser() : null;
        fetch(api + '/api/feedback', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            userId: u ? u.userId : null,
            category: 'wrong_answer',
            message: 'Question #' + qNum + ': ' + en + '\nReported issue: ' + reason,
            pageUrl: window.location.href,
            quizId: quizId,
            questionNum: parseInt(qNum),
          }),
        }).then(() => {
          reportBtn.textContent = '\u2705 Reported';
          reportBtn.disabled = true;
          reportBtn.style.background = '#d1fae5';
          reportBtn.style.color = '#059669';
          reportBtn.style.borderColor = '#6ee7b7';
        }).catch(() => alert('Could not send report. Try again.'));
      };
    }
    const helpBtn = bar.querySelector('.help-btn');
    if (helpBtn) {
      helpBtn.onclick = () => {
        if (typeof openMathHelper === 'function') {
          openMathHelper(helpBtn.dataset.question, helpBtn.dataset.hint);
        }
      };
    }
  });
})();

</script>
"""

def auto_fix_answers(text):
    """Auto-fix common LLM answer mistakes: stripped fractions, currency, time, decimals, units, partial expressions."""
    lines = text.split('\n')
    fixed_count = 0

    for i, line in enumerate(lines):
        ans_match = re.match(r'^(\s*-\s*Answer:\s*)(.+?)\s*$', line)
        if not ans_match:
            continue
        prefix = ans_match.group(1)
        answer = ans_match.group(2).strip()

        # Look backwards for the Choices line
        choices_line = None
        for j in range(i - 1, max(i - 10, -1), -1):
            if re.match(r'^\s*-\s*Choices:', lines[j]):
                choices_line = lines[j]
                break

        if not choices_line:
            continue

        # Parse choice values
        choices_part = re.sub(r'^\s*-\s*Choices:\s*', '', choices_line)
        choice_values = []
        for part in re.split(r'\s{2,}(?=[A-D]\))', choices_part.strip()):
            m = re.match(r'[A-D]\)\s*(.+)', part.strip())
            if m:
                choice_values.append(m.group(1).strip())

        # If answer already matches a choice, no fix needed
        if answer in choice_values:
            continue

        # Smart matching: strip trailing punctuation, match with units, partial expressions
        cleaned = answer.rstrip('.,;:')
        fixed = None

        # Direct match after stripping punctuation
        if cleaned in choice_values:
            fixed = cleaned
        else:
            for cv in choice_values:
                if cleaned.lower() == cv.lower():
                    fixed = cv
                    break

        # Numeric prefix with units: "17" -> "17 cents"
        if not fixed:
            for cv in choice_values:
                if re.match(r'^' + re.escape(cleaned) + r'\s', cv):
                    fixed = cv
                    break

        # Partial expression: "x" -> "x = 4" (only if unique match)
        if not fixed:
            candidates = [cv for cv in choice_values if cv.startswith(cleaned)]
            if len(candidates) == 1:
                fixed = candidates[0]

        # Strip special chars from choice: "14" -> "1/4"
        if not fixed:
            for cv in choice_values:
                stripped = re.sub(r'[$/:.,¢°%]', '', cv)
                if stripped == cleaned or stripped == answer:
                    fixed = cv
                    break

        # Numeric match with unit suffix stripped from choice
        if not fixed:
            for cv in choice_values:
                cv_no_units = re.sub(r'\s*(cm²|cm³|cm|m²|m³|m|km/h|km|mm|kg|g|ml|L|cents?|hours?|minutes?|seconds?|pts?|°)\s*$', '', cv, flags=re.IGNORECASE).strip()
                if cv_no_units == cleaned or cv_no_units.lower() == cleaned.lower():
                    fixed = cv
                    break

        if fixed:
            lines[i] = f"{prefix}{fixed}"
            fixed_count += 1
            print(f"  AUTO-FIX: Answer '{answer}' -> '{fixed}'")

    if fixed_count:
        print(f"INFO: Auto-fixed {fixed_count} answer(s)")
    return '\n'.join(lines)


def replace_grade_section(text, code, new_content):
    """Replace the content of a single '## {code}' section in the full markdown text."""
    pattern = rf'(## {re.escape(code)}[^\S\n]*\n).*?(?=\n## |\Z)'
    cleaned = new_content.strip() + '\n'
    new_text, n = re.subn(pattern, lambda m: m.group(1) + cleaned, text, count=1, flags=re.DOTALL)
    return new_text if n else text


def review_and_fix_quiz(text, max_rounds=1):
    """Second AI review pass: re-validate the generated quiz and ask the LLM to
    fix ONLY the grades/questions flagged as errors, before publishing.
    This catches mistakes (wrong answers, ambiguous choices, truncated
    questions, etc.) that auto_fix_answers can't repair automatically.
    """
    try:
        from validate_quiz import parse_questions_from_md, validate_questions
    except Exception as e:
        print(f"INFO: Review pass skipped (validate_quiz unavailable: {e})")
        return text

    for round_num in range(1, max_rounds + 1):
        questions = parse_questions_from_md(text)
        issues = validate_questions(questions)
        errors = [i for i in issues if i.level == 'error']
        if not errors:
            print("INFO: Review pass — no errors found, quiz looks good.")
            return text

        affected_grades = sorted(set(i.grade for i in errors), key=lambda g: GRADE_CODES.index(g) if g in GRADE_CODES else 99)
        print(f"INFO: Review pass round {round_num} — found {len(errors)} error(s) in grades {affected_grades}. Requesting fixes...")

        grade_sections = parse_grade_sections(text)

        if _local_llm_reachable():
            # The local context window can't hold all 12 sections — fix one grade per call.
            fixed_any = False
            for g in affected_grades:
                g_issues = "\n".join(f"- {i.grade} Q{i.qnum}: {i.msg}" for i in errors if i.grade == g)
                g_prompt = f"""You previously generated math problems for a kids' quiz site. A validator found
mistakes in the {g} section below. Fix ONLY the problems mentioned in the issues; keep everything else
(format, other problems) unchanged. Output EXACTLY the same markdown format: the '## {g}' header,
same number of problems, each keeping its [Easy]/[Medium]/[Hard] tag, EN/FR lines, Choices
(two-space separated, e.g. "A) 5  B) 6"), Hint, Steps, and exactly ONE Answer line whose value is
the verbatim text of the correct choice (never include the choice letter).

ISSUES FOUND:
{g_issues}

CURRENT SECTION TO FIX:
## {g}
{grade_sections.get(g, '')}

Output ONLY the corrected '## {g}' section, nothing else — no explanations."""

                fixed = call_local_llm(g_prompt)
                if not fixed:
                    print(f"WARN: Review pass — local LLM returned no fix for {g}.")
                    continue
                fixed = _normalize_llm_markdown(auto_fix_answers(fixed))
                sec = parse_grade_sections(fixed).get(g, "")
                orig_n = len(re.findall(r'^\s*\d+\.', grade_sections.get(g, ""), re.M))
                new_n = len(re.findall(r'^\s*\d+\.', sec, re.M)) if sec else 0
                if sec and new_n >= orig_n:
                    text = replace_grade_section(text, g, sec)
                    fixed_any = True
                elif sec:
                    print(f"WARN: Review pass — {g} fix dropped questions ({orig_n} -> {new_n}); ignoring.")
                else:
                    print(f"WARN: Review pass — could not parse fixed section for {g}.")
            if not fixed_any:
                return text
            continue

        issue_lines = "\n".join(f"- {i.grade} Q{i.qnum}: {i.msg}" for i in errors[:30])
        sections_text = "\n\n".join(f"## {g}\n{grade_sections.get(g, '')}" for g in affected_grades)

        fix_prompt = f"""You previously generated math problems for a kids' quiz site. A validator found
mistakes in the following grade section(s). Fix ONLY the specific problems mentioned in the
issues below. Keep everything else (format, other problems in the same grade) unchanged.
Output the corrected grade section(s) in EXACTLY the same markdown format as given, with the
same '## {{GRADE}}' headers, same number of problems per grade, and each problem must keep its
[Easy]/[Medium]/[Hard] tag, EN/FR lines, Choices, Hint, Steps, and exactly ONE Answer line.

ISSUES FOUND:
{issue_lines}

CURRENT SECTION(S) TO FIX:
{sections_text}

Output ONLY the corrected '## {{GRADE}}' section(s), nothing else — no explanations."""

        fixed_text = call_free_llm(fix_prompt)
        if not fixed_text:
            print("WARN: Review pass — free LLM returned no fix; keeping original.")
            return text

        fixed_text = auto_fix_answers(fixed_text)
        fixed_sections = parse_grade_sections(fixed_text)
        if not fixed_sections:
            print("WARN: Review pass — could not parse fixed sections; keeping original.")
            return text

        for g, content in fixed_sections.items():
            if content.strip():
                text = replace_grade_section(text, g, content)

    # Final check after last round
    questions = parse_questions_from_md(text)
    issues = validate_questions(questions)
    remaining = [i for i in issues if i.level == 'error']
    if remaining:
        print(f"WARN: Review pass — {len(remaining)} error(s) remain after {max_rounds} round(s):")
        for i in remaining[:10]:
            print(f"  - [{i.grade} Q{i.qnum}] {i.msg}")
    else:
        print("INFO: Review pass — all errors fixed.")
    return text


def parse_grade_sections(text):
    sections = {}
    for code in GRADE_CODES:
        m = re.search(rf'## {re.escape(code)}[^\S\n]*\n(.*?)(?=\n## |\Z)', text, re.DOTALL)
        if m:
            sections[code] = m.group(1).strip()
    return sections


def _daily_pool_picks(today, path, grades, source, per_grade, enabled):
    """Deterministically pick `per_grade` pool questions per grade from
    `path`, restricted to records whose `_source` matches `source` (the merged
    practice pool now also holds edumath records — each daily path must draw
    only from its own source). Rotates through the pool by day so coverage is
    even and no question repeats until its grade's pool is exhausted."""
    if not enabled or per_grade <= 0 or not path.exists():
        return {}
    try:
        pool = json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"WARN: Could not load {source} pool ({e}) — daily injection skipped.")
        return {}

    day_num = datetime.date.fromisoformat(today).toordinal()
    picks = {}
    for g in grades:
        grade_pool = sorted(
            (q for q in pool if q.get("grade") == g and q.get("_source") == source),
            key=lambda q: q.get("_sourceId") or "",
        )
        if not grade_pool:
            continue
        start = (day_num * per_grade) % len(grade_pool)
        picks[g] = [grade_pool[(start + i) % len(grade_pool)] for i in range(per_grade)]
    return picks


def _gsm8k_daily_picks(today):
    return _daily_pool_picks(today, EXTENDED_POOL_PATH, GSM8K_DAILY_GRADES,
                             GSM8K_DAILY_SOURCE, GSM8K_DAILY_PER_GRADE,
                             GSM8K_DAILY_ENABLED)


def _edumath_daily_picks(today):
    return _daily_pool_picks(today, EDUMATH_LIBRARY_PATH, EDUMATH_DAILY_GRADES,
                             EDUMATH_DAILY_SOURCE, EDUMATH_DAILY_PER_GRADE,
                             EDUMATH_DAILY_ENABLED)


def _gsm8k_translate_batch(picks):
    """One small LLM call: translate each picked question to Canadian French
    and give it a short quiz title. Returns {_sourceId: {"fr":..., "title":...}}.
    Fails soft — injection still happens with English FR fallback."""
    picked = [q for g in sorted(picks) for q in picks[g]]
    if not picked:
        return {}
    numbered = "\n".join(f"{i+1}. {q['question']}" for i, q in enumerate(picked))
    prompt = (
        "For each numbered English math word problem below, provide a natural Canadian "
        "French translation and a short kid-friendly title (2-4 words, English). "
        "Keep all numbers identical. Output ONLY a JSON array, one object per problem, "
        'in order: [{"fr": "...", "title": "..."}, ...]\n\n' + numbered
    )
    try:
        raw = call_free_llm(prompt)
        if not raw:
            return {}
        raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
        raw = re.sub(r"\s*```$", "", raw)
        arr = json.loads(raw)
        out = {}
        for i, q in enumerate(picked):
            item = arr[i] if isinstance(arr, list) and i < len(arr) else {}
            out[q.get("_sourceId")] = {
                "fr": (item.get("fr") or "").strip() if isinstance(item, dict) else "",
                "title": (item.get("title") or "").strip() if isinstance(item, dict) else "",
            }
        return out
    except Exception as e:
        print(f"WARN: GSM8K translation batch failed ({e}) — using English fallback for FR.")
        return {}


def _gsm8k_item_md(q, num, fr, title):
    """Render one pool question as a quiz markdown item, matching the exact
    format produced by the LLM prompt (parsed by validate_quiz.py and the
    front-end HELPERS_JS)."""
    diff = str(q.get("_difficulty") or "medium").strip().lower()
    diff_tag = {"easy": "Easy", "medium": "Medium", "hard": "Hard"}.get(diff, "Medium")
    question = re.sub(r"\s+", " ", str(q.get("question") or "")).strip()
    choices = [re.sub(r"\s+", " ", str(c)).strip() for c in (q.get("choices") or [])]
    answer = str(q.get("answer") or "").strip()
    if len(choices) != 4 or answer not in choices:
        return None  # defensive: only inject well-formed MC questions
    labels = ["A", "B", "C", "D"]
    choice_str = "   ".join(f"{labels[i]}) {c}" for i, c in enumerate(choices))
    hint = re.sub(r"\s+", " ", str(q.get("hint") or "Read the problem carefully.")).strip()
    steps = [re.sub(r"\s+", " ", str(s)).strip() for s in (q.get("steps") or [])] or ["Read the problem carefully."]
    fr_line = re.sub(r"\s+", " ", str(fr or "(French translation unavailable)")).strip()
    return (
        f"{num}. **[{diff_tag}] {title or 'Word Problem'}**\n"
        f"   - EN: {question}\n"
        f"   - FR: {fr_line}\n"
        f"   - Choices: {choice_str}\n"
        f"   - Hint: {hint}\n"
        f"   - Steps:\n"
        + "".join(f"     - {s}\n" for s in steps)
        + f"   - Answer: {answer}\n"
    )


def _replace_item(section, new_item, difficulty, prefer_last=True):
    """Replace a numbered item in a grade section whose [Difficulty] tag
    matches `difficulty`. prefer_last=True replaces the LAST match (fallback:
    last item); prefer_last=False replaces the FIRST match (fallback: first
    item) — used by the second pool injector so two curated picks in one
    grade don't overwrite each other when they share a difficulty. Keeps the
    item count and the Easy→Medium→Hard ordering intact."""
    matches = list(re.finditer(r"^(\d+)\.\s*\*\*\[(\w+)\]", section, re.MULTILINE))
    if not matches:
        return section, None
    ordered = list(reversed(matches)) if prefer_last else matches
    target = next(
        (m for m in ordered if m.group(2).lower() == str(difficulty).lower()),
        matches[-1] if prefer_last else matches[0],
    )
    idx = matches.index(target)
    end = matches[idx + 1].start() if idx + 1 < len(matches) else len(section)
    new_item = re.sub(r"^\d+\.", target.group(1) + ".", new_item, count=1)
    return section[:target.start()] + new_item + section[end:], target


def _inject_pool_daily_questions(text, today, picks, prefer_last, label):
    """Swap one LLM-generated item per covered grade for a curated pool
    question. Runs AFTER review_and_fix_quiz so curated content is never
    rewritten by the review pass."""
    if not picks:
        return text
    translations = _gsm8k_translate_batch(picks)
    total = 0
    for grade, qs in picks.items():
        code = f"G{grade}"
        m = re.search(rf"## {code}\n(.*?)(?=\n## |\Z)", text, re.DOTALL)
        if not m:
            continue
        section = m.group(1)
        for q in qs:
            meta = translations.get(q.get("_sourceId")) or {}
            item = _gsm8k_item_md(q, 0, meta.get("fr") or "", meta.get("title"))
            if not item:
                continue
            section, target = _replace_item(section, item, q.get("_difficulty"),
                                            prefer_last=prefer_last)
            if target is not None:
                total += 1
        new_text, n = re.subn(
            rf"(## {code}\n).*?(?=\n## |\Z)",
            lambda mm: mm.group(1) + section,
            text, count=1, flags=re.DOTALL,
        )
        if n:
            text = new_text
    if total:
        print(f"INFO: Injected {total} {label} question(s) into the daily quiz (grades {sorted(picks)}).")
    return text


def inject_gsm8k_daily_questions(text, today):
    return _inject_pool_daily_questions(
        text, today, _gsm8k_daily_picks(today), prefer_last=True, label="GSM8K")


def inject_edumath_daily_questions(text, today):
    """Grades 3-5 draw from data/edumath-daily-library.json. Runs after the
    GSM8K pass and replaces the FIRST matching-difficulty item so the two
    curated picks don't overwrite each other in grades 4-5."""
    return _inject_pool_daily_questions(
        text, today, _edumath_daily_picks(today), prefer_last=False, label="EDUMATH")


def extract_qa_pairs(content):
    """Extract aligned (question, answer) lists from a grade section.

    Parses each numbered question block separately so questions and answers
    always stay paired — even if the LLM writes extra '- Answer:' lines inside
    the Steps list (which previously shifted all following answers).
    """
    qs, ans = [], []
    blocks = re.split(r'^\s*\d+\.\s', content, flags=re.MULTILINE)[1:]
    for block in blocks:
        en_m = re.search(r'^(\s*)-\s*EN:\s*(.+)', block, re.MULTILINE)
        if not en_m:
            continue
        en_indent = en_m.group(1)
        answer_lines = re.findall(r'^(\s*)-\s*Answer:\s*(.+?)\s*$', block, re.MULTILINE)
        # The real answer is a direct child (same indent as EN); nested ones
        # inside Steps are indented deeper. Take the last same-level match.
        same_level = [a for ind, a in answer_lines if ind == en_indent]
        if same_level:
            answer = same_level[-1]
        elif answer_lines:
            answer = answer_lines[-1][1]
        else:
            # Question with no Answer line: keep a placeholder so the
            # remaining questions stay aligned with the page's numbering.
            answer = ''
        qs.append(en_m.group(2).strip())
        ans.append(answer.strip())
    return qs, ans


def upsert_quiz_to_supabase(quiz_id, questions, answers):
    api_base     = os.environ.get("PUBLIC_API_BASE", "").strip().rstrip("/")
    service_role = os.environ.get("SUPABASE_SERVICE_ROLE", "").strip()
    if not api_base or not service_role:
        print("INFO: API/service-role env vars not set — skipping quiz DB insert.")
        return
    try:
        import httpx
        r = httpx.post(
            f"{api_base}/api/upsert-quiz",
            json={"quizId": quiz_id, "questions": questions, "answers": answers},
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {service_role}",
            },
            timeout=15,
        )
        if r.status_code == 200:
            print(f"INFO: Quiz {quiz_id} saved via API.")
        else:
            print(f"WARN: upsert-quiz returned {r.status_code}: {r.text}")
    except Exception as e:
        print(f"WARN: Could not save quiz {quiz_id}: {e}")


def _local_llm_reachable(timeout=2):
    """Fast TCP probe so paid providers are skipped only when the local server is up."""
    if os.getenv("LOCAL_LLM", "1").strip().lower() in ("0", "false", "off"):
        return False
    try:
        import socket, urllib.parse
        u = urllib.parse.urlparse(LOCAL_LLM_URL)
        with socket.create_connection((u.hostname or "127.0.0.1", u.port or 80), timeout=timeout):
            return True
    except Exception:
        return False


def call_local_llm(prompt):
    """Call the local llama.cpp OpenAI-compatible server for free generation."""
    if not (OpenAI and _local_llm_reachable()):
        return None
    try:
        print(f"INFO: Using local LLM {LOCAL_LLM_MODEL} at {LOCAL_LLM_URL}.")
        client = OpenAI(base_url=LOCAL_LLM_URL, api_key="local", timeout=600, max_retries=1)
        resp = client.chat.completions.create(
            model=LOCAL_LLM_MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=8192,
        )
        text = (resp.choices[0].message.content or "").strip()
        if text:
            return text
        print("WARN: Local LLM returned empty text.")
    except Exception as e:
        print(f"WARN: Local LLM call failed ({e}).")
    return None


def call_gemini_llm(prompt):
    """Call Gemini for generation or lower-cost secondary tasks."""
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    gemini_model = os.environ.get("GEMINI_MODEL", "gemini-3.5-flash").strip() or "gemini-3.5-flash"
    if not (genai and gemini_key):
        return None
    try:
        print(f"INFO: Using Gemini {gemini_model} for LLM generation.")
        client = genai.Client(api_key=gemini_key)
        last_error = None
        for attempt in range(1, 4):
            try:
                resp = client.models.generate_content(
                    model=gemini_model,
                    contents=prompt,
                )
                text = (getattr(resp, "text", None) or "").strip()
                if text:
                    return text
                print(f"WARN: Gemini returned empty text (attempt {attempt}).")
            except Exception as e:
                last_error = e
                msg = str(e)
                if "UNAVAILABLE" in msg or "503" in msg:
                    print(f"WARN: Gemini overloaded (attempt {attempt}) — retrying...")
                    import time
                    time.sleep(2 * attempt)
                    continue
                raise
        print(f"WARN: Gemini failed after retries ({last_error}).")
    except Exception as e:
        print(f"WARN: Gemini call failed ({e}).")
    return None


def call_llm(prompt, allow_gemini_fallback=True):
    """Call the local LLM if reachable, else OpenAI gpt-4o with Gemini as backup."""
    text = call_local_llm(prompt)
    if text:
        return text
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()

    if OpenAI and openai_key:
        try:
            print("INFO: Using OpenAI gpt-4o for generation.")
            os.environ["OPENAI_API_KEY"] = openai_key
            client = OpenAI(timeout=600, max_retries=2)
            resp = client.chat.completions.create(
                model="gpt-4o",
                messages=[{"role": "user", "content": prompt}],
                max_tokens=16384,
            )
            return resp.choices[0].message.content.strip()
        except Exception as e:
            msg = str(e)
            recoverable = "insufficient_quota" in msg or "credit_balance_exhausted" in msg or getattr(e, "status_code", None) == 429
            if not (allow_gemini_fallback and recoverable):
                raise
            print(f"WARN: OpenAI generation unavailable ({e}) — trying Gemini.")
            return call_gemini_llm(prompt)
    if allow_gemini_fallback:
        return call_gemini_llm(prompt)
    return None


def call_free_llm(prompt):
    """Free/cheap LLM for secondary tasks: review, translation, titles."""
    text = call_local_llm(prompt) or call_gemini_llm(prompt)
    return text if text else call_llm(prompt)


def _require_llm_available(context):
    """Confirm at least one configured LLM provider can generate the quiz."""
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if _local_llm_reachable():
        return "local"
    if (OpenAI and openai_key) or (genai and gemini_key):
        return openai_key or gemini_key
    if openai_key and not OpenAI:
        print(f"ERROR: {context}: OPENAI_API_KEY is set but the openai SDK failed to import "
              f"(likely a dependency version conflict, e.g. httpx/anyio).", file=sys.stderr)
    elif gemini_key and not genai:
        print(f"ERROR: {context}: GEMINI_API_KEY is set but the google-genai SDK failed to import.", file=sys.stderr)
    else:
        print(f"ERROR: {context}: no LLM available — start the local server "
              f"(Start-Qwen.bat) or set OPENAI_API_KEY / GEMINI_API_KEY.", file=sys.stderr)
    sys.exit(1)


def _normalize_llm_markdown(text):
    """Repair systematic local-model deviations that don't need an LLM pass:
    'Answer: B) 12' -> 'Answer: 12', comma-separated choices -> two-space separated,
    trailing line whitespace -> stripped."""
    text = re.sub(r'(-\s*Answer:\s*)[A-D]\)\s*', r'\1', text, flags=re.IGNORECASE)
    text = re.sub(
        r'(-\s*Choices:)([^\n]+)',
        lambda m: m.group(1) + re.sub(r',\s*(?=[A-D]\))', '  ', m.group(2)),
        text, flags=re.IGNORECASE)
    return re.sub(r'[^\S\n]+\n', '\n', text)


def _extract_grade_section(text, code):
    """Pull a single '## Gx' block out of LLM output, tolerating stray text."""
    m = re.search(rf'## {re.escape(code)}[^\S\n]*\n(.*?)(?=\n## |\Z)', text, re.DOTALL)
    return m.group(0).strip() if m else ""


def generate_daily_text_chunked(grade_curriculum, today, enc_theme, story_setting):
    """Local-LLM path: generate one grade per call so output fits the context
    window, then stitch sections into the same markdown the paid path produces.
    Returns the assembled markdown text, or None if nothing generated."""
    if not _local_llm_reachable():
        return None

    rules = """CRITICAL RULES — violations will break the quiz:

1. ANSWER FORMATTING:
   - The Answer field must be the EXACT FULL TEXT of the correct choice. Copy it verbatim.
   - NEVER include the choice letter in Answer: write "Answer: 12", NOT "Answer: B) 12".
   - NEVER strip units, abbreviate, or add trailing periods.
   - The Answer line appears EXACTLY ONCE per problem, as its LAST line.
   - NEVER write "Answer:" inside the Steps list.
   - Choices line: separate options with TWO spaces (A) x  B) y) — never commas.

2. MATH ACCURACY:
   - Solve each problem yourself before writing the answer. Double-check the arithmetic.
   - The correct answer MUST appear as exactly one of the four choices.
   - All four choices must be plausible; no two choices start with the same number.
   - Division problems must have whole-number results only.

3. CONTENT:
   - Match the curriculum for this grade. No topics above grade level.
   - Canadian contexts: loonies/toonies, hockey, Tim Hortons, snowfall (cm), school supplies in CAD.
   - Short, friendly, age-appropriate language. Both English and French.
   - Hint: teach the METHOD using DIFFERENT numbers (never the problem's own numbers).
   - Steps: worked example with DIFFERENT numbers — never solve the actual problem.
   - Every EN/FR line must be a COMPLETE question ending with "?" or ".".

OUTPUT RULES:
- Output ONLY the '## {CODE}' section — no '# Daily Math' title, no other grades,
  no preamble, no closing remarks, no markdown code fences.
- Write each '## ' header with nothing after the grade code on the same line."""

    fmt = """FORMAT (follow exactly):

## {CODE}
1. **[Easy] Title**
   - EN: problem in English
   - FR: same problem in French
   - Choices: A) ...  B) ...  C) ...  D) ...
   - Hint: one-line hint using different numbers
   - Steps:
     - step 1
     - step 2
   - Answer: [COPY exact text of correct choice]
[...problems 2-10, same format]"""

    sections = []
    for code in GRADE_CODES:
        prompt = f"""Create daily math problems for Canadian students, {code} only.
Generate EXACTLY 10 problems for {code} (4 Easy, 4 Medium, 2 Hard), in that order.
{grade_curriculum}

{rules.format(CODE=code)}

{fmt.format(CODE=code)}
"""
        block = ""
        for attempt in range(1, 4):
            raw = call_local_llm(prompt)
            cand = _extract_grade_section(raw, code) if raw else ""
            n = len(re.findall(r'^\s*\d+\.', cand, re.M))
            if n > len(re.findall(r'^\s*\d+\.', block, re.M)):
                block = cand
            if n >= 10:
                break
            print(f"WARN: {code} attempt {attempt} produced {n}/10 questions — retrying.")
        if block:
            sections.append(block)
        else:
            print(f"WARN: {code} could not be generated after retries.")

    extra = call_local_llm(
        "Write two short blocks for a kids' math site. Output EXACTLY this format, nothing else:\n\n"
        "## Today's Encouragement\n"
        "One cheerful sentence (10-16 words, English only). No emojis.\n"
        f"Theme: {enc_theme}. Do NOT start with \"Every problem you...\".\n\n"
        "## Mini Story of Kindness\n"
        "A 3-4 sentence story about a child helping someone in Canada "
        f"(English, Grade 3 reading level). Setting: {story_setting}."
    )
    if extra:
        sections.append(extra.strip())

    if not sections:
        return None
    text = f"# Daily Math - {today}\n\n" + "\n\n".join(sections)
    # Normalize line endings: trailing spaces break section/answer parsing.
    return re.sub(r'[^\S\n]+\n', '\n', text)


def safe_generate_today(target_date=None):
    _require_llm_available("safe_generate_today")

    # `target_date` (YYYY-MM-DD) lets the local daily task backfill a missed
    # day; without it we generate today's quiz.
    today = target_date or datetime.date.today().isoformat()
    slug = today
    md_path = DAILY_DIR / f"{slug}.md"
    html_path = DAILY_DIR / f"{slug}.html"

    if html_path.exists() and html_path.stat().st_size > 1000:
        print(f"INFO: {html_path.name} already exists ({html_path.stat().st_size} bytes) — skipping OpenAI generation.")
        if md_path.exists():
            text = md_path.read_text(encoding="utf-8")
            grade_sections = parse_grade_sections(text)
            for code in GRADE_CODES:
                content = grade_sections.get(code, "")
                if content:
                    qs, ans = extract_qa_pairs(content)
                    upsert_quiz_to_supabase(f"{today}-{code}", qs, ans)
        rebuild_index_and_sitemap()
        return

    # Generate all 12 grades every day so no student is ever left without a quiz.
    _all_grades = ["G1","G2","G3","G4","G5","G6","G7","G8","G9","G10","G11","G12"]
    featured_grades_str = ", ".join(_all_grades)

    grade_curriculum = """
CANADIAN MATH CURRICULUM GUIDE — use this to calibrate each problem:
  G1 (Grade 1): counting to 100, addition/subtraction within 20, skip counting by 2s/5s/10s, comparing numbers, coin recognition (pennies/nickels/dimes)
  G2 (Grade 2): addition/subtraction within 100, telling time (hour/half-hour), measuring length (cm/m), simple patterns, counting coins to $1
  G3 (Grade 3): multiplication tables (2,3,4,5,10), basic division, fractions (1/2,1/3,1/4), perimeter of simple shapes, reading simple graphs, missing-factor equations (e.g., __ × 5 = 20)
  G4 (Grade 4): all multiplication tables to 9×9, long division with remainders, decimal place value (tenths/hundredths), comparing fractions, area of rectangles, elapsed time, missing-factor multiplication/division equations (e.g., 36 ÷ __ = 9), simple table-of-information word problems
  G5 (Grade 5): multi-digit multiplication/division, adding/subtracting fractions with like denominators, decimal operations, percentage intro (50%, 25%, 10%), volume of rectangular prism, missing-factor equations with larger numbers, table-of-information word problems
  G6 (Grade 6): fraction multiplication/division, ratios and rates, percent of a number, integers intro (positive/negative), order of operations (BEDMAS), simple algebraic expressions, table-of-information word problems with multiple steps
  G7 (Grade 7): integer operations (all four), fraction and decimal fluency, percentage problems (discount/tax/tip), one-step linear equations, surface area, data/probability, table-of-information word problems requiring inference from 2-3 given facts
  G8 (Grade 8): two-step linear equations, square roots and perfect squares, Pythagorean theorem (simple), percent increase/decrease, slope intro, mean/median/mode
  G9 (Grade 9): linear equations and inequalities, polynomials (add/subtract/multiply), graphing lines (slope-intercept), similar triangles, trigonometry intro (SOH-CAH-TOA), statistics
  G10 (Grade 10): quadratic equations (factoring, completing the square), systems of equations, circle geometry, trigonometry (all ratios), surface area and volume of 3D shapes
  G11 (Grade 11): functions (linear/quadratic/exponential), logarithms intro, sequences and series, financial math (compound interest, annuities), trigonometric identities
  G12 (Grade 12): advanced functions (polynomial/rational/trig), derivatives intro (rates of change), combinations and permutations, vectors intro, probability distributions"""

    # Rotate encouragement themes and story settings by weekday so the daily
    # message doesn't converge on the same reworded sentence every day.
    _enc_themes = [
        "having the courage to try hard things",
        "curiosity — asking questions is how discoveries happen",
        "mistakes are proof your brain is growing",
        "practice makes progress, not perfection",
        "celebrating how far you have already come",
        "noticing the math hiding all around you",
        "helping someone else learn makes you both stronger",
    ]
    _story_settings = [
        "at a hockey rink",
        "on a snowy school morning",
        "at the public library",
        "helping a grandparent at home",
        "on the school bus",
        "at a community garden",
        "at a local farmers' market",
    ]
    _dow = datetime.date.fromisoformat(today).weekday()
    enc_theme = _enc_themes[_dow]
    story_setting = _story_settings[_dow]

    prompt = f"""Create daily math problems for Canadian students, Grades 1–12.
You MUST generate ALL 12 grades (G1 through G12) — do NOT stop early.
Each grade: EXACTLY 10 problems (4 Easy, 4 Medium, 2 Hard). Order: Easy first, then Medium, then Hard.
{grade_curriculum}

CRITICAL RULES — violations will break the quiz:

1. ANSWER FORMATTING (most common bug — READ CAREFULLY):
   - The Answer field must be the EXACT FULL TEXT of the correct choice. Copy-paste it verbatim.
   - If the correct choice is "$6.75", write Answer: $6.75 (NOT "675" or "6.75")
   - If the correct choice is "1/4", write Answer: 1/4 (NOT "14")
   - If the correct choice is "3:30", write Answer: 3:30 (NOT "330")
   - If the correct choice is "0.3", write Answer: 0.3 (NOT "03")
   - If the correct choice is "17 cents", write Answer: 17 cents (NOT "17")
   - If the correct choice is "5 cm", write Answer: 5 cm (NOT "5")
   - If the correct choice is "x = 4", write Answer: x = 4 (NOT "x" or "4")
   - If the correct choice is "2 hours", write Answer: 2 hours (NOT "2")
   - If the correct choice is "(x + 2)(x + 3)", write Answer: (x + 2)(x + 3) (NOT "(x")
   - NEVER strip units, NEVER abbreviate, NEVER add trailing periods.
   - NEVER write just the number — always include the unit if the choice has one.
   - The Answer line appears EXACTLY ONCE per problem, as its LAST line.
   - NEVER write "Answer:" inside the Steps list. Steps end with the worked example's
     result written as a plain step (e.g., "- So the result is 8."), NOT as "- Answer: 8".

2. MATH ACCURACY:
   - Solve each problem yourself before writing the answer. Double-check the arithmetic.
   - The correct answer MUST appear as exactly one of the four choices.
   - All four choices must be plausible (no obviously silly options).
   - No two choices may start with the same number (never offer both "9" and "9 remainder 2",
     or both "16" and "16 hours 30 minutes" — kids could be graded wrong).
   - Division problems must have whole-number results only.

3. CONTENT:
   - Match curriculum for each grade. No topics above grade level.
   - Include missing-factor equations and table-of-information word problems according to the grade curriculum above.
     Examples by grade:
     - G3: __ × 5 = 20 (Answer: 4)
     - G4: 36 ÷ __ = 9 (Answer: 4); or a small table of snack prices then "How much for 2 cookies and 1 juice?"
     - G5: __ × 18 = 108 (Answer: 6); or a table showing items, quantities, and prices
     - G6-G7: tables with 2-3 facts requiring a multi-step calculation
   - Canadian contexts: loonies/toonies, hockey, Tim Hortons, snowfall (cm), school supplies in CAD.
   - Short, friendly, age-appropriate language. Both English and French.
   - Hint: teach the METHOD using DIFFERENT numbers (never the actual problem's numbers).
   - Steps: worked example with DIFFERENT numbers — never solve the actual problem.

4. COMPLETENESS:
   - You MUST output all sections: G1, G2, G3, G4, G5, G6, G7, G8, G9, G10, G11, G12.
   - Each grade MUST have exactly 10 numbered problems.
   - Do NOT stop or summarize. Write every problem in full.
   - NEVER truncate a problem mid-sentence (bad: "Solve the" — every EN/FR line must be a
     complete question ending with "?" or ".").

FORMAT (follow exactly — no deviations):

# Daily Math - {today}

## G1
1. **[Easy] Title**
   - EN: problem in English
   - FR: same problem in French
   - Choices: A) ...  B) ...  C) ...  D) ...
   - Hint: one-line hint using different numbers
   - Steps:
     - step 1
     - step 2
   - Answer: [COPY exact text of correct choice]
[...problems 2-10]

## G2
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G3
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G4
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G5
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G6
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G7
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G8
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G9
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G10
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G11
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## G12
[10 problems: 4 Easy, 4 Medium, 2 Hard]

## Today's Encouragement
One cheerful sentence (10–16 words, English only). No emojis.
Today's theme: {enc_theme}. Do NOT start with "Every problem you..." — write something fresh.

## Mini Story of Kindness
A 3–4 sentence story about a child helping someone in Canada (English, Grade 3 reading level).
Today's setting: {story_setting}. Vary the child's name and community each day.

FINAL CHECK before outputting: Verify you have 12 grade sections (G1-G12), each with exactly 10 problems, every Answer exactly matches one of its Choices, every problem has EXACTLY ONE Answer line (none inside Steps), every question is a complete sentence, and no two choices in a problem start with the same number.
"""
    # (original prompt replaced — keep variable name for compatibility)
    _unused_prompt = f"""
"""

    try:
        chunked = (_local_llm_reachable()
                   and os.getenv("LOCAL_LLM_CHUNKED", "1").strip().lower() not in ("0", "false", "off"))
        if chunked:
            print("INFO: Local LLM detected — generating one grade per call to fit the context window.")
            text = generate_daily_text_chunked(grade_curriculum, today, enc_theme, story_setting)
        else:
            text = call_llm(prompt)
        if not text:
            print("WARN: LLM returned empty text; skipping page write.")
            return
        text = _normalize_llm_markdown(text)

        # Auto-fix common LLM answer issues before saving
        text = auto_fix_answers(text)

        # Check for missing grades and retry if needed
        grade_sections = parse_grade_sections(text)
        missing = [g for g in GRADE_CODES if not grade_sections.get(g, "").strip()]
        if missing:
            print(f"WARN: LLM output missing {len(missing)} grades: {missing}. Retrying for missing grades...")
            missing_prompt = prompt.replace(
                "For ALL grades: generate exactly 10 problems each",
                f"For ONLY these grades: {', '.join(missing)} — generate exactly 10 problems each"
            )
            extra_text = call_llm(missing_prompt)
            if extra_text:
                extra_text = auto_fix_answers(extra_text)
                text = text.rstrip() + "\n\n" + extra_text.strip()
                grade_sections = parse_grade_sections(text)
                still_missing = [g for g in GRADE_CODES if not grade_sections.get(g, "").strip()]
                if still_missing:
                    print(f"WARN: Still missing after retry: {still_missing}")
                else:
                    print(f"INFO: All 12 grades now present after retry.")

        # Second AI review pass: fix any validation errors before publishing
        text = review_and_fix_quiz(text)

        # Phase 3: swap in curated pool questions (GSM8K for grades 4-7,
        # EDUMATH library for grades 3-5)
        text = inject_gsm8k_daily_questions(text, today)
        text = inject_edumath_daily_questions(text, today)
        text = inject_daily_challenges(text, today, _replace_item)

        md_path.write_text(text + "\n", encoding="utf-8")

        page_html = generate_html_from_text(text, today)
        html_path.write_text(page_html, encoding="utf-8")
        print(f"INFO: Wrote {html_path}")

        grade_sections = parse_grade_sections(text)
        for code in GRADE_CODES:
            content = grade_sections.get(code, "")
            if content:
                qs, ans = extract_qa_pairs(content)
                upsert_quiz_to_supabase(f"{today}-{code}", qs, ans)
    except Exception as e:
        import traceback
        traceback.print_exc()
        # Don't fail the workflow on transient API timeouts — next run will retry
        if 'timeout' in str(e).lower() or 'connection' in str(e).lower():
            print(f"WARN: OpenAI temporarily unavailable ({e}). Will retry next scheduled run.")
            return
        print(f"ERROR: generation failed: {e}", file=sys.stderr)
        sys.exit(1)

def generate_html_from_text(text, today):
    grade_sections = parse_grade_sections(text)
    enc_m    = re.search(r"## Today's Encouragement\n(.*?)(?=\n## |\Z)", text, re.DOTALL)
    enc_text = enc_m.group(1).strip() if enc_m else "Every problem you solve makes your brain stronger."
    story_m  = re.search(r"## Mini Story of Kindness\n(.*?)(?=\n## |\Z)", text, re.DOTALL)
    story_text = story_m.group(1).strip() if story_m else ""

    all_sections_html = ""
    for code in GRADE_CODES:
        content = grade_sections.get(code, "")
        if not content:
            continue
        sec_html = markdown2.markdown(content, extras=["tables", "fenced-code-blocks"])
        sec_html = render_challenge_diagrams(sec_html, int(code[1:]), today)
        sec_html = sec_html.replace('<ol>\n<li>', '<ol class="problems-list">\n<li>', 1)
        grade_num = code[1:]
        all_sections_html += (
            f'\n<div class="grade-section" data-grade="{code}" style="display:none">'
            f'\n<h2>Grade {grade_num} Problems</h2>\n{sec_html}\n</div>\n'
        )

    enc_html   = f'<h2>Today\'s Encouragement</h2>\n<blockquote class="encouragement"><p>{enc_text}</p></blockquote>'
    if story_text and markdown2 is None:
        raise RuntimeError("markdown2 is required for HTML generation — pip install markdown2")
    story_html = f'<h2>A Story of Kindness</h2>\n{markdown2.markdown(story_text)}' if story_text else ""

    page_html = f"""<!doctype html>
<html lang="en">
<head><meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{TITLE} - {today}</title><link rel="stylesheet" href="../styles.css"/>
<script src="https://cdn.jsdelivr.net/npm/canvas-confetti@1.9.3/dist/confetti.browser.min.js" defer></script></head>
<body>
<canvas id="math-canvas" aria-hidden="true"></canvas>
<header>
  <a href="../index.html">&#129518; {TITLE}</a>
  <span class="user-badge"></span>
</header>
<main class="container">
<h1>Daily Math &#8212; {today}</h1>
<div id="math-fact" style="background:var(--primary-light);border-left:4px solid var(--primary);padding:12px 16px;border-radius:8px;margin-bottom:16px;font-size:.92rem"></div>
<div id="review-section"></div>
{all_sections_html}
{enc_html}
{story_html}
<div id="reminder-btn-wrap" style="margin:12px 0"></div>
<div id="corrective-feedback" style="margin:16px 0"></div>
<div id="quiz-feelings"></div>
<section class="hero" id="quiz-box">
  <h2>Test Yourself! &#128221;</h2>
  <div id="quiz-progress" style="display:none;margin-bottom:10px"></div>
  <div id="quiz-timer" style="display:none;font-size:1.1rem;font-weight:700;color:var(--primary);margin-bottom:8px">&#9201; <span id="timer-display"></span></div>
  <p id="hello">Log in and select your grade &#8212; problems will appear above!</p>
  <form id="quiz" aria-label="Enter answers">
    <ol id="quiz-inputs"></ol>
    <button type="submit">Submit &amp; Earn Points &#127775;</button>
  </form>
  <p id="result"></p>
  <p id="streak-msg" style="margin-top:8px;font-size:.95rem;color:var(--muted)"></p>
</section>
<p class="back"><a href="../index.html">&#8592; Back to Home</a> &nbsp;&middot;&nbsp; <a href="../profile.html">&#128202; My Progress</a> &nbsp;&middot;&nbsp; <a href="../leaderboard.html">&#11088; Math Stars</a></p>
</main>
<footer>&#169; {datetime.date.today().year} &#8226; Free math practice for kids &#8226; Moncton, NB</footer>
<script>
  window.DMK_API  = '{PUBLIC_API}';
  window.DMK_ROOT = '../';
</script>
<script src="../scripts/app.js?v=2"></script>
<script src="../scripts/math-facts.js"></script>
<script src="../scripts/goals.js"></script>
<script>
  const QUIZ_DATE = '{today}';
  let QUIZ_ID = QUIZ_DATE + '-G3';
  let _timerTick = null;
  function _startTimerUI() {{
    const timerEl = document.getElementById('quiz-timer');
    const dispEl  = document.getElementById('timer-display');
    if (!timerEl || !dispEl) return;
    dmkTimer.begin();
    dispEl.textContent = dmkTimer.fmt(dmkTimer.elapsed());
    timerEl.style.display = 'block';
    if (_timerTick) return;
    _timerTick = setInterval(() => {{
      dispEl.textContent = dmkTimer.fmt(dmkTimer.elapsed());
    }}, 1000);
  }}
  function buildQuizInputs() {{
    const grade = (window.QUIZ_ID || QUIZ_ID).replace(/^.*-(G\\d+)$/, '$1');
    const section = document.querySelector('.grade-section[data-grade="' + grade + '"]');
    const count = section ? section.querySelectorAll('.problems-list > li').length : 5;
    const ol = document.getElementById('quiz-inputs');
    ol.innerHTML = '';
    for (let i = 1; i <= count; i++) {{
      const li = document.createElement('li');
      li.style.display = 'none';
      li.innerHTML = '<input name="q' + i + '" type="hidden">';
      ol.appendChild(li);
    }}
  }}
  document.addEventListener('DOMContentLoaded', () => {{
    showGradeProblems();
    buildQuizInputs();
    resumeOrLockQuiz();
    renderFeelingsCheckin('quiz-feelings');
    renderReviewSection('review-section');
    renderReminderButton('reminder-btn-wrap');
    document.addEventListener('click', function _startClick(e) {{
      if (e.target.closest('#start-test-btn') && getUser()) {{ startTest(); document.removeEventListener('click', _startClick); }}
      else if (e.target.closest('#start-test-btn')) {{ startTest(); }}
    }});
  }});
  var _submitting = false;
  document.getElementById('quiz').addEventListener('submit', async function(e) {{
    e.preventDefault();
    if (_submitting) return;
    _submitting = true;
    const qid = window.QUIZ_ID || QUIZ_ID;
    const grade = qid.replace(/^.*-(G\\d+)$/, '$1');
    const section = document.querySelector('.grade-section[data-grade="' + grade + '"]');
    const lis = section ? section.querySelectorAll('.problems-list > li') : [];
    const qCount = lis.length || 5;
    const qKeys = [];
    for (let i = 1; i <= qCount; i++) qKeys.push('q' + i);
    qKeys.forEach((k, i) => {{
      const sel = lis[i] ? (lis[i].dataset.selected || '') : '';
      const input = document.querySelector('input[name="' + k + '"]');
      if (input) input.value = sel;
    }});
    const answers = qKeys.map(k => {{
      const inp = document.querySelector('input[name="' + k + '"]');
      return inp ? inp.value.trim() : '';
    }});
    const resultEl = document.getElementById('result');
    resultEl.textContent = 'Submitting\u2026';
    const submitBtn = document.querySelector('#quiz button[type="submit"]');
    if (submitBtn) {{ submitBtn.disabled = true; submitBtn.textContent = 'Submitting\u2026'; }}
    const secs = dmkTimer.stop();
    const timerEl = document.getElementById('quiz-timer');
    if (timerEl) timerEl.style.display = 'none';
    const ok = await submitQuizAnswers(qid, answers, resultEl, secs || null);
    if (ok) {{
      dmkTimer.reset();
      markDayDone(qid);
      setQuizState(qid, 'done');
      store.set('dmk_active_quiz_url', null);
      if (submitBtn) {{ submitBtn.disabled = true; submitBtn.textContent = 'Submitted'; }}
      try {{
        const u2 = getUser();
        const dates = u2 ? await fetchSubmissionDates(u2.userId) : [];
        const streak = calcCurrentStreak(dates);
        const streakEl = document.getElementById('streak-msg');
        if (streakEl) streakEl.textContent = streak > 1
          ? '' + streak + '-day streak! Keep it up!'
          : 'Day 1 \u2014 great start!';
      }} catch(e) {{}}

      try {{
        const feedbackEl = document.getElementById('corrective-feedback');
        if (lis.length && feedbackEl) {{
          let html = '<h3 style="margin-bottom:10px">Your Results</h3><ol style="list-style:none;padding:0;margin:0">';
          answers.forEach((userAns, i) => {{
            const li = lis[i];
            const correct = li ? (li.dataset.answer || '').trim() : '';
            const q = li ? (li.dataset.question || '') : '';
            const isRight = userAns.trim().toLowerCase() === correct.toLowerCase();
            html += '<li style="margin:8px 0;padding:10px 14px;border-radius:10px;background:' +
              (isRight ? 'var(--success-light)' : 'var(--danger-light)') + ';border:1px solid ' +
              (isRight ? 'var(--success)' : 'var(--danger)') + '">';
            html += (isRight ? '&#9989;' : '&#10060;') + ' <strong>Q' + (i+1) + ':</strong> ' + (q || '(question ' + (i+1) + ')') + '<br>';
            html += 'Your answer: <strong>' + (userAns || '\u2014') + '</strong>';
            if (!isRight) html += ' &nbsp;&middot;&nbsp; Correct: <strong>' + correct + '</strong>';
            if (!isRight) html += '<br><span style="color:#6366f1;font-size:.85rem">Click Need Help? on this question to learn the method!</span>';
            html += '</li>';
          }});
          html += '</ol>';
          if (ok && ok.score != null) {{
            html += '<p style="margin-top:12px;font-size:1.1rem;font-weight:700">Score: ' + ok.score + ' / ' + ok.outOf + ' &mdash; +' + ok.points_earned + ' points earned</p>';
          }}
          feedbackEl.innerHTML = html;
          feedbackEl.scrollIntoView({{behavior:'smooth', block:'nearest'}});
        }}
      }} catch(e) {{}}
    }} else {{
      _submitting = false;
      if (submitBtn) {{ submitBtn.disabled = false; submitBtn.textContent = 'Submit Answers'; }}
    }}
  }});
</script>
{HELPERS_JS}
<script src="../scripts/math-helper.js"></script>
<script src="../scripts/feedback-widget.js"></script>
<script src="../scripts/math-bg.js"></script>
<script src="../scripts/extras.js"></script>
</body></html>"""
    return page_html

def rebuild_index_and_sitemap():
    pages = sorted(
        [p for p in DAILY_DIR.glob("*.html") if re.match(r'\d{4}-\d{2}-\d{2}\.html$', p.name)],
        key=lambda p: p.name, reverse=True
    )
    latest = pages[0].stem if pages else None
    today_link = f"daily/{latest}.html" if latest else None
    latest_link_html = (
        f"<a href='{today_link}'>Open today's problems</a>"
        if today_link else "First problems arrive after the first daily run."
    )
    recent_items = (
        "".join(f'<li><a href="daily/{p.name}">Daily Math - {p.stem}</a></li>' for p in pages[:30])
        if pages else "<li>No daily pages yet.</li>"
    )

    index_html = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8"/><meta name="viewport" content="width=device-width, initial-scale=1"/>
  <title>{TITLE} – Free Practice for Moncton Students</title>
  <meta name="description" content="Free daily math practice for kids in Grades 1–12. Earn points, build streaks, and see your ranking!"/>
  <link rel="stylesheet" href="styles.css"/>
</head>
<body>
  <canvas id="math-canvas" aria-hidden="true"></canvas>
  <header>
    <a href="index.html">{TITLE}</a>
    <span class="user-badge"></span>
  </header>
  <main class="container">
    <section class="hero">
      <h1>Practice a little every day</h1>
      <p>Five math problems posted daily across <strong>Grades 1–12</strong> — aligned to the Canadian curriculum. Simple, positive, and <strong>free</strong>.</p>
      <p id="latest-link"><strong>Latest:</strong> {latest_link_html}</p>
      <p id="join-cta" style="margin-top:10px">
        <button onclick="showRegModal()" style="font-size:1rem;padding:12px 22px">Join Free &amp; Track Your Progress</button>
      </p>
    </section>
    <div class="points-info">
      <strong>How points work:</strong> Complete a daily quiz to earn points — 1 point per correct answer, +3 bonus for a perfect score!
      Check <a href="profile.html">My Progress</a> to see how you're doing. Want more? Try <a href="practice.html">Practice Mode</a>!
    </div>
    <div style="background:linear-gradient(135deg,#f59e0b,#ef4444);color:#fff;border-radius:16px;padding:18px 20px;margin:16px 0;text-align:center;box-shadow:0 4px 15px rgba(239,68,68,.3)">
            <strong style="font-size:1.1rem">Prize Challenge!</strong>
      <p style="margin:6px 0 0;font-size:.95rem">Every student who earns <strong>300 points</strong> wins a <strong>$10 Walmart gift card!</strong></p>
      <p style="margin:4px 0 0;font-size:.82rem;opacity:.9">Earn points by doing daily quizzes &amp; practice sessions. Check your points on <a href="profile.html" style="color:#fff;font-weight:700">My Profile</a>.</p>
    </div>
    <div id="weekly-goal-home"></div>
    <div style="margin:12px 0" id="reminder-btn-wrap"></div>
    <section>
      <h2>Recent days</h2>
      <ul class="list">
        {recent_items}
      </ul>
    </section>
    <section style="margin-top:28px">
      <h2>About this site</h2>
      <p>Built for kids in <strong>Moncton, NB, Canada</strong> (and anywhere else!). Daily problems cover
         all topics from Grades 1–12 — generated fresh every day.</p>
    </section>
  </main>
  <footer>© {datetime.date.today().year} • Free math practice for kids • Moncton, NB</footer>
  <script>
    window.DMK_API  = '{PUBLIC_API}';
    window.DMK_ROOT = './';
  </script>
  <script src="scripts/app.js?v=2"></script>
  <script src="scripts/goals.js"></script>
  <script>
    (function() {{
      const u = getUser();
      if (u) document.getElementById('join-cta').style.display = 'none';
      renderWeeklyGoalWidget('weekly-goal-home');
    }})();
  </script>
<script src="scripts/feedback-widget.js"></script>
<script src="scripts/math-bg.js"></script>
<script src="scripts/extras.js"></script>
</body></html>"""
    (ROOT / "index.html").write_text(index_html, encoding="utf-8")

    repo = os.getenv("GITHUB_REPOSITORY", "YOUR_USERNAME/dailymathforkids")
    user, repo_name = (repo.split("/", 1) + [""])[:2]
    base_url = f"https://{user}.github.io/{repo_name}/"
    urls = (
        [base_url, base_url + "leaderboard.html"]
        + [base_url + f"daily/{p.name}" for p in sorted(DAILY_DIR.glob("*.html"))]
    )
    sitemap = ['<?xml version="1.0" encoding="UTF-8"?>',
               '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    sitemap += [f"  <url><loc>{u}</loc></url>" for u in urls]
    sitemap.append("</urlset>\n")
    (ROOT / "sitemap.xml").write_text("\n".join(sitemap), encoding="utf-8")
    print("INFO: Rebuilt index.html and sitemap.xml")

def generate_practice_pool():
    """Generate a pool of ChatGPT-powered practice questions for topics that
    algorithmic generators can't handle well: word problems, story problems,
    multi-step reasoning, proof & logic, real-world applications."""

    import json

    _require_llm_available("generate_practice_pool")

    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    pool_path = data_dir / "practice-pool.json"

    grade_curriculum = """
CANADIAN MATH CURRICULUM — calibrate each problem to these standards:
  G1: counting to 100, addition/subtraction within 20, skip counting, comparing numbers, coins
  G2: add/sub within 100, time (hour/half-hour), length (cm/m), patterns, counting coins to $1
  G3: multiplication (2-5,10), basic division, fractions (1/2,1/3,1/4), perimeter, simple graphs
  G4: all times tables to 9x9, long division, decimal place value, comparing fractions, area, elapsed time
  G5: multi-digit multiply/divide, fractions (like denominators), decimal ops, percent intro, volume
  G6: fraction multiply/divide, ratios/rates, percent of number, integers intro, BEDMAS, algebra intro
  G7: integer operations, fraction/decimal fluency, percent problems, one-step equations, surface area, probability
  G8: two-step equations, square roots, Pythagorean theorem, percent increase/decrease, slope, statistics
  G9: linear equations/inequalities, polynomials, graphing lines, similar triangles, trig intro, statistics
  G10: quadratics, systems of equations, circle geometry, trigonometry, surface area/volume of 3D shapes
  G11: functions, logarithms, sequences/series, financial math, trig identities
  G12: advanced functions, derivatives intro, combinations/permutations, vectors, probability distributions"""

    prompt = f"""Generate practice math questions for Canadian students (Grades 1-12).
{grade_curriculum}

Generate exactly 5 questions per grade (60 total). These must be:
- WORD PROBLEMS with real-life Canadian contexts (hockey, maple syrup, loonies/toonies, Tim Hortons, camping, school)
- Multi-step reasoning where possible
- Story-based and engaging for kids
- Include both English question and French translation
- Each question must have 4 multiple-choice answers
- Include a hint (don't give away answer) and 2 solution steps

Output as valid JSON (no markdown fences, no extra text). Format:
[
  {{
    "grade": 1,
    "topic": "Addition & Subtraction",
    "question": "English question text",
    "questionFr": "French translation",
    "choices": ["3", "5", "7", "8"],
    "answer": "5",
    "hint": "Think about adding the groups together",
    "steps": ["First add 2 + 3", "You get 5"]
  }},
  ...
]

RULES:
- answer must exactly match one of the choices
- Each grade should cover different topics from the curriculum
- Use age-appropriate language
- Make stories fun and relatable for Canadian kids
- For grades 9-12, include real-world application problems (budgeting, sports stats, construction, cooking)
"""

    def _pool_item_ok(q, grade):
        return (isinstance(q, dict)
                and str(q.get("answer")) in [str(c) for c in q.get("choices", [])]
                and len(set(map(str, q.get("choices", [])))) == 4)

    def _pool_grade_prompt(g):
        return f"""Generate practice math questions for Canadian students — Grade {g} ONLY.
{grade_curriculum}

Generate exactly 5 questions for grade {g}. These must be:
- WORD PROBLEMS with real-life Canadian contexts (hockey, maple syrup, loonies/toonies, Tim Hortons, camping, school)
- Story-based and engaging for kids
- Include both English question and French translation
- Each question must have 4 unique multiple-choice answers
- Include a hint (don't give away answer) and 2 solution steps

Output a valid JSON array only (no markdown fences, no extra text). Format:
[{{"grade": {g}, "topic": "...", "question": "...", "questionFr": "...",
  "choices": ["3", "5", "7", "8"], "answer": "5",
  "hint": "...", "steps": ["...", "..."]}}]

RULES: "answer" must be the verbatim text of one choice (never the choice letter);
different topics per question; age-appropriate language."""

    chunked = (_local_llm_reachable()
               and os.getenv("LOCAL_LLM_CHUNKED", "1").strip().lower() not in ("0", "false", "off"))
    if chunked:
        print("INFO: Local LLM detected — generating practice pool one grade per call.")
        questions = []
        for g in range(1, 13):
            batch = None
            for attempt in range(1, 3):
                raw = call_local_llm(_pool_grade_prompt(g))
                if not raw:
                    continue
                raw = re.sub(r'^```(?:json)?\s*', '', raw.strip())
                raw = re.sub(r'\s*```$', '', raw)
                try:
                    parsed = json.loads(raw)
                    if isinstance(parsed, list) and parsed:
                        batch = parsed
                        break
                except json.JSONDecodeError:
                    continue
            if not batch:
                print(f"WARN: practice pool — grade {g} produced no valid JSON after retries.")
                continue
            good = [q for q in batch if _pool_item_ok(q, g)]
            dropped = len(batch) - len(good)
            if dropped:
                print(f"WARN: practice pool — dropped {dropped} invalid question(s) for grade {g}.")
            questions.extend(good)
        if questions:
            pool_path.write_text(json.dumps(questions, indent=2, ensure_ascii=False), encoding="utf-8")
            print(f"INFO: Generated practice pool with {len(questions)} questions → {pool_path}")
        else:
            print("WARN: Local practice pool generation produced nothing; keeping existing pool.")
        return

    try:
        raw = call_llm(prompt)
        if not raw:
            print("WARN: LLM returned empty for practice pool.")
            return
        # Strip markdown code fences if present
        raw = re.sub(r'^```(?:json)?\s*', '', raw)
        raw = re.sub(r'\s*```$', '', raw)

        questions = json.loads(raw)
        if not isinstance(questions, list) or len(questions) < 10:
            print(f"WARN: Practice pool has only {len(questions)} questions — expected 60.")

        pool_path.write_text(json.dumps(questions, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"INFO: Generated practice pool with {len(questions)} questions → {pool_path}")
    except json.JSONDecodeError as e:
        print(f"WARN: Failed to parse practice pool JSON: {e}")
        print(f"Raw response: {raw[:500]}")
    except Exception as e:
        import traceback
        traceback.print_exc()
        print(f"WARN: Practice pool generation failed: {e} — continuing without it.")


if __name__ == "__main__":
    # Optional backfill: `python scripts/gen_site.py 2026-12-29` generates
    # that specific day's quiz instead of today's (idempotent — the
    # already-exists guard in safe_generate_today still applies).
    _target = sys.argv[1] if len(sys.argv) > 1 else None
    if _target:
        datetime.date.fromisoformat(_target)  # raises on malformed input
    safe_generate_today(_target)
    generate_practice_pool()
    rebuild_index_and_sitemap()
