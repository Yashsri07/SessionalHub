const MODEL_API = 'http://127.0.0.1:8001';

const state = {
  examId: null
};

const $ = (selector) =>
  document.querySelector(selector);


function setStatus(
  id,
  message,
  kind = ''
) {

  const item = $(id);

  if (!item) return;

  item.textContent = message;

  item.className =
    `status ${kind}`;
}


function enable(id) {

  const element = $(id);

  if (!element) return;

  element.classList.remove(
    'disabled'
  );
}


function escapeHtml(value) {

  const node =
    document.createElement('span');

  node.textContent =
    value || '';

  return node.innerHTML;
}


async function api(
  path,
  options = {}
) {

  const response = await fetch(
    `${MODEL_API}${path}`,
    options
  );

  const data =
    await response
      .json()
      .catch(() => ({}));

  if (!response.ok) {

    throw new Error(
      data.detail ||
      `Request failed (${response.status})`
    );
  }

  return data;
}


/* =====================================
   STEP 1
===================================== */

$('#exam-form').addEventListener(
  'submit',
  async (event) => {

    event.preventDefault();

    const button =
      event.submitter;

    button.disabled = true;

    setStatus(
      '#exam-status',
      'Uploading question paper...'
    );

    try {

      const data =
        await api(
          '/exams',
          {
            method: 'POST',
            body: new FormData(
              event.target
            )
          }
        );

      state.examId =
        data.exam_id;

      console.log(
        'Exam ID:',
        state.examId
      );

      setStatus(
        '#exam-status',
        'Question paper uploaded. Now upload the student answer sheets.',
        'success'
      );

      enable(
        '#sheets-card'
      );

    } catch (error) {

      console.error(error);

      setStatus(
        '#exam-status',
        error.message,
        'error'
      );

    } finally {

      button.disabled = false;
    }
  }
);


/* =====================================
   STEP 2
===================================== */

$('#sheets-form').addEventListener(
  'submit',
  async (event) => {

    event.preventDefault();

    if (!state.examId) {

      setStatus(
        '#sheets-status',
        'Please upload the question paper first.',
        'error'
      );

      return;
    }

    const button =
      event.submitter;

    button.disabled = true;

    setStatus(
      '#sheets-status',
      'Uploading answer sheets...'
    );

    try {

      const data =
        await api(
          `/exams/${state.examId}/sheets`,
          {
            method: 'POST',
            body: new FormData(
              event.target
            )
          }
        );

      setStatus(
        '#sheets-status',
        `${data.count} answer sheet(s) uploaded. You can now extract the answers.`,
        'success'
      );

      enable(
        '#prepare-card'
      );

    } catch (error) {

      console.error(error);

      setStatus(
        '#sheets-status',
        error.message,
        'error'
      );

    } finally {

      button.disabled = false;
    }
  }
);


/* =====================================
   STEP 3
===================================== */

$('#prepare-button').addEventListener(
  'click',
  async (event) => {

    if (!state.examId) {

      setStatus(
        '#prepare-status',
        'Exam not found.',
        'error'
      );

      return;
    }

    const button =
      event.currentTarget;

    button.disabled = true;

    setStatus(
      '#prepare-status',
      'Extracting questions and answers with local Ollama...'
    );

    try {

      const data =
        await api(
          `/exams/${state.examId}/prepare`,
          {
            method: 'POST'
          }
        );

      console.log(
        'Prepare:',
        data
      );

      $('#rubric').innerHTML =
        (data.rubric || [])
          .map(
            (item) => `
              <article>

                <strong>
                  Question
                  ${escapeHtml(
                    item.question_number
                  )}
                </strong>

                <br>

                Concepts:
                ${escapeHtml(
                  item.expected_concepts?.join(', ') || '—'
                )}

                <br>

                Keywords:
                ${escapeHtml(
                  item.keywords?.join(', ') || '—'
                )}

                <br>

                ${
                  item.formula_expected
                    ? 'Formula expected. '
                    : ''
                }

                ${
                  item.diagram_expected
                    ? 'Diagram expected — visual review required.'
                    : ''
                }

              </article>
            `
          )
          .join('');

      setStatus(
        '#prepare-status',
        `${data.questions?.length || 0} questions extracted. You can now generate marksheets.`,
        'success'
      );

      enable(
        '#grade-card'
      );

    } catch (error) {

      console.error(error);

      setStatus(
        '#prepare-status',
        error.message,
        'error'
      );

    } finally {

      button.disabled = false;
    }
  }
);


/* =====================================
   STEP 4
===================================== */

$('#grade-button').addEventListener(
  'click',
  async (event) => {

    if (!state.examId) {

      setStatus(
        '#grade-status',
        'Exam not found.',
        'error'
      );

      return;
    }

    const button =
      event.currentTarget;

    button.disabled = true;

    setStatus(
      '#grade-status',
      'Generating marksheets locally. Please wait...'
    );

    try {

      const data =
        await api(
          `/exams/${state.examId}/grade`,
          {
            method: 'POST'
          }
        );

      console.log(
        'Grade:',
        data
      );

      $('#results').innerHTML = `

        <h2>
          Generated marksheets
        </h2>

        ${(data.results || [])
          .map(
            (result) => `
            <article class="result">

              <div>

                <h3>
                  Roll no.
                  ${escapeHtml(
                    result.roll_number
                  )}
                </h3>

                <p>

                  ${result.total_awarded}
                  /
                  ${result.total_max}

                  •

                  ${
                    result.needs_review
                      ? 'Teacher review needed'
                      : 'No automatic review flags'
                  }

                </p>

              </div>

              <a
                class="download"
                href="${MODEL_API}/exams/${state.examId}/results/${result.id}/marksheet"
                target="_blank"
              >
                Download marksheet PDF
              </a>

            </article>
            `
          )
          .join('')}

      `;

      setStatus(
        '#grade-status',
        `${data.results.length} marksheet(s) generated successfully.`,
        'success'
      );

    } catch (error) {

      console.error(error);

      setStatus(
        '#grade-status',
        error.message,
        'error'
      );

    } finally {

      button.disabled = false;
    }
  }
);