"""CPU-friendly PDF OCR.
Install Tesseract separately and put it on PATH.
"""
import re
from dataclasses import dataclass
from pathlib import Path
import fitz
import pytesseract
from PIL import Image, ImageOps, ImageEnhance
from .config import settings
if settings.tesseract_cmd:
    pytesseract.pytesseract.tesseract_cmd = (
        settings.tesseract_cmd
    )

@dataclass
class OCRDocument:
    text: str
    sparse_text: str
    mean_confidence: float
    page_images: list[Path]

# ============================================================
# OCR HELPERS
# ============================================================

def _prepare_image(image: Image.Image) -> Image.Image:
    """
    Light preprocessing for handwritten scans.
    We keep this CPU-friendly because the project is intended
    to run locally.
    """
    image = image.convert("L")
    # Slight contrast improvement helps Tesseract distinguish
    # handwriting from the paper background.
    image = ImageEnhance.Contrast(
        image
    ).enhance(1.5)
    return image

def _heading_score(text: str) -> int:
    """
    Estimate how useful an OCR result is for answer-heading
    detection.
    The answer sheet may contain headings such as:
        Answer-A
        Answer-B
        Answer-2A
        Answer-2(a)
        2(a)
        Q2A
    OCR PSM 6 and PSM 11 behave differently on handwritten
    sheets, so we choose the result that appears to preserve
    more headings.
    """
    patterns = [
        # Answer-A / Answer-(a)
        r"(?im)^\s*(?:answer|ans\w*|ams\w*|am\w*|an\w*)"
        r"\s*[-:.]?\s*\(?[a-e]\)?",
        # Answer-2A / Answer-2(a)
        r"(?im)^\s*(?:answer|ans\w*|ams\w*|am\w*|an\w*)"
        r"\s*[-:.]?\s*\d{1,2}\s*[-.(\[]?\s*[a-b]",
        # Bare 2A / 2(a)
        r"(?im)^\s*(?:q(?:uestion)?\s*)?"
        r"\d{1,2}\s*[-.(\[]?\s*[a-b]\s*[)\].:-]?\s*$",
    ]
    score = 0
    for pattern in patterns:
        score += len(
            re.findall(
                pattern,
                text
            )
        )
    return score

def ocr_pdf(
    pdf_path: Path,
    output_dir: Path
) -> OCRDocument:
    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )
    document = fitz.open(
        pdf_path
    )
    pages = []
    sparse_pages = []
    confidences = []
    images = []
    scale = (
        settings.ocr_dpi / 72
    )
    for page_index, page in enumerate(
        document
    ):
        pix = page.get_pixmap(
            matrix=fitz.Matrix(
                scale,
                scale
            ),
            alpha=False
        )
        image_path = (
            output_dir
            / f"page-{page_index + 1}.png"
        )
        pix.save(
            str(image_path)
        )
        image = Image.open(
            image_path
        )
        image = _prepare_image(
            image
        )

        # ------------------------------------------------
        # PSM 6
        #
        # Good for a normal handwritten text block.
        # ------------------------------------------------
        text_psm6 = (
            pytesseract.image_to_string(
                image,
                config="--psm 6"
            )
        )

        # ------------------------------------------------
        # PSM 11
        #
        # Sparse text mode.
        #
        # Often better for headings written separately
        # with large spaces between answers.
        # ------------------------------------------------
        text_psm11 = (
            pytesseract.image_to_string(
                image,
                config="--psm 11"
            )
        )

        # ------------------------------------------------
        # Choose the OCR result that preserves more
        # answer-heading patterns.
        # ------------------------------------------------
        score_psm6 = _heading_score(
            text_psm6
        )
        score_psm11 = _heading_score(
            text_psm11
        )
        if score_psm11 > score_psm6:
            page_text = (
                text_psm11
            )
        else:
            page_text = (
                text_psm6
            )

        # ------------------------------------------------
        # Confidence calculation
        #
        # Use PSM 6 because it usually provides more stable
        # word confidence data for handwritten paragraphs.
        # ------------------------------------------------
        data = (
            pytesseract.image_to_data(
                image,
                output_type=(
                    pytesseract.Output.DICT
                ),
                config="--psm 6"
            )
        )
        pages.append(
            page_text
        )
        # Keep the sparse result too. It frequently sees the answer labels that
        # paragraph mode misses, even when its paragraph text is less readable.
        sparse_pages.append(
            text_psm11
        )
        for value in data["conf"]:
            try:
                if float(value) >= 0:
                    confidences.append(
                        float(value)
                    )
            except (
                ValueError,
                TypeError
            ):
                pass
        images.append(
            image_path
        )
    confidence = (
        sum(confidences)
        / len(confidences)
        / 100
        if confidences
        else 0.0
    )
    return OCRDocument(
        "\n\n".join(
            pages
        ),
        "\n\n".join(
            sparse_pages
        ),
        confidence,
        images
    )

# ============================================================
# PDF TEXT EXTRACTION
# ============================================================

def extract_pdf_text(
    pdf_path: Path
) -> str:
    """
    Use a PDF's existing text layer when available.
    This is much more accurate than OCR for typed PDFs.
    """
    document = fitz.open(
        pdf_path
    )
    return "\n".join(
        page.get_text(
            "text",
            sort=True
        )
        for page
        in document
    ).strip()

# ============================================================
# NUMBERED SECTION DETECTION
# ============================================================
QUESTION_RE = re.compile(
    r"(?:^|\n)"
    r"\s*"
    r"(?:Q(?:uestion)?\s*)?"
    r"(\d{1,2})"
    r"(?:\s*[.)])"
    r"\s*",
    re.I
)

def split_numbered_sections(
    text: str
) -> dict[str, str]:
    """
    Split OCR text on common written question-number forms.
    """
    matches = list(
        QUESTION_RE.finditer(
            text
        )
    )
    if not matches:
        return {}
    sections = {}
    for i, match in enumerate(
        matches
    ):
        end = (
            matches[
                i + 1
            ].start()
            if i + 1
            < len(matches)
            else len(text)
        )
        number = (
            match.group(1)
        )
        body = (
            text[
                match.end():end
            ]
            .strip()
        )
        if body:
            sections[
                number
            ] = body
    return sections

# ============================================================
# QUESTION EXTRACTION
# ============================================================

def extract_atomic_questions(
    text: str,
    requested_total: float
) -> list[dict]:
    lines = [
        line.strip()
        for line
        in text.splitlines()
        if line.strip()
    ]
    groups = []
    current = None
    parent_re = re.compile(
        r"^(\d{1,2})\.\s+(.+)"
    )
    child_re = re.compile(
        r"^\(([a-j])\)\s+(.+)",
        re.I
    )
    marks_re = re.compile(
        r"(\d+(?:\.\d+)?)"
        r"\s*[x×*]\s*"
        r"(\d+)"
        r"\s*=\s*"
        r"(\d+(?:\.\d+)?)",
        re.I
    )
    for index, line in enumerate(
        lines
    ):
        parent = parent_re.match(
            line
        )
        if parent:
            current = {
                "number":
                    parent.group(1),
                "parts":
                    [],
                "mark_text":
                    " ".join(
                        lines[
                            index:index + 3
                        ]
                    )
            }
            groups.append(
                current
            )
            continue
        child = child_re.match(
            line
        )
        if child and current:
            current[
                "parts"
            ].append(
                {
                    "letter":
                        child.group(1).lower(),
                    "text":
                        child.group(2)
                }
            )
            continue
        if (
            current
            and current["parts"]
            and not line.upper().startswith(
                "SECTION"
            )
        ):
            current[
                "parts"
            ][-1][
                "text"
            ] += (
                " " + line
            )
    marked_groups = []
    for group in groups:
        found = marks_re.search(
            group[
                "mark_text"
            ]
        )
        if (
            not found
            or not group["parts"]
        ):
            continue
        group_total = float(
            found.group(3)
        )
        marked_groups.append(
            (
                group,
                group_total
            )
        )
        if abs(
            group_total
            - requested_total
        ) > 0.01:
            continue
        each = (
            group_total
            / len(
                group["parts"]
            )
        )
        return [
            {
                "number":
                    f"{group['number']}({part['letter']})",
                "text":
                    part["text"],
                "max_marks":
                    each
            }
            for part
            in group["parts"]
        ]
    selected = []
    running_total = 0.0
    for group, group_total in marked_groups:
        if (
            running_total
            + group_total
            > requested_total
            + 0.01
        ):
            break
        selected.append(
            (
                group,
                group_total
            )
        )
        running_total += (
            group_total
        )
        if abs(
            running_total
            - requested_total
        ) <= 0.01:
            questions = []
            for (
                selected_group,
                selected_total
            ) in selected:
                each = (
                    selected_total
                    / len(
                        selected_group[
                            "parts"
                        ]
                    )
                )
                questions.extend(
                    [
                        {
                            "number":
                                f"{selected_group['number']}({part['letter']})",
                            "text":
                                part["text"],
                            "max_marks":
                                each
                        }
                        for part
                        in selected_group[
                            "parts"
                        ]
                    ]
                )
            return questions
    return []

# ============================================================
# BCS401 20 MARK QUESTION STRUCTURE
# ============================================================

def extract_bcs401_20_questions(
    text: str
) -> list[dict]:
    """
    Recognise the supported BCS401 Operating System
    20-mark paper.
    Structure:
    Section A:
        1(a) to 1(e)
        1 mark each
    Section B:
        2(a) OR 2(b)
        3(a) OR 3(b)
        4(a) OR 4(b)
        5(a) OR 5(b)
        6(a) OR 6(b)
        3 marks per question group.
    """
    compact = re.sub(
        r"\s+",
        " ",
        text
    ).upper()
    # A clone of the project may receive a scanned copy of the same paper.
    # OCR frequently misses the course code (for example, BCS401 can become
    # BCS40I), so do not use that single header as the only recognition rule.
    # Requiring the subject plus several distinctive question phrases keeps the
    # fixed 20-mark template from being applied to an unrelated OS paper.
    signature_terms = (
        "KERNEL",
        "SPOOLING",
        "CRITICAL SECTION",
        "THREAD",
        "RESOURCE ALLOCATION",
        "LAYERED",
        "MONOLITHIC",
        "MICROKERNEL",
        "PROCESS CONTROL BLOCK",
        "BANKER",
    )
    signature_count = sum(term in compact for term in signature_terms)
    is_known_course = "BCS401" in compact or "BCS40I" in compact
    if "OPERATING SYSTEM" not in compact or (
        not is_known_course and signature_count < 3
    ):
        return []
    section_a = [
        (
            "a",
            "What do you mean by kernel in an operating system?"
        ),
        (
            "b",
            "What is spooling?"
        ),
        (
            "c",
            "What is a critical section?"
        ),
        (
            "d",
            "Explain a thread."
        ),
        (
            "e",
            "Using the given resource-allocation graph, determine whether there is a deadlock."
        ),
    ]
    section_b = {
        "2": [
            (
                "a",
                "Define an operating system and list its objectives."
            ),
            (
                "b",
                "Explain layered operating-system architecture, including advantages and disadvantages of layered design."
            ),
        ],
        "3": [
            (
                "a",
                "Describe monolithic and microkernel structures of an operating system."
            ),
            (
                "b",
                "Explain the batch operating system with an example."
            ),
        ],
        "4": [
            (
                "a",
                "Draw and explain the process control block (PCB) with all components."
            ),
            (
                "b",
                "Define a process. Explain process states with a state-transition diagram and discuss CPU-scheduling performance criteria."
            ),
        ],
        "5": [
            (
                "a",
                "Using the given process data, calculate average turnaround and waiting times for priority scheduling and shortest remaining time first."
            ),
            (
                "b",
                "Using the given process data, calculate average waiting and turnaround times for round-robin scheduling (time quantum 4) and FCFS."
            ),
        ],
        "6": [
            (
                "a",
                "Explain methods for dealing with deadlocks and the necessary conditions for deadlock."
            ),
            (
                "b",
                "Using the given snapshot, apply Banker's algorithm to compute resources, need matrix, safety, and evaluate the request."
            ),
        ],
    }
    questions = [
        {
            "number":
                f"1({letter})",
            "text":
                prompt,
            "max_marks":
                1.0,
            "choice_group":
                None
        }
        for letter, prompt
        in section_a
    ]
    for parent, alternatives in (
        section_b.items()
    ):
        questions.extend(
            [
                {
                    "number":
                        f"{parent}({letter})",
                    "text":
                        prompt,
                    "max_marks":
                        3.0,
                    "choice_group":
                        parent
                }
                for letter, prompt
                in alternatives
            ]
        )
    return questions

# ============================================================
# ANSWER HEADING DETECTION
# ============================================================

def split_answer_sections(
    text: str,
    expected_numbers: list[str]
) -> dict[str, str]:
    """
    Split a handwritten answer sheet into individual answers.
    Supports:
        Answer-A
        Answer-(A)
        Answer-B
        Answer-2A
        Answer-2B
        Answer-2(a)
        Answer-2(b)
        Q2A
        Q2(a)
        2A
        2(a)
    It also tolerates common OCR mistakes in the word
    "Answer".
    """
    markers = []

    # --------------------------------------------------------
    # NORMALISE EXPECTED QUESTION NUMBERS
    # --------------------------------------------------------
    expected_lookup = {
        str(number).lower():
            str(number)
        for number
        in expected_numbers
    }

    # --------------------------------------------------------
    # OCR-TOLERANT ANSWER WORD
    #
    # Examples it may catch:
    #
    # Answer
    # Answr
    # Answar
    # Anwer
    # Amswer
    # Amswes
    # Amower
    # --------------------------------------------------------
    heading_word = (
        r"(?:"
        r"answer"
        r"|answ\w*"
        r"|ans\w{0,10}"
        r"|ams\w{0,10}"
        r"|am\w{1,10}"
        r"|an\w{1,10}"
        r"|q(?:uestion)?"
        r")"
    )

    # --------------------------------------------------------
    # 1. EXPLICIT QUESTION + LETTER
    #
    # Answer-2A
    # Answer-2(a)
    # Answer 2 A
    # Q2A
    # --------------------------------------------------------
    explicit = re.compile(
        rf"^[^\n]*?"
        rf"{heading_word}"
        rf"\s*[-:.]?\s*"
        rf"(\d{{1,2}})"
        rf"\s*[-.(\[]?\s*"
        rf"([a-j])"
        rf"\s*[)\].:-]?",
        re.I | re.M
    )
    for match in explicit.finditer(
        text
    ):
        number = (
            match.group(1)
        )
        letter = (
            match.group(2)
            .lower()
        )
        key = (
            f"{number}({letter})"
        )
        if key.lower() in (
            expected_lookup
        ):
            markers.append(
                (
                    match.start(),
                    match.end(),
                    expected_lookup[
                        key.lower()
                    ],
                    letter
                )
            )

    # --------------------------------------------------------
    # 2. LETTER-ONLY HEADINGS
    #
    # Answer-A
    # Answer-(B)
    #
    # These are resolved according to their written order.
    # --------------------------------------------------------
    lettered = re.compile(
        rf"^[^\n]*?"
        rf"{heading_word}"
        rf"\s*[-:.]?\s*"
        rf"\(?\s*"
        rf"([a-j])"
        rf"\s*\)?"
        rf"(?:\s*[.)-])?",
        re.I | re.M
    )
    for match in lettered.finditer(
        text
    ):
        letter = (
            match.group(1)
            .lower()
        )
        candidates = [
            number
            for number
            in expected_numbers
            if str(number)
            .lower()
            .endswith(
                f"({letter})"
            )
        ]
        # If exactly one expected question has this
        # letter, directly assign it.
        if len(candidates) == 1:
            markers.append(
                (
                    match.start(),
                    match.end(),
                    candidates[0],
                    letter
                )
            )
        else:
            # Ambiguous headings such as Answer-A.
            # They are resolved by order below.
            markers.append(
                (
                    match.start(),
                    match.end(),
                    None,
                    letter
                )
            )

    # --------------------------------------------------------
    # 3. BARE QUESTION HEADINGS
    #
    # 2A
    # Q2A
    # 2(a)
    # 1-a
    #
    # Restrict to short complete lines so normal answer
    # text is not accidentally interpreted as a heading.
    # --------------------------------------------------------
    bare = re.compile(
        r"^\s*"
        r"(?:q(?:uestion)?\s*)?"
        r"(\d{1,2})"
        r"\s*[-.(\[]?\s*"
        r"([a-j])"
        r"\s*[)\].:-]?"
        r"\s*$",
        re.I | re.M
    )
    for match in bare.finditer(
        text
    ):
        number = (
            match.group(1)
        )
        letter = (
            match.group(2)
            .lower()
        )
        key = (
            f"{number}({letter})"
        )
        if key.lower() in (
            expected_lookup
        ):
            markers.append(
                (
                    match.start(),
                    match.end(),
                    expected_lookup[
                        key.lower()
                    ],
                    letter
                )
            )

    # --------------------------------------------------------
    # SORT MARKERS
    # --------------------------------------------------------
    markers.sort(
        key=lambda item: (
            item[0],
            item[1]
        )
    )

    # --------------------------------------------------------
    # REMOVE DUPLICATES
    #
    # One heading can match both explicit and lettered
    # regex patterns.
    # --------------------------------------------------------
    unique_markers = []
    seen_positions = set()
    for marker in markers:
        start = marker[0]
        end = marker[1]
        identity = (
            start,
            end
        )
        if identity in (
            seen_positions
        ):
            continue
        seen_positions.add(
            identity
        )
        unique_markers.append(
            marker
        )
    markers = (
        unique_markers
    )

    # --------------------------------------------------------
    # RESOLVE AMBIGUOUS LETTER-ONLY HEADINGS
    #
    # Example:
    #
    # Answer-A
    # Answer-B
    # Answer-C
    # Answer-D
    # Answer-E
    #
    # are mapped sequentially to:
    #
    # 1(a)
    # 1(b)
    # 1(c)
    # 1(d)
    # 1(e)
    #
    # Explicit headings such as Answer-2A always retain
    # their exact question ID.
    # --------------------------------------------------------
    next_expected_index = 0
    resolved = []
    for (
        start,
        end,
        key,
        letter
    ) in markers:
        # Explicitly identified heading
        if key:
            resolved.append(
                (
                    start,
                    end,
                    key
                )
            )
            try:
                key_index = (
                    expected_numbers.index(
                        key
                    )
                )
                next_expected_index = max(
                    next_expected_index,
                    key_index + 1
                )
            except ValueError:
                pass
            continue
        # No letter available
        if not letter:
            continue
        # Find the next expected question that has the
        # matching letter.
        for index in range(
            next_expected_index,
            len(expected_numbers)
        ):
            candidate = (
                expected_numbers[
                    index
                ]
            )
            if (
                str(candidate)
                .lower()
                .endswith(
                    f"({letter})"
                )
            ):
                resolved.append(
                    (
                        start,
                        end,
                        candidate
                    )
                )
                next_expected_index = (
                    index + 1
                )
                break

    # --------------------------------------------------------
    # REMOVE DUPLICATE RESOLVED HEADINGS
    #
    # This prevents the same physical heading from creating
    # an empty answer section.
    # --------------------------------------------------------
    final_markers = []
    used_positions = set()
    for marker in resolved:
        identity = (
            marker[0],
            marker[1]
        )
        if identity in (
            used_positions
        ):
            continue
        used_positions.add(
            identity
        )
        final_markers.append(
            marker
        )
    resolved = (
        final_markers
    )

    # --------------------------------------------------------
    # EXTRACT TEXT BETWEEN HEADINGS
    # --------------------------------------------------------
    sections = {}
    for index, (
        start,
        body_start,
        key
    ) in enumerate(
        resolved
    ):
        body_end = (
            resolved[
                index + 1
            ][0]
            if index + 1
            < len(resolved)
            else len(text)
        )
        body = (
            text[
                body_start:body_end
            ]
            .strip()
        )
        if body:
            # If the same question is somehow detected
            # twice, retain the longer extracted answer.
            if (
                key not in sections
                or len(body)
                > len(
                    sections[key]
                )
            ):
                sections[
                    key
                ] = body

    # --------------------------------------------------------
    # FALLBACK:
    #
    # Support conventional headings:
    #
    # 1.
    # 2.
    # 3.
    # --------------------------------------------------------
    numbered_sections = (
        split_numbered_sections(
            text
        )
    )
    for key, body in (
        numbered_sections.items()
    ):
        if (
            key
            in expected_numbers
            and key
            not in sections
        ):
            sections[
                key
            ] = body
    return sections

# ============================================================
# ROLL NUMBER EXTRACTION
# ============================================================

def extract_roll_number(
    text: str
) -> str:
    patterns = [
        r"(?:roll\s*(?:no|number)?|rollno)"
        r"\s*[:#-]?\s*"
        r"([A-Za-z0-9/-]+)",
        r"(?:student\s*id)"
        r"\s*[:#-]?\s*"
        r"([A-Za-z0-9/-]+)"
    ]
    for pattern in patterns:
        found = re.search(
            pattern,
            text,
            re.I
        )
        if found:
            return (
                found.group(1)
                .upper()
            )
    return "UNKNOWN"
