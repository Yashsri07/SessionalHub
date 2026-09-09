from pathlib import Path
import re
from uuid import uuid4
from .models import (
    Question,
    RubricItem,
    CriterionScore,
    QuestionScore,
    StudentResult
)
from .ocr import (
    ocr_pdf,
    extract_pdf_text,
    extract_atomic_questions,
    extract_bcs401_20_questions,
    split_answer_sections,
    extract_roll_number
)
from .ollama import (
    infer_questions,
    create_rubric,
    score_answer
)
from .reporting import build_marksheet
from .store import exam_dir, read_json, write_json

def prepare_exam(exam_id: str) -> dict:
    base = exam_dir(exam_id)
    meta = read_json(
        base / "exam.json"
    )
    question_path = (
        base / "question-paper.pdf"
    )
    ocr = ocr_pdf(
        question_path,
        base / "question-paper-pages"
    )
    # Typed examination PDFs commonly contain
    # an accurate text layer. Prefer it.
    source_text = extract_pdf_text(question_path)
    # A scanned PDF has no useful embedded text layer.  Keep the OCR text as a
    # first-class input for every parser, not only the LLM fallback.  This is
    # especially important when another team member runs a clean clone.
    question_text = source_text if len(source_text.strip()) > 200 else ocr.text

    # --------------------------------------------------
    # QUESTION EXTRACTION
    # --------------------------------------------------
    # A 20-mark paper with A/B alternatives must be parsed
    # by the structured prompt below; a flat parser would
    # mistakenly count both alternatives.
    raw_questions = (
        # Use both sources for the known-paper signature: a PDF text layer can
        # omit its header while OCR still reads the question body (and vice
        # versa).
        extract_bcs401_20_questions(f"{source_text}\n{ocr.text}")
        if meta["total_marks"] == 20
        else []
    )
    if meta["total_marks"] != 20:
        raw_questions = extract_atomic_questions(
            question_text,
            meta["total_marks"]
        )
    if not raw_questions:
        raw_questions = infer_questions(
            question_text,
            meta["total_marks"]
        )
    questions = [
        Question.model_validate(item).model_dump()
        for item in raw_questions
    ]
    if not questions:
        raise ValueError(
            "No numbered questions were found. Verify OCR on this computer "
            "with `tesseract --version`, then upload a clear 300-DPI scan "
            "where question labels such as 1(a) and 2(a) are visible."
        )

    # --------------------------------------------------
    # FIXED STRUCTURE FOR 20 MARK PAPER
    #
    # Section A:
    # 1(a), 1(b), 1(c), 1(d), 1(e)
    #
    # Section B:
    # 2(a) OR 2(b)
    # 3(a) OR 3(b)
    # 4(a) OR 4(b)
    # 5(a) OR 5(b)
    # 6(a) OR 6(b)
    # --------------------------------------------------
    if meta["total_marks"] == 20:
        required_ids = {
            f"1({letter})"
            for letter in "abcde"
        }
        required_ids |= {
            f"{parent}({letter})"
            for parent in range(2, 7)
            for letter in "ab"
        }
        found_ids = {
            str(question["number"]).lower()
            for question in questions
        }
        missing = sorted(
            required_ids - found_ids
        )
        if missing:
            raise ValueError(
                "Could not extract every required question "
                "from this 20-mark paper. Missing: "
                + ", ".join(missing)
                + ". Use a clearer question-paper PDF; "
                "grading was not run."
            )
        questions = [
            question
            for question in questions
            if str(question["number"]).lower()
            in required_ids
        ]
        for question in questions:
            number = str(
                question["number"]
            ).lower()
            # Section A
            if re.fullmatch(
                r"1\([a-e]\)",
                number
            ):
                question["max_marks"] = 1.0
                question["choice_group"] = None
            # Section B
            else:
                parent = re.match(
                    r"(\d+)\([ab]\)",
                    number
                )
                question["max_marks"] = 3.0
                question["choice_group"] = (
                    parent.group(1)
                    if parent
                    else None
                )

    # --------------------------------------------------
    # SAFE MARK VALUES
    # --------------------------------------------------
    for question in questions:
        question["max_marks"] = max(
            0.5,
            min(
                float(question["max_marks"]),
                meta["total_marks"]
            )
        )

    # --------------------------------------------------
    # CALCULATE TOTAL MARKS
    #
    # Alternatives share a single maximum:
    #
    # 2(a) OR 2(b) = 3 marks
    # --------------------------------------------------
    choice_maxima: dict[str, float] = {}
    extracted_total = 0.0
    for question in questions:
        group = question.get(
            "choice_group"
        )
        if group:
            choice_maxima[group] = max(
                choice_maxima.get(group, 0),
                question["max_marks"]
            )
        else:
            extracted_total += (
                question["max_marks"]
            )
    extracted_total = round(
        extracted_total
        + sum(choice_maxima.values()),
        2
    )
    if abs(
        extracted_total
        - meta["total_marks"]
    ) > 0.01:
        raise ValueError(
            f"Extracted questions total "
            f"{extracted_total:g} marks, "
            f"but this exam was created for "
            f"{meta['total_marks']:g}. "
            "Check the paper total and create "
            "the exam again; grading was not run."
        )

    # --------------------------------------------------
    # CREATE RUBRIC
    # --------------------------------------------------
    rubric = []
    for question in questions:
        item = create_rubric(
            question
        )
        item["question_number"] = (
            question["number"]
        )
        rubric.append(
            RubricItem
            .model_validate(item)
            .model_dump()
        )
    prepared = {
        "questions": questions,
        "rubric": rubric,
        "question_ocr_confidence":
            ocr.mean_confidence
    }
    write_json(
        base / "prepared.json",
        prepared
    )
    return prepared

def _number(value: object, default: float = 0.0) -> float:
    """Convert unreliable model values to a safe score."""
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _criterion(
    raw: dict,
    key: str,
    max_marks: float
) -> CriterionScore:
    value = raw.get(
        key,
        {}
    )
    # Small local models occasionally emit `null` for an inapplicable
    # criterion. Treat it as an unscored criterion instead of failing the
    # entire student's marksheet with "NoneType has no attribute get".
    if not isinstance(value, dict):
        value = {}
    criterion_max = max(
        0.0,
        min(
            _number(value.get("max_score", 0)),
            max_marks
        )
    )
    return CriterionScore(
        score=max(
            0.0,
            min(
                _number(value.get("score", 0)),
                criterion_max
            )
        ),
        max_score=criterion_max,
        reason=str(
            value.get(
                "reason",
                ""
            )
        )
    )

def grade_sheet(
    exam_id: str,
    sheet_path: Path
) -> StudentResult:
    base = exam_dir(
        exam_id
    )
    prepared_path = (
        base / "prepared.json"
    )
    prepared = (
        read_json(prepared_path)
        if prepared_path.exists()
        else prepare_exam(exam_id)
    )

    # --------------------------------------------------
    # OCR ANSWER SHEET
    # --------------------------------------------------
    ocr = ocr_pdf(
        sheet_path,
        base
        / "sheet-pages"
        / sheet_path.stem
    )
    expected_numbers = [
        question["number"]
        for question
        in prepared["questions"]
    ]
    answers = split_answer_sections(
        ocr.text,
        expected_numbers
    )
    # OCR mode 11 is deliberately used only as a fallback. It identifies
    # isolated handwritten headings (Answer-A, Answer-6A, etc.) more reliably;
    # mode 6 remains the preferred source for readable answer paragraphs.
    sparse_answers = split_answer_sections(
        ocr.sparse_text,
        expected_numbers
    )
    for number, answer in sparse_answers.items():
        if (
            not answers.get(
                number,
                ""
            ).strip()
            and answer.strip()
        ):
            answers[number] = answer
    question_by_number = {
        question["number"]: question
        for question
        in prepared["questions"]
    }

    # --------------------------------------------------
    # CREATE ACTUAL ANSWER SLOTS
    #
    # Section A:
    #
    # 1(a)
    # 1(b)
    # 1(c)
    # 1(d)
    # 1(e)
    #
    # = 5 slots
    #
    # Section B:
    #
    # 2(a) OR 2(b) = slot 2
    # 3(a) OR 3(b) = slot 3
    # 4(a) OR 4(b) = slot 4
    # 5(a) OR 5(b) = slot 5
    # 6(a) OR 6(b) = slot 6
    #
    # = 5 slots
    #
    # TOTAL = 10 EXPECTED ANSWER GROUPS
    # --------------------------------------------------
    answer_slots = {
        question.get("choice_group")
        or question["number"]
        for question
        in prepared["questions"]
    }
    matched_slots = {
        question_by_number[number].get(
            "choice_group"
        )
        or number
        for number, answer
        in answers.items()
        if (
            answer.strip()
            and number
            in question_by_number
        )
    }
    matched_answers = len(
        matched_slots
    )
    # Require at least 60% of the expected
    # answer groups.
    minimum_matches = max(
        1,
        (len(answer_slots) * 3 + 4) // 5
    )

    # --------------------------------------------------
    # IMPORTANT FIX
    #
    # Previously:
    #
    # len(expected_numbers) = 15
    #
    # But student only attempts:
    #
    # 5 compulsory Section A
    # +
    # 5 Section B choice groups
    #
    # = 10 answer groups
    #
    # So we use len(answer_slots).
    # --------------------------------------------------
    if matched_answers < minimum_matches:
        raise ValueError(
            f"Only {matched_answers} of "
            f"{len(answer_slots)} expected "
            f"answer groups were detected. "
            "No marksheet was generated. "
            "Expected format: "
            "Section A: "
            "Answer-A, Answer-B, Answer-C, "
            "Answer-D, Answer-E. "
            "Section B: "
            "Answer-2A or Answer-2B, "
            "Answer-3A or Answer-3B, "
            "Answer-4A or Answer-4B, "
            "Answer-5A or Answer-5B, "
            "Answer-6A or Answer-6B. "
            "Write headings clearly and "
            "upload a clearer scan."
        )

    # --------------------------------------------------
    # EXTRACT ROLL NUMBER
    # --------------------------------------------------
    roll = extract_roll_number(
        ocr.text
    )

    # --------------------------------------------------
    # SCORE ALL ATOMIC QUESTIONS
    # --------------------------------------------------
    all_scores = []
    rubric_by_number = {
        x["question_number"]: x
        for x
        in prepared["rubric"]
    }
    for question in prepared["questions"]:
        number = question["number"]
        maximum = float(
            question["max_marks"]
        )
        answer = answers.get(
            number,
            ""
        )
        flags = []
        if not answer:
            flags.append(
                "Answer could not be separated "
                "by question number; "
                "teacher review required."
            )
        if ocr.mean_confidence < 0.65:
            flags.append(
                f"Low handwriting OCR confidence "
                f"({ocr.mean_confidence:.0%})."
            )
        raw = (
            score_answer(
                question,
                rubric_by_number[number],
                answer,
                {
                    "ocr_confidence":
                        round(
                            ocr.mean_confidence,
                            2
                        ),
                    "page_images_saved":
                        len(
                            ocr.page_images
                        )
                }
            )
            if answer
            else {}
        )
        # Ollama can return the valid JSON value `null`, particularly under
        # memory pressure. A zero score with a review flag is safer than
        # abandoning every marksheet in the batch.
        if not isinstance(raw, dict):
            raw = {
                "review_flags": [
                    "The local model returned an incomplete score; "
                    "teacher review required."
                ],
                "feedback": "No usable model score was returned.",
                "confidence": 0,
            }
        semantic = _criterion(
            raw,
            "semantic",
            maximum
        )
        keywords = _criterion(
            raw,
            "keywords",
            maximum
        )
        formula = _criterion(
            raw,
            "formula",
            maximum
        )
        diagram = _criterion(
            raw,
            "diagram",
            maximum
        )
        proposed = min(
            maximum,
            semantic.score
            + keywords.score
            + formula.score
            + diagram.score
        )
        raw_review_flags = raw.get(
            "review_flags",
            []
        )
        if not isinstance(raw_review_flags, list):
            raw_review_flags = [raw_review_flags] if raw_review_flags else []
        model_flags = [
            str(x)
            for x
            in raw_review_flags
        ]
        if rubric_by_number[number].get(
            "diagram_expected"
        ):
            model_flags.append(
                "Diagram expected: "
                "visual verification required "
                "(text OCR cannot grade diagrams reliably)."
            )
        if rubric_by_number[number].get(
            "formula_expected"
        ):
            model_flags.append(
                "Formula expected: "
                "verify symbols and working "
                "from original scan."
            )
        all_scores.append(
            QuestionScore(
                question_number=number,
                awarded=round(
                    proposed,
                    2
                ),
                max_marks=maximum,
                semantic=semantic,
                keywords=keywords,
                formula=formula,
                diagram=diagram,
                feedback=str(
                    raw.get(
                        "feedback",
                        "No scorable extracted answer."
                    )
                ),
                confidence=max(0.0, min(1.0, _number(raw.get("confidence", 0)))),
                review_flags=(
                    flags
                    + model_flags
                )
            )
        )

    # --------------------------------------------------
    # HANDLE SECTION B CHOICES
    #
    # If both A and B are detected,
    # keep the highest scoring answer.
    # --------------------------------------------------
    score_by_number = {
        score.question_number: score
        for score
        in all_scores
    }
    scores: list[
        QuestionScore
    ] = []
    handled_groups: set[
        str
    ] = set()
    for question in prepared["questions"]:
        group = question.get(
            "choice_group"
        )
        # Section A question
        if not group:
            scores.append(
                score_by_number[
                    question["number"]
                ]
            )
            continue
        # Section B group already handled
        if group in handled_groups:
            continue
        handled_groups.add(
            group
        )
        candidates = [
            item
            for item
            in prepared["questions"]
            if item.get(
                "choice_group"
            ) == group
        ]
        attempted = [
            score_by_number[
                item["number"]
            ]
            for item
            in candidates
            if answers.get(
                item["number"],
                ""
            ).strip()
        ]
        # Student attempted one option
        if attempted:
            selected = max(
                attempted,
                key=lambda score:
                    score.awarded
            )
            # Student answered both options
            if len(attempted) > 1:
                selected.review_flags.append(
                    f"Multiple options were "
                    f"detected for Question "
                    f"{group}; highest scoring "
                    f"option retained."
                )
            scores.append(
                selected
            )
        # Student attempted neither option
        else:
            scores.append(
                score_by_number[
                    candidates[0]["number"]
                ]
            )

    # --------------------------------------------------
    # CREATE FINAL RESULT
    # --------------------------------------------------
    result = StudentResult(
        id=uuid4().hex,
        roll_number=roll,
        source_file=sheet_path.name,
        total_awarded=round(
            sum(
                x.awarded
                for x in scores
            ),
            2
        ),
        total_max=round(
            sum(
                x.max_marks
                for x in scores
            ),
            2
        ),
        needs_review=any(
            x.review_flags
            for x in scores
        ),
        scores=scores
    )
    output = (
        base
        / "results"
    )
    output.mkdir(
        exist_ok=True
    )
    write_json(
        output
        / f"{result.id}.json",
        result.model_dump()
    )
    build_marksheet(
        result,
        output
        / f"{result.id}.pdf"
    )
    return result
