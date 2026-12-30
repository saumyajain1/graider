export type AIProviders = Record<
  | 'question_generation'
  | 'reference_answer'
  | 'rubric_generation'
  | 'answer_mapping'
  | 'submission_grading',
  string
>

export type AIAction =
  'assignment' | 'submission' | 'questions' | 'reference' | 'rubric' | 'grading' | 'regrade'

export function providerNotice(action: AIAction, providers?: AIProviders) {
  function recipient(task: keyof AIProviders) {
    const name = providers?.[task]
    return name && name !== 'Unavailable'
      ? name
      : 'the configured AI provider (OpenAI or Claude by Anthropic)'
  }
  switch (action) {
    case 'assignment':
      return `PDF extraction sends the entire assignment PDF to ${recipient('question_generation')}, including names, images and handwritten notes.`
    case 'submission':
      return `On first grading, Graider sends the entire student PDF, including names and images, to ${recipient('answer_mapping')} to match answers to questions.`
    case 'questions':
      return `Extraction sends the saved assignment text to ${recipient('question_generation')}.`
    case 'reference':
      return `AI generation sends the selected questions and their context to ${recipient('reference_answer')}.`
    case 'rubric':
      return `AI generation sends questions, context and reference answers to ${recipient('rubric_generation')}.`
    case 'grading':
      return `For new submissions, ${recipient('answer_mapping')} matches the text or entire PDF to questions. ${recipient('submission_grading')} grades each saved answer with its question, reference and rubric. Regrades use your saved edits.`
    case 'regrade':
      return `Regrading sends this saved answer, question, reference and rubric to ${recipient('submission_grading')}.`
  }
}
