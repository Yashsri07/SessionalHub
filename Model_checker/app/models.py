from pydantic import BaseModel, Field


class Question(BaseModel):
    number: str
    text: str
    max_marks: float = Field(gt=0)
    # Options such as 2(a) and 2(b) share one choice group: only one can score.
    choice_group: str | None = None


class RubricItem(BaseModel):
    question_number: str
    expected_concepts: list[str] = []
    keywords: list[str] = []
    formula_expected: bool = False
    diagram_expected: bool = False
    marking_notes: str = ""


class CriterionScore(BaseModel):
    score: float = 0
    max_score: float = 0
    reason: str = ""


class QuestionScore(BaseModel):
    question_number: str
    awarded: float
    max_marks: float
    semantic: CriterionScore
    keywords: CriterionScore
    formula: CriterionScore
    diagram: CriterionScore
    feedback: str
    confidence: float = Field(ge=0, le=1)
    review_flags: list[str] = []


class StudentResult(BaseModel):
    id: str
    roll_number: str
    source_file: str
    total_awarded: float
    total_max: float
    needs_review: bool
    scores: list[QuestionScore]
