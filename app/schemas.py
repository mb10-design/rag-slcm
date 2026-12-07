from typing import Literal
from math import isclose
from pydantic import BaseModel, Field, model_validator

class HistoryMessage(BaseModel):
    role: Literal['user','assistant']
    text: str = Field(max_length=20000)

class Ask(BaseModel):
    question: str = Field(min_length=1, max_length=8000)
    full_document: bool = False
    history: list[HistoryMessage] = Field(default_factory=list, max_length=40)
    document_ids: list[str] | None = None
    style: Literal['simple','detailed','exam-oriented'] = 'simple'

class QuizRequest(BaseModel):
    document_ids: list[str] | None = None
    topic: str = Field(default='', max_length=500)
    count: int = Field(default=5, ge=1, le=20)
    difficulty: Literal['easy','medium','hard'] = 'medium'
    focus_topics: list[str] | None = None

class Answers(BaseModel):
    answers: dict[str, Literal['A','B','C','D']]

class FollowUp(BaseModel):
    topics: list[str] = Field(min_length=1, max_length=10)
    document_ids: list[str] | None = None
    count: int = Field(default=5, ge=1, le=20)
    difficulty: Literal['easy','medium','hard'] = 'medium'

class PartSpec(BaseModel):
    marks: float = Field(gt=0, le=100, allow_inf_nan=False)
    parts: list['PartSpec'] = Field(default_factory=list, max_length=20)
    @model_validator(mode='after')
    def check_parts(self):
        if self.parts and not isclose(sum(p.marks for p in self.parts), self.marks, abs_tol=1e-8):
            raise ValueError('Subpart marks must add up to parent marks')
        return self

class Section(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    question_type: Literal['mcq','short','long']
    count: int = Field(ge=1, le=30)
    marks_per_question: float = Field(gt=0, le=100, allow_inf_nan=False)
    parts: list[PartSpec] = Field(default_factory=list, max_length=20)
    @model_validator(mode='after')
    def check_parts(self):
        if self.parts and (self.question_type == 'mcq' or not isclose(sum(p.marks for p in self.parts), self.marks_per_question, abs_tol=1e-8)):
            raise ValueError('Subparts require short/long questions and matching marks')
        return self

class PaperRequest(BaseModel):
    exam_type: Literal['mid-semester','end-semester']
    document_ids: list[str] | None = None
    topics: list[str] = Field(default_factory=list, max_length=20)
    duration_minutes: int = Field(ge=1, le=600)
    total_marks: float = Field(gt=0, le=1000, allow_inf_nan=False)
    sections: list[Section] = Field(min_length=1, max_length=10)
    difficulty_distribution: dict[Literal['easy','medium','hard'], int] | None = None
    @model_validator(mode='after')
    def check_marks(self):
        if not isclose(sum(s.count*s.marks_per_question for s in self.sections), self.total_marks, abs_tol=1e-8): raise ValueError('Section marks must add up to total_marks')
        if self.difficulty_distribution is not None:
            if any(v < 0 for v in self.difficulty_distribution.values()) or sum(self.difficulty_distribution.values()) != sum(s.count for s in self.sections): raise ValueError('Difficulty distribution counts must equal the total number of questions')
        return self

class MCQ(BaseModel):
    question: str = Field(min_length=1)
    options: dict[Literal['A','B','C','D'], str]
    correct_option: Literal['A','B','C','D']
    explanation: str = Field(min_length=1)
    topic: str = Field(min_length=1)
    source_ids: list[str] = Field(min_length=1)
    @model_validator(mode='after')
    def options_complete(self):
        if set(self.options) != set('ABCD') or any(not s.strip() for s in self.options.values()): raise ValueError('Four nonempty options required')
        return self

class PaperQuestion(BaseModel):
    question: str = Field(min_length=1)
    question_type: Literal['mcq','short','long']
    marks: float = Field(gt=0, allow_inf_nan=False)
    topic: str = Field(min_length=1)
    difficulty: Literal['easy','medium','hard']
    options: dict[Literal['A','B','C','D'], str] | None = None
    answer: str = Field(min_length=1)
    source_ids: list[str] = Field(min_length=1)
    @model_validator(mode='after')
    def validate_options(self):
        if self.question_type == 'mcq' and (not self.options or set(self.options) != set('ABCD') or any(not v.strip() for v in self.options.values()) or self.answer not in 'ABCD' or len(self.answer) != 1): raise ValueError('MCQ requires four options and an A-D answer')
        return self
